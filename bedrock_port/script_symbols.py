"""Bounded ES-module binding proof over the scanner's exact, pack-local edges.

The declaration grammar is deliberately smaller than JavaScript. Finding an
export does not prove evaluation, handler behavior, or native IR support.
"""
from collections import defaultdict, deque
from dataclasses import dataclass
import re

from .script_analysis import Diagnostic, _Structure
from .script_patterns import _RESERVED
from .script_tokens import Span


# Further bound the work when many distinct names query the same star graph.
_RESOLUTION_WORK = 2 * 1024 * 1024
_LEGACY_NUMBER = re.compile(r'0[0-9_]')


@dataclass(frozen=True)
class _Request:
    name: str
    alias: str


@dataclass(frozen=True)
class _Dependency:
    requests: tuple[_Request, ...]
    kind: str


@dataclass(frozen=True)
class _Binding:
    name: str
    edge: int | None = None


@dataclass(frozen=True)
class _Result:
    status: str
    path: str | None = None
    name: str | None = None

    def row(self):
        return dict(status=self.status, origin=dict(path=self.path, binding=self.name) if self.path else None)


@dataclass
class _Mismatch(Exception):
    code: str
    message: str
    span: Span


class _Declarations:
    """Parse supported module items from the beginning, never resume after an unknown statement."""

    def __init__(self, script):
        self.script = script
        self.structure = _Structure(script.scan.tokens)
        self.references = {edge.span.start: i for i, edge in enumerate(script.modules)}
        self.dependencies = {}
        self.locals = {}
        self.exports = {}
        self.stars = {}  # Ordered set of exact target paths (or None for an unverified target).
        self.evaluation_unproven = None
        self.error = None
        self.i = 0
        if not script.scan.complete:
            return
        try:
            while self.token():
                self.statement()
            for name, (binding, span) in self.exports.items():
                if binding.edge is None and binding.name != '*default*' and binding.name not in self.locals:
                    raise _Mismatch('unresolved-local-export', f'No module binding for export {name!r}.', span)
        except _Mismatch as error:
            self.error = Diagnostic(script.path, error.code, error.message, error.span)

    @property
    def complete(self):
        return self.script.scan.complete and self.error is None

    def token(self):
        return self.structure.at(self.i)

    def text(self):
        return self.structure.text(self.i)

    def span(self):
        return (self.token() or self.structure.tokens[-1]).span

    def fail(self, message, code='unproven-module-syntax'):
        raise _Mismatch(code, message, self.span())

    def accept(self, word):
        if self.text() == word:
            self.i += 1
            return True
        return False

    def expect(self, word):
        if not self.accept(word):
            self.fail(f'Expected {word!r} in the supported ES module declaration grammar.')

    def name(self, binding=False):
        token = self.token()
        if not token or token.kind != 'identifier' or binding and token.text in _RESERVED:
            self.fail('Expected a plain, non-reserved ES module binding.' if binding else 'Expected a plain export name.',
                      'invalid-module-binding' if binding else 'unproven-module-syntax')
        self.i += 1
        return token.text

    def declare(self, name, binding, span):
        if name in self.locals:
            raise _Mismatch('duplicate-module-binding', f'Duplicate module binding {name!r}.', span)
        self.locals[name] = binding

    def export(self, name, binding, span):
        if name in self.exports:
            raise _Mismatch('duplicate-module-export', f'Duplicate module export {name!r}.', span)
        self.exports[name] = binding, span

    def end(self, *, module=False):
        if self.accept(';') or not self.token() or self.text() == '}':
            return
        if self.span().line != self.structure.tokens[self.i - 1].span.line:
            if module or self.text() in {'import', 'export', 'const', 'let', 'var', 'function'}:
                return
        self.fail('Use a statement terminator in the supported ES module grammar.')

    def specifier(self, requests, kind):
        token = self.token()
        index = self.references.get(token.span.start) if token else None
        if index is None or token.plain_string is None:
            self.fail('Expected a scanner-identified plain module specifier.')
        self.i += 1
        # Also enforced on inventory edges that occur after an unmodeled body.
        if self.text() in {'assert', 'with'}:
            self.fail('Import and export attributes are outside the supported grammar.', 'unsupported-import-attributes')
        self.end(module=True)
        self.dependencies[index] = _Dependency(tuple(requests), kind)
        return index

    def names(self, imports=False):
        self.expect('{')
        names = []
        while not self.accept('}'):
            span = self.span()
            name = self.name()
            alias = self.name(binding=imports) if self.accept('as') else name
            if imports and alias in _RESERVED:
                raise _Mismatch('invalid-module-binding', 'Expected a plain, non-reserved ES module binding.', span)
            names.append((_Request(name, alias), span))
            if not self.accept(','):
                self.expect('}')
                break
        return names

    def imports(self):
        if self.token() and self.token().kind == 'string':
            self.specifier((), 'side-effect')
            return
        bindings = []
        if self.text() not in {'{', '*'}:
            span = self.span()
            bindings.append((_Request('default', self.name(binding=True)), span))
            if not self.accept(','):
                self.expect('from')
                return self.finish_import(bindings)
        if self.accept('*'):
            self.expect('as')
            span = self.span()
            bindings.append((_Request('*', self.name(binding=True)), span))
        else:
            bindings.extend(self.names(imports=True))
        self.expect('from')
        self.finish_import(bindings)

    def finish_import(self, bindings):
        index = self.specifier((request for request, _ in bindings), 'symbols')
        for request, span in bindings:
            self.declare(request.alias, _Binding(request.name, index), span)

    def function(self, *, anonymous=False):
        name = '*default*' if anonymous and self.text() == '(' else self.name(binding=True)
        self.expect('(')
        params = set()
        while not self.accept(')'):
            span = self.span()
            param = self.name(binding=True)
            if param in params:
                raise _Mismatch('duplicate-module-binding', f'Duplicate function parameter {param!r}.', span)
            params.add(param)
            if not self.accept(','):
                self.expect(')')
                break
        self.expect('{')
        if self.text() == 'return':
            line = self.span().line
            self.i += 1
            if self.text() not in {';', '}'}:
                if self.span().line != line or not self.literal() and not self.reference():
                    self.fail('Only an empty function or a simple return is supported.')
            self.accept(';')
        self.expect('}')
        return name

    def literal(self):
        token = self.token()
        if token and (token.plain_string is not None or token.text in {'true', 'false', 'null'}
                      or token.kind == 'number' and not _LEGACY_NUMBER.match(token.text)):
            self.i += 1
            return True
        return False

    def reference(self):
        token = self.token()
        if token and token.kind == 'identifier' and token.text not in _RESERVED:
            self.i += 1
            return True
        return False

    def initializer(self):
        if self.literal():
            return
        span = self.span()
        if not self.reference():
            self.fail('Only simple ES module initializers are inventoried.')
        if self.accept('('):
            self.expect(')')
        # A simple reference can still throw (e.g. TDZ); a call may have effects.
        self.evaluation_unproven = self.evaluation_unproven or span

    def statement(self):
        span = self.span()
        if self.accept(';'):
            return
        if self.accept('import'):
            self.imports()
            return
        exported = self.accept('export')
        default = exported and self.accept('default')
        if exported and not default and self.accept('*'):
            namespace = self.name() if self.accept('as') else None
            self.expect('from')
            index = self.specifier((_Request('*', namespace),) if namespace else (), 'symbols')
            if namespace:
                self.export(namespace, _Binding('*', index), span)
            else:
                    self.stars[self.script.modules[index].target] = None
            return
        if exported and not default and self.text() == '{':
            names = self.names()
            index = (self.specifier((request for request, _ in names), 'symbols') if self.accept('from') else None)
            if index is None:
                self.end()
            for request, location in names:
                self.export(request.alias, _Binding(request.name, index), location)
            return
        if self.accept('function'):
            name = self.function(anonymous=default)
            if name != '*default*':
                self.declare(name, _Binding(name), span)
        elif default:
            name = '*default*'
            self.initializer()
            self.end()
        elif self.text() in {'const', 'let', 'var'}:
            kind = self.text()
            self.i += 1
            while True:
                location = self.span()
                name = self.name(binding=True)
                if self.accept('='):
                    self.initializer()
                elif kind == 'const':
                    self.expect('=')
                self.declare(name, _Binding(name), location)
                if exported:
                    self.export(name, _Binding(name), location)
                if not self.accept(','):
                    break
            self.end()
            return
        else:
            self.fail('Top-level statement is outside the supported ES module declaration grammar.')
        if exported:
            self.export('default' if default else name, _Binding(name), span)


class SymbolLinker:
    """One pack's symbol/evaluation evidence. Does not load or execute sources."""

    def __init__(self, scripts, edge_kinds):
        self.modules = {script.path: _Declarations(script) for script in scripts}
        self.edge_kinds = edge_kinds
        self._results = {}
        self._work = _RESOLUTION_WORK
        self.bindings = {}
        for path, module in self.modules.items():
            for index, dependency in module.dependencies.items():
                edge = module.script.modules[index]
                if not (edge.specifier or '').startswith(('./', '../')) or dependency.kind != 'symbols':
                    continue
                self.bindings[path, index] = [dict(requested=request.name, alias=request.alias,
                                                  **self._resolve(edge.target, request.name).row())
                                              for request in dependency.requests]
        self.neutral = self._neutral_modules()

    def _resolve(self, path, name):
        key = path, name
        if key not in self._results:
            self._results[key] = self._walk_export(key)
        return self._results[key]

    def _walk_export(self, key):
        # DFS over export inquiries, not modules. Track only active inquiries as
        # cycles; converging stars to the same originating binding are not ambiguous.
        stack = [(key, False)]
        active, seen, origins = set(), set(), set()
        cyclic = unverified = False
        while stack:
            self._work -= 1
            if self._work < 0:
                return _Result('symbol-resolution-limit')
            (path, name), finished = stack.pop()
            state = path, name
            if finished:
                active.remove(state)
                seen.add(state)
                continue
            if state in active:
                cyclic = True
                continue
            if state in seen:
                continue
            module = self.modules.get(path)
            if module is None or not module.complete or any(c in path for c in '%#'):
                unverified = True
                seen.add(state)
                continue
            if name == '*':
                origins.add((path, name))
                continue
            if name in module.exports:
                binding, _ = module.exports[name]
                if binding.edge is None:
                    binding = module.locals.get(binding.name, binding)
                if binding.edge is None:
                    origins.add((path, binding.name))
                    continue
                edge = module.script.modules[binding.edge]
                next_states = [(edge.target, binding.name)]
            else:
                next_states = [(target, name) for target in module.stars] if name != 'default' else ()
            active.add(state)
            stack.append((state, True))
            stack.extend((target, False) for target in reversed(next_states))
        if len(origins) > 1:
            return _Result('ambiguous-export')
        if unverified:
            return _Result('unverified-export')
        if origins:
            return _Result('resolved', *next(iter(origins)))
        return _Result('cyclic-export' if cyclic else 'missing-export')

    def _neutral_modules(self):
        # Topological proof: a complete, inert module is evaluation-neutral only
        # if every followed dependency is also proven neutral. Cycles never seed it.
        dependents = defaultdict(list)
        remaining = {}
        for path, module in self.modules.items():
            if not self.locally_neutral(path):
                continue
            dependencies = {edge.target for edge in module.script.modules}
            remaining[path] = len(dependencies)
            for target in dependencies:
                dependents[target].append(path)
        ready = deque(path for path, count in remaining.items() if not count)
        neutral = set()
        while ready:
            path = ready.popleft()
            neutral.add(path)
            for dependent in dependents[path]:
                remaining[dependent] -= 1
                if not remaining[dependent]:
                    ready.append(dependent)
        return neutral

    def declaration_error(self, path):
        return self.modules[path].error

    def syntax_supported(self, path):
        return self.modules[path].complete

    def local_initializers_proven(self, path):
        return self.modules[path].evaluation_unproven is None

    def locally_neutral(self, path):
        module = self.modules[path]
        return (module.complete and self.local_initializers_proven(path)
                and len(module.dependencies) == len(module.script.modules)
                and all(edge.status == 'resolved' and edge.target in self.modules
                        and not any(c in edge.target for c in '%#')
                        and self.edge_kinds[path][i] in {'side-effect', 'local-symbols'}
                        and all(row['status'] == 'resolved' for row in self.bindings.get((path, i), ()))
                        for i, edge in enumerate(module.script.modules)))

    def exports(self, path):
        module = self.modules[path]
        return [dict(name=name, **self._resolve(path, name).row()) for name in module.exports]

    def module_evidence(self, path):
        module = self.modules[path]
        return dict(syntax='supported' if module.complete else 'unproven',
                    evaluation='neutral' if path in self.neutral else 'unproven',
                    reason=None if path in self.neutral else module.error.code if module.error else
                    'unproven-initializer' if module.evaluation_unproven else
                    'incomplete-scan' if not module.script.scan.complete else 'unproven-dependency')
