"""Account for startup registration in a closed subset, not arbitrary JavaScript.

Unmatched code is unknown, even when it never spells a registration API. The
closed startup grammar tracks literal constants, immutable aliases, static
side-effect imports and explicit, once-called local helper declarations.
"""
from collections import ChainMap, defaultdict
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
import re

from .script_analysis import MAX_MODULES
from .script_helpers import _Helpers, _HelperCall, _HelperFailure
from .script_patterns import _ConsumePattern, _Matcher, _Mismatch, _consume
from .script_tokens import MAX_SOURCE_CHARS, Span, scan_script

_SERVER = '@minecraft/server'
_COMPONENT = re.compile(r'[a-z][a-z0-9_]*:[a-z0-9_][a-z0-9_./-]*')
_ORIGIN = Span(0, 0, 1, 1)
# Keep provenance bounded even if many sites reuse the same alias chain.
_MAX_PROVENANCE = 32
_MAX_INPUT_CHARS = 2 * 1024 * 1024


@dataclass(frozen=True)
class _Value:
    kind: str
    value: str
    spans: tuple[Span, ...]


@dataclass
class _Site:
    component: str
    span: Span
    conditional: bool
    id_spans: tuple[Span, ...]
    receiver_spans: tuple[Span, ...]
    pattern: _ConsumePattern
    startup: Span | None = None
    function: Span | None = None
    helpers: tuple[_HelperCall, ...] = ()


@dataclass
class _Module:
    imports: list[tuple[str, Span]] = field(default_factory=list)
    sites: list[_Site] = field(default_factory=list)
    failure: _Mismatch | None = None
    end: Span = _ORIGIN


def _reference(m, bindings):
    start = m.index
    name = m.peek()
    if name not in bindings:
        m.fail('Expected a previously proven constant or startup binding.', 'unproven-binding')
    origin = bindings[name]
    if len(origin.spans) >= _MAX_PROVENANCE:
        m.fail('Local binding provenance exceeds the supported depth.', 'provenance-limit')
    m.exact(name)
    kind = origin.kind
    if kind == 'payload' and m.accept('.'):
        m.exact('itemComponentRegistry')
        kind = 'registry'
    return _Value(kind, origin.value, (m.span(start), *origin.spans))


def _value(m, bindings):
    start = m.index
    token = m.tokens[start] if m.peek() is not None else None
    if token is not None and token.plain_string is not None:
        return _Value('string', m.string(), (m.span(start),))
    return _reference(m, bindings)


def _const(m, bindings):
    m.exact('const')
    if m.peek() in bindings:
        m.fail('A local constant may not shadow another tracked binding.', 'shadowed-binding')
    name = m.binding()
    m.exact('=')
    value = _value(m, bindings)
    if m.peek() != ';':
        m.fail('Constant initializer has an unproven continuation.', 'unproven-startup-statement'
               if value.kind in {'registry', 'payload'} else 'unproven-const-initializer')
    m.exact(';')
    bindings[name] = value


def _parameter(m, bindings, *, named):
    parenthesized = m.accept('(')
    if named and not parenthesized:
        m.fail('Expected a parenthesized startup parameter.')
    start = m.index
    if parenthesized and m.accept('{'):
        m.exact('itemComponentRegistry')
        name = m.binding() if m.accept(':') else 'itemComponentRegistry'
        m.exact('}')
        kind = 'registry'
    else:
        name = m.binding()
        kind = 'payload'
    span = m.span(start)
    if name in bindings:
        raise _Mismatch('shadowed-binding', 'The startup parameter may not shadow another tracked binding.', span)
    if parenthesized:
        m.exact(')')
    if not named:
        if m.peek() == '=>' and m.tokens[m.index].span.line != m.tokens[m.index - 1].span.line:
            m.fail('Arrow parameters must not be separated from => by a line terminator.')
        m.exact('=>')
    return {**bindings, name: _Value(kind, name, (span,))}


def _site(m, bindings, conditional):
    start = m.index
    receiver = _reference(m, bindings)
    if receiver.kind != 'registry' or m.peek() != '.':
        m.fail('Startup binding use is not a proven direct registry call.', 'unproven-startup-statement')
    m.exact('.')
    if m.peek() != 'registerCustomComponent':
        m.fail('Registry member use is not a proven direct registration call.', 'unproven-startup-statement')
    m.exact('registerCustomComponent', '(')
    id_start = m.index
    component = _value(m, bindings)
    if (component.kind != 'string' or len(component.value) > 255 or not _COMPONENT.fullmatch(component.value)
            or component.value.startswith('minecraft:')):
        raise _Mismatch('invalid-component-id', 'Expected a bounded custom component ID.', m.tokens[id_start].span)
    m.exact(',', '{')
    pattern = _consume(m, component.value)
    m.accept(',')
    m.exact('}', ')', ';')
    return _Site(component.value, m.span(start), conditional, component.spans, receiver.spans, pattern)


def _helper_call(m, name, bindings, sites, helpers, globals_, chain, conditional):
    definition, call = helpers.enter(m, name, chain, conditional)
    frame = ChainMap({}, globals_)
    try:
        m.exact(name, '(')
        for i, parameter in enumerate(definition.parameters):
            if parameter in globals_:
                raise helpers.failure(call, 'shadowed-binding', 'A helper parameter may not shadow a tracked module binding.')
            if i:
                m.exact(',')
            value = _value(m, bindings)
            if value.kind not in {'string', 'registry', 'payload'}:
                m.fail('Only proven strings or startup capabilities may cross a helper call.')
            frame[parameter] = value
        m.exact(')', ';')
    except _HelperFailure:
        raise
    except _Mismatch as problem:
        raise helpers.failure(call, 'unproven-registration-helper-arguments', problem.message, problem.span) from problem
    body = _Matcher(m.tokens, m.eof)
    body.index = definition.body
    try:
        _startup_body(body, frame, sites, helpers, globals_, chain=(*chain, call))
        if body.index != definition.end:
            body.fail('Helper body did not end at its declaration boundary.')
    except _HelperFailure:
        raise
    except _Mismatch as problem:
        raise helpers.failure(call, 'unproven-registration-helper-body', problem.message, problem.span) from problem


def _startup_body(m, bindings, sites, helpers, globals_, *, chain=(), conditional=False):
    m.exact('{')
    while m.peek() != '}':
        if m.peek() == 'const':
            _const(m, bindings)
        elif not conditional and m.accept('if'):
            m.exact('(')
            if not (m.accept('true') or m.accept('false')):
                name = m.peek()
                if name not in bindings:
                    m.fail('Startup condition is outside the supported grammar.', 'unproven-startup-statement')
                m.exact(name)  # A bare tracked binding's truthiness has no getter or call.
            m.exact(')')
            _startup_body(m, ChainMap({}, bindings), sites, helpers, globals_, chain=chain, conditional=True)
        elif helpers and m.peek() in helpers.definitions and helpers.structure.text(m.index + 1) == '(':
            _helper_call(m, m.peek(), bindings, sites, helpers, globals_, chain, conditional)
        elif m.peek() in bindings and bindings[m.peek()].kind in {'registry', 'payload'}:
            site = _site(m, bindings, conditional)
            site.helpers = chain
            sites.append(site)
        else:
            m.fail('Cannot exclude registry access or escape in this startup statement.', 'unproven-startup-statement')
    m.exact('}')


def _subscription(m, system):
    m.exact(system, '.', 'beforeEvents', '.', 'startup', '.', 'subscribe', '(')


def _inspect_module(raw: str | bytes, *, registration_helpers=False) -> _Module:
    # The default remains a source-local callback artifact proof. Expanding a
    # helper through an invocation belongs to registration analysis only.
    module = _Module()
    if isinstance(raw, bytes):
        if len(raw) > MAX_SOURCE_CHARS * 4:
            module.failure = _Mismatch('source-limit', 'Script exceeds the scanner budget.', _ORIGIN)
            return module
        try:
            raw = raw.decode('utf-8')
        except UnicodeDecodeError:
            module.failure = _Mismatch('invalid-utf8', 'Script is not valid UTF-8.', _ORIGIN)
            return module
    scan = scan_script(raw)
    if not scan.complete:
        problem = scan.diagnostics[0]
        module.failure = _Mismatch(problem.code, problem.message, problem.span)
        return module
    last = scan.tokens[-1].span if scan.tokens else _ORIGIN
    module.end = Span(last.end, last.end, last.line, last.column + last.end - last.start)
    m = _Matcher(scan.tokens, module.end)
    system = import_span = None
    bindings = {}
    try:
        while m.peek() == 'import':
            start = m.index
            m.exact('import')
            if m.accept('{'):
                if system is not None:
                    m.fail('Only one named server import is supported.')
                if m.peek() != 'system':
                    m.fail('Only the bounded @minecraft/server system import is supported.', 'unverified-server-import')
                m.exact('system')
                system = m.binding() if m.accept('as') else 'system'
                m.accept(',')
                m.exact('}', 'from')
                if m.string() != _SERVER:
                    m.fail('The system binding must come from @minecraft/server.', 'unverified-server-import')
                m.exact(';')
                import_span = m.span(start)
                bindings[system] = _Value('system', system, (import_span,))
            elif m.peek() is not None and m.tokens[m.index].kind == 'string':
                specifier = m.string()
                m.exact(';')
                module.imports.append((specifier, m.span(start)))
            else:
                raise _Mismatch('unproven-module-statement', 'Import is outside the supported static forms.', m.tokens[start].span)
        while m.peek() == 'const':
            _const(m, bindings)
        if m.peek() is None:
            return module
        function = None
        if system is None or m.peek() not in {system, 'function'}:
            m.fail('Cannot exclude registration effects outside the supported module grammar.', 'unproven-module-statement')
        helpers = None
        if registration_helpers and m.peek() == 'function':
            helpers = _Helpers(m)
            while m.peek() == 'function' and not helpers.is_startup(m, system):
                name = helpers.declare(m, bindings)
                bindings[name] = _Value('helper', name, ())
        if m.peek() == 'function':
            start = m.index
            m.exact('function')
            if m.peek() in bindings:
                m.fail('Startup function may not shadow another tracked binding.', 'shadowed-binding')
            name = m.binding()
            bindings[name] = _Value('function', name, ())
            body_bindings = _parameter(m, bindings, named=True)
            _startup_body(m, body_bindings, module.sites, helpers, bindings)
            function = m.span(start)
            startup_start = m.index
            _subscription(m, system)
            m.exact(name)
        else:
            startup_start = m.index
            _subscription(m, system)
            body_bindings = _parameter(m, bindings, named=False)
            _startup_body(m, body_bindings, module.sites, helpers, bindings)
        m.exact(')', ';')
        if helpers:
            helpers.finish()
        startup = m.span(startup_start)
        for site in module.sites:
            site.startup = startup
            site.function = function
            site.pattern.spans.update(registration=site.span, startup=startup, **{'import': import_span})
            if site.helpers:
                site.pattern.spans['helper_call'] = site.helpers[0].call_span
        if m.peek() is not None:
            m.fail('Unaccounted source follows the startup subscription.', 'unproven-module-statement')
    except _Mismatch as err:
        module.failure = err
    return module


def analyze_registrations(sources: Mapping[str, str | bytes], resolved_imports: Mapping[tuple[str, str], str]) -> dict:
    """Account for one supplied registration universe, in input then source order.

    ``sources`` must contain *all* modules reached by *all* startup entries under
    consideration. ``resolved_imports[(source, specifier)]`` is the caller's
    validated exact path for a local side-effect edge. The caller must still
    establish entry reachability, loading and API version, and account for all
    potentially competing packs. Missing edges and unmatched source are unknown.
    Module coverage is ``non-registering`` for matched, inert modules, ``accounted``
    for matched startup code, or ``unknown``. Join rows to locally matched consume
    patterns by path, component_id and registration span; only ``resolved`` rows
    exclude competitors within that verified universe. Neither this join nor a
    local pattern proves item binding, callback parity, tags or safe generation.
    Conditional is a syntactic classification, not a claim a branch can run.
    """
    diagnostics, modules, rows = [], [], []
    grouped = defaultdict(list)

    def diagnostic(path, code, message, span):
        diagnostics.append(dict(path=path, code=code, message=message, span=asdict(span)))

    unknown = False
    total = 0
    for index, (path, raw) in enumerate(sources.items()):
        total += len(raw)
        if index >= MAX_MODULES or total > _MAX_INPUT_CHARS:
            diagnostic(path, 'registration-analysis-limit', 'Supplied source exceeds the registration analysis budget.', _ORIGIN)
            unknown = True
            break
        module = _inspect_module(raw, registration_helpers=True)
        accounted = True
        if module.failure is not None:
            diagnostics.append(dict(path=path, **asdict(module.failure)))
            accounted = False
        for specifier, span in module.imports:
            target = resolved_imports.get((path, specifier))
            if not specifier.startswith(('./', '../')) or target not in sources:
                diagnostic(path, 'unresolved-import', f'Side-effect import {specifier!r} has no verified supplied target.', span)
                accounted = False
        coverage = 'unknown' if not accounted else 'accounted' if module.sites else 'non-registering'
        modules.append(dict(path=path, coverage=coverage))
        unknown |= not accounted
        for site in module.sites:
            execution = ('unproven' if site.startup is None else 'conditional' if site.conditional else 'startup')
            row = dict(path=path, component_id=site.component, span=asdict(site.span), execution=execution,
                       handler_span=asdict(site.pattern.spans['handler']),
                       provenance=dict(id=[asdict(span) for span in site.id_spans],
                                       receiver=[asdict(span) for span in site.receiver_spans],
                                       startup=asdict(site.startup) if site.startup else None,
                                       startup_function=asdict(site.function) if site.function else None))
            if site.helpers:
                row['provenance']['helpers'] = [asdict(call) for call in site.helpers]
            grouped[site.component].append(row)
            rows.append(row)
    duplicate_ids = {component for component, group in grouped.items()
                     if sum(row['execution'] == 'startup' for row in group) > 1}
    for row in rows:
        execution = row['execution']
        component = row['component_id']
        if execution == 'conditional':
            status = 'conditional'
            code, message = 'conditional-registration', 'Startup registration is conditional.'
        elif execution == 'startup' and component in duplicate_ids:
            status = 'duplicate'
            code, message = 'duplicate-registration', 'Component has multiple unconditional startup registrations.'
        elif execution == 'unproven' or unknown or len(grouped[component]) > 1:
            status = 'ambiguous'
            code = None
        else:
            status = 'resolved'
            code = None
        row['status'] = status
        if code:
            diagnostics.append(dict(path=row['path'], code=code, message=message, span=row['span']))
    return dict(modules=modules, registrations=rows, diagnostics=diagnostics)
