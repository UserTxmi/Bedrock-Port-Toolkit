"""Recognize a closed token grammar for item consumption, never execute JS."""
from dataclasses import asdict, dataclass
import re
from typing import Literal, Never, TypedDict

from .script_tokens import MAX_SOURCE_CHARS, Span, Token, scan_script

_SERVER = '@minecraft/server'
_BINDING = re.compile(r'[a-z][a-z0-9_]*:[a-z0-9_][a-z0-9_./-]*')
_TAG = re.compile(r'[A-Za-z0-9_:.+-]{1,255}')
_UINT = re.compile(r'0|[1-9][0-9]{0,7}')
# Identity mappings only; a syntactically valid resource key is not evidence.
_EFFECTS = frozenset({
    'absorption', 'blindness', 'conduit_power', 'darkness', 'fire_resistance',
    'haste', 'health_boost', 'hunger', 'invisibility', 'jump_boost', 'levitation',
    'mining_fatigue', 'nausea', 'night_vision', 'poison', 'regeneration',
    'resistance', 'slow_falling', 'slowness', 'speed', 'strength',
    'water_breathing', 'weakness', 'wither',
})
_RESERVED = frozenset('await break case catch class const continue debugger default delete do else enum '
                      'eval export extends false finally for function if implements import in instanceof '
                      'interface let new null package private protected public return static super switch '
                      'this throw true try typeof var void while with yield arguments'.split())


class ValidGuard(TypedDict):
    op: Literal['source_valid']


class TagGuard(TypedDict):
    op: Literal['source_has_tag']
    tag: str


class EffectAction(TypedDict):
    op: Literal['source_add_status_effect']
    effect: str
    duration_ticks: int
    amplifier: int
    show_particles: bool | None


class Dependency(TypedDict):
    kind: Literal['registration', 'item_binding', 'effect', 'tag']
    id: str
    status: Literal['proven', 'unresolved']


@dataclass
class _ConsumePattern:
    component_id: str
    guards: list[ValidGuard | TagGuard]
    action: EffectAction
    dependencies: list[Dependency]
    spans: dict[str, Span]
    trigger: Literal['item_finished_consuming'] = 'item_finished_consuming'
    status: Literal['module-closed', 'local-partial'] = 'module-closed'


@dataclass
class _Mismatch(Exception):
    code: str
    message: str
    span: Span


class _Matcher:
    def __init__(self, tokens: tuple[Token, ...], eof: Span):
        self.tokens = tokens
        self.eof = eof
        self.index = 0

    def peek(self) -> str | None:
        return self.tokens[self.index].text if self.index < len(self.tokens) else None

    def span(self, start: int) -> Span:
        first = self.tokens[start].span
        return Span(first.start, self.tokens[self.index - 1].span.end, first.line, first.column)

    def fail(self, message: str, code: str = 'unsupported-consume-syntax') -> Never:
        span = self.tokens[self.index].span if self.peek() is not None else self.eof
        raise _Mismatch(code, message, span)

    def accept(self, value: str) -> bool:
        if self.peek() != value:
            return False
        self.index += 1
        return True

    def exact(self, *values: str) -> None:
        for value in values:
            if not self.accept(value):
                self.fail(f'Expected {value!r} in the supported item-consume grammar.')

    def binding(self) -> str:
        if self.peek() is not None:
            token = self.tokens[self.index]
            if token.kind == 'identifier' and token.text not in _RESERVED:
                self.index += 1
                return token.text
        self.fail('Expected a plain, non-reserved binding identifier.')

    def string(self) -> str:
        if self.peek() is not None:
            value = self.tokens[self.index].plain_string
            if value is not None:
                self.index += 1
                return value
        self.fail('Expected an unescaped string literal.')

    def uint(self) -> int:
        value = self.peek()
        if value is None or _UINT.fullmatch(value) is None:
            self.fail('Expected a bounded decimal integer literal.')
        self.index += 1
        return int(value)


def _imports(m: _Matcher) -> tuple[str, Span, list[dict]]:
    system, server_span = None, None
    diagnostics = []
    while m.peek() == 'import':
        start = m.index
        m.exact('import')
        if m.accept('{'):
            if system is not None:
                m.fail('Only one named server import is supported.')
            m.exact('system')
            system = m.binding() if m.accept('as') else 'system'
            m.accept(',')
            m.exact('}', 'from')
            if m.string() != _SERVER:
                m.fail('The system binding must come from @minecraft/server.', 'unverified-server-import')
            m.exact(';')
            server_span = m.span(start)
        else:
            specifier = m.string()
            m.exact(';')
            diagnostics.append({'code': 'unresolved-import', 'span': asdict(m.span(start)),
                                'message': f'Side-effect import {specifier!r} is outside this module proof.'})
    if system is None or server_span is None:
        m.fail('Expected a named @minecraft/server system import.', 'missing-server-import')
    return system, server_span, diagnostics


def _effect(m: _Matcher, source: str) -> tuple[EffectAction, Span]:
    start = m.index
    m.exact(source, '.', 'addEffect', '(')
    effect = m.string().removeprefix('minecraft:')
    if effect not in _EFFECTS:
        m.fail('This effect has no proven vanilla mapping.', 'unmapped-effect')
    m.exact(',')
    duration = m.uint()
    if m.accept('*'):
        duration *= m.uint()
    if not 1 <= duration <= 20_000_000:
        m.fail('Effect duration must be in 1..20000000 ticks.', 'invalid-effect-duration')
    m.exact(',', '{', 'amplifier', ':')
    amplifier = m.uint()
    if amplifier > 255:
        m.fail('Effect amplifier must be in 0..255.', 'invalid-effect-amplifier')
    m.accept(',')
    m.exact('}', ')', ';')
    return {'op': 'source_add_status_effect', 'effect': f'minecraft:{effect}', 'duration_ticks': duration,
            'amplifier': amplifier, 'show_particles': None}, m.span(start)


def _tag(m: _Matcher, source: str) -> str:
    m.exact(source, '.', 'hasTag', '(')
    tag = m.string()
    if not _TAG.fullmatch(tag):
        m.fail('Tag is outside the supported literal syntax.', 'unsupported-tag')
    m.exact(')')
    return tag


def _registry(m: _Matcher) -> tuple[str, ...]:
    parenthesized = m.accept('(')
    if parenthesized and m.accept('{'):
        m.exact('itemComponentRegistry', '}')
        registry = ('itemComponentRegistry',)
    else:
        registry = (m.binding(), '.', 'itemComponentRegistry')
    if parenthesized:
        m.exact(')')
    parameter_line = m.tokens[m.index - 1].span.line
    if m.peek() == '=>' and m.tokens[m.index].span.line != parameter_line:
        m.fail('Arrow parameters must not be separated from => by a line terminator.')
    m.exact('=>', '{')
    return registry


def _registration(m: _Matcher, registry: tuple[str, ...], import_span: Span) -> _ConsumePattern:
    start = m.index
    m.exact(*registry, '.', 'registerCustomComponent', '(')
    component = m.string()
    if not _BINDING.fullmatch(component) or len(component) > 255 or component.partition(':')[0] == 'minecraft':
        m.fail('Expected a bounded custom component ID.', 'invalid-component-id')
    m.exact(',', '{')
    handler = m.index
    m.exact('onConsume', '(')
    event = m.binding()
    m.exact(')', '{', 'const')
    source = m.binding()
    if source == event:
        m.fail('Event and source must use distinct bindings.', 'shadowed-source')
    m.exact('=', event, '.', 'source', ';', 'if', '(')
    early_return = m.accept('!')
    m.exact(source, '?.', 'isValid')
    tag = None
    if early_return:
        m.exact(')', 'return', ';')
        if m.accept('if'):
            m.exact('(', '!')
            tag = _tag(m, source)
            m.exact(')', 'return', ';')
    else:
        if m.accept('&&'):
            tag = _tag(m, source)
        m.exact(')', '{')
    action, action_span = _effect(m, source)
    if not early_return:
        m.exact('}')
    m.exact('}')
    handler_span = m.span(handler)
    m.accept(',')
    m.exact('}', ')', ';')
    guards: list[ValidGuard | TagGuard] = [{'op': 'source_valid'}]
    dependencies: list[Dependency] = [
        {'kind': 'registration', 'id': component, 'status': 'proven'},
        {'kind': 'item_binding', 'id': component, 'status': 'unresolved'},
        {'kind': 'effect', 'id': action['effect'], 'status': 'proven'},
    ]
    if tag is not None:
        guards.append({'op': 'source_has_tag', 'tag': tag})
        dependencies.append({'kind': 'tag', 'id': tag, 'status': 'unresolved'})
    return _ConsumePattern(component, guards, action, dependencies, {
        'import': import_span, 'registration': m.span(start), 'handler': handler_span, 'action': action_span,
    })


def recognize_script(path: str, raw: str | bytes) -> dict:
    """Return ordered JSON IR for one module, not a pack-level translation proof.

    ``closed`` describes only the input module. A local-partial pattern accounts
    for a complete inline registration and branch, but another module could
    affect it. Neither result verifies a BP item binding, platform API version,
    other writers, or tag reachability. Spans use half-open decoded text offsets.
    """
    result = {'path': path, 'closed': False, 'patterns': [], 'diagnostics': []}
    if isinstance(raw, bytes):
        if len(raw) > MAX_SOURCE_CHARS * 4:
            result['diagnostics'] = [{'code': 'source-limit', 'message': 'Script exceeds the scanner budget.',
                                      'span': asdict(Span(0, 0, 1, 1))}]
            return result
        try:
            raw = raw.decode('utf-8')
        except UnicodeDecodeError:
            result['diagnostics'] = [{'code': 'invalid-utf8', 'message': 'Script is not valid UTF-8.',
                                      'span': asdict(Span(0, 0, 1, 1))}]
            return result
    scan = scan_script(raw)
    if not scan.complete:
        result['diagnostics'] = [asdict(d) for d in scan.diagnostics]
        return result
    last = scan.tokens[-1].span if scan.tokens else Span(0, 0, 1, 1)
    matcher = _Matcher(scan.tokens, Span(last.end, last.end, last.line, last.column + last.end - last.start))
    try:
        system, import_span, diagnostics = _imports(matcher)
        startup = matcher.index
        matcher.exact(system, '.', 'beforeEvents', '.', 'startup', '.', 'subscribe', '(')
        registry = _registry(matcher)
        if matcher.peek() == '}':
            matcher.fail('Startup must contain at least one supported registration.')
        patterns, seen = [], set()
        while matcher.peek() != '}':
            pattern = _registration(matcher, registry, import_span)
            if pattern.component_id in seen:
                raise _Mismatch('duplicate-registration', 'Component is registered more than once.',
                                pattern.spans['registration'])
            seen.add(pattern.component_id)
            patterns.append(pattern)
        matcher.exact('}', ')', ';')
        startup_span = matcher.span(startup)
        if matcher.peek() is not None:
            matcher.fail('Unaccounted source follows the startup subscription.')
    except _Mismatch as err:
        result['diagnostics'] = [asdict(err)]
        return result
    for pattern in patterns:
        pattern.spans['startup'] = startup_span
        if diagnostics:
            pattern.status = 'local-partial'
    result.update(closed=not diagnostics, patterns=[asdict(p) for p in patterns], diagnostics=diagnostics)
    return result
