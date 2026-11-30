"""Static inventory of untrusted Bedrock JavaScript; never executes or loads JS.

Pass one pack's member mapping (e.g. ``reader.Pack.files``) and its manifest
entry paths to ``analyze_pack_scripts``. A resolved edge names an exact JS
member, not a verified runtime dependency. 'direct-pattern' describes token
shape and an apparent import binding, not validated syntax, reachability,
control flow, effects, or independence. Namespace and named aliases from
``@minecraft/server`` are tracked only through direct dotted members, not
through values returned from calls or across files. Content IDs are spelling
matches in unescaped quoted strings, not validated references. The frozen
records are JSON-ready via ``dataclasses.asdict``; use ``scan_script`` directly
for closed proof matchers.
"""
from collections import deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
import re
from typing import Literal

from .reader import InputError, safe_path
from .script_tokens import MAX_SOURCE_CHARS, ScriptScan, Span, Token, scan_script

Confidence = Literal['direct-pattern', 'candidate']
ModuleKind = Literal['import', 'export', 'dynamic-import']
ModuleStatus = Literal['bedrock', 'external', 'resolved', 'missing', 'unsafe', 'unchecked', 'dynamic', 'unsupported']

MAX_MODULES = 256
_MAX_PACK_BYTES = 2 * 1024 * 1024
_MAX_PACK_TOKENS = 393_216
_BEDROCK = re.compile(r'@minecraft/[a-z][a-z0-9-]*')
_CONTENT_ID = re.compile(r'[a-z0-9_][a-z0-9_.-]*:[a-z0-9_][a-z0-9_./-]*')
_ROOTS = {'world', 'system'}


@dataclass(frozen=True, slots=True)
class Diagnostic:
    path: str
    code: str
    message: str
    span: Span | None = None


@dataclass(frozen=True, slots=True)
class ModuleReference:
    kind: ModuleKind
    specifier: str | None
    status: ModuleStatus
    target: str | None
    span: Span


@dataclass(frozen=True, slots=True)
class ApiUse:
    root: str
    members: tuple[str, ...]
    span: Span
    confidence: Confidence


@dataclass(frozen=True, slots=True)
class EventUse:
    root: str
    phase: str
    event: str
    operation: str
    handler: str | None
    span: Span
    confidence: Confidence


@dataclass(frozen=True, slots=True)
class LiteralReference:
    value: str
    span: Span
    confidence: Literal['candidate'] = 'candidate'


@dataclass(frozen=True, slots=True)
class ScriptAnalysis:
    path: str
    scan: ScriptScan
    modules: tuple[ModuleReference, ...]
    calls: tuple[ApiUse, ...]
    member_accesses: tuple[ApiUse, ...]
    events: tuple[EventUse, ...]
    references: tuple[LiteralReference, ...]
    diagnostics: tuple[Diagnostic, ...]
    independence_proven: Literal[False] = False


@dataclass(frozen=True, slots=True)
class PackScriptAnalysis:
    scripts: tuple[ScriptAnalysis, ...]
    diagnostics: tuple[Diagnostic, ...]
    independence_proven: Literal[False] = False


def _script_path(path: str) -> bool:
    if len(path) > 512 or not path.endswith(('.js', '.mjs')):
        return False
    try:
        safe_path(path)
    except InputError:
        return False
    return True


def _relative(path: str, specifier: str) -> str | None:
    if not _script_path(path) or len(specifier) > 512:
        return None
    segments = specifier.split('/')
    if segments[-1] in {'', '.', '..'}:
        return None  # The specifier ends in a directory, not an exact module member.
    parts = path.split('/')[:-1]
    for part in segments:
        if part == '..':
            if not parts:
                return None
            parts.pop()
        elif part != '.':
            # Validate before normalization: a bad segment cannot be canceled by '..'.
            try:
                safe_path(part)
            except InputError:
                return None
            parts.append(part)
    return '/'.join(parts) if parts else None


def _module_reference(kind: ModuleKind, spec: Token | None, start: Token, path: str,
                      files: Mapping[str, bytes] | None) -> tuple[ModuleReference, Diagnostic | None]:
    value = spec.plain_string if spec else None
    span = spec.span if spec else start.span
    target = None
    code, message = '', ''
    status: ModuleStatus
    if kind == 'dynamic-import':
        status = 'dynamic'
        code, message = 'dynamic-import', 'Review this runtime import manually; it is not followed, even with a literal target.'
    elif value is None:
        status = 'unsupported'
        code, message = 'unsupported-module', 'Use a plain quoted module specifier or review this import/export manually.'
    elif _BEDROCK.fullmatch(value):
        status = 'bedrock'
    elif value.startswith(('./', '../')):
        candidate = _relative(path, value)
        if candidate is None or len(candidate) > 512:
            status = 'unsafe'
            code, message = 'unsafe-module', 'Use a safe relative path within this behavior pack.'
        elif not _script_path(candidate) or (files is not None and candidate not in files):
            status = 'missing'
            code, message = 'missing-module', 'Check the exact in-pack .js or .mjs member path; extensions and indexes are not inferred.'
        else:
            status, target = ('unchecked', None) if files is None else ('resolved', candidate)
    elif value.startswith('/') or '\\' in value or ':' in value or value in {'', '.', '..'}:
        status = 'unsafe'
        code, message = 'unsafe-module', 'Use a safe relative path within this behavior pack.'
    else:
        status = 'external'
        code, message = 'external-module', 'Review this external module manually; only exact in-pack paths are followed.'
    diagnostic = Diagnostic(path, code, message, span) if code else None
    return ModuleReference(kind, value, status, target, span), diagnostic


class _Structure:
    """Token adjacency and delimiter jumps only, not a grammar or scope tree."""

    def __init__(self, tokens: tuple[Token, ...]):
        self.tokens = tokens
        self.closing: dict[int, int] = {}
        self.top_level: set[int] = set()
        stack: list[int] = []
        for i, token in enumerate(tokens):
            if not stack:
                self.top_level.add(i)
            if token.kind in {'template-middle', 'template-tail'}:
                stack.pop()
            if token.kind in {'template-head', 'template-middle'}:
                stack.append(i)
            elif token.kind == 'punctuation':
                if token.text in {'(', '[', '{'}:
                    stack.append(i)
                elif token.text in {')', ']', '}'}:
                    self.closing[stack.pop()] = i

    def at(self, i: int) -> Token | None:
        return self.tokens[i] if 0 <= i < len(self.tokens) else None

    def text(self, i: int) -> str:
        token = self.at(i)
        return token.text if token else ''

    def identifier(self, i: int) -> bool:
        token = self.at(i)
        return token is not None and token.kind == 'identifier'

    def string(self, i: int) -> Token | None:
        token = self.at(i)
        return token if token is not None and token.kind == 'string' else None

    def static_module(self, i: int) -> tuple[int, list[tuple[str, str]], bool]:
        """Return specifier index (-1 if unsupported), bindings, and export relevance."""
        j = i + 1
        bindings = []
        if self.text(i) == 'export':
            if self.text(j) == '{':
                j = self.closing.get(j, j) + 1
                if self.text(j) != 'from':
                    return -1, [], False  # Local export list.
            elif self.text(j) == '*':
                j += 1
                if self.text(j) == 'as' and self.identifier(j + 1):
                    j += 2
            else:
                return -1, [], False  # Local export declaration/expression.
        elif self.string(j):
            return j, [], True
        else:
            if self.identifier(j):
                bindings.append(('default', self.text(j)))
                j += 1
                if self.text(j) == ',':
                    j += 1
                else:
                    return (j + 1 if self.text(j) == 'from' else -1), bindings, True
            if self.text(j) == '*':
                if self.text(j + 1) != 'as' or not self.identifier(j + 2):
                    return -1, [], True
                bindings.append(('*', self.text(j + 2)))
                j += 3
            elif self.text(j) == '{' and j in self.closing:
                end = self.closing[j]
                j += 1
                while j < end:
                    if not self.identifier(j):
                        return -1, [], True
                    exported = local = self.text(j)
                    j += 1
                    if self.text(j) == 'as' and self.identifier(j + 1):
                        local = self.text(j + 1)
                        j += 2
                    bindings.append((exported, local))
                    if j < end and self.text(j) != ',':
                        return -1, [], True
                    if j < end:
                        j += 1
                j = end + 1
            else:
                return -1, [], True
        return (j + 1 if self.text(j) == 'from' else -1), bindings, True

    def handler(self, opening: int) -> str | None:
        j = opening + 1
        if self.text(j + 1) in {',', ')'} and self.identifier(j):
            return self.text(j)
        if self.text(j) == 'async' and self.text(j + 1) != '=>':
            j += 1
        if self.text(j) == 'function' or (self.identifier(j) and self.text(j + 1) == '=>'):
            return 'inline'
        if self.text(j) == '(' and self.text(self.closing.get(j, -2) + 1) == '=>':
            return 'inline'
        return None


def analyze_script(path: str, source: str, *, files: Mapping[str, bytes] | None = None) -> ScriptAnalysis:
    """Inventory one source file without following edges or proving independence."""
    scan = scan_script(source)
    structure = _Structure(scan.tokens)
    text = structure.text
    modules, references, calls, accesses, events = [], [], [], [], []
    diagnostics = [Diagnostic(path, d.code, d.message, d.span) for d in scan.diagnostics]
    aliases: dict[str, str] = {}
    uncertain: dict[str, Span] = {}
    bindings_seen: set[str] = set()
    static_ends: dict[int, int] = {}
    module_end = -1

    def note(token: Token, code: str, message: str) -> None:
        diagnostics.append(Diagnostic(path, code, message, token.span))

    for i, token in enumerate(scan.tokens):
        word = token.text
        if i <= module_end:
            continue
        if word not in {'import', 'export'} or text(i - 1) in {'.', '?.'}:
            continue
        if word == 'import' and text(i + 1) == '(':
            after_args = structure.closing.get(i + 1, -2) + 1
            if (i not in structure.top_level and text(i - 1) in {'{', ',', ';', '}', '*', 'static', 'async'}
                    and text(after_args) == '{'
                    and scan.tokens[after_args - 1].span.line == scan.tokens[after_args].span.line):
                continue  # Method-shaped use, not a runtime import.
            kind: ModuleKind = 'dynamic-import'
            spec = structure.string(i + 2) if text(i + 3) in {')', ','} else None
        elif i in structure.top_level and text(i + 1) != '.':
            kind = 'import' if word == 'import' else 'export'
            spec_index, bindings, relevant = structure.static_module(i)
            if not relevant:
                continue
            spec = structure.string(spec_index)
            if spec is not None:
                module_end = static_ends[i] = spec_index
                for exported, local in bindings:
                    if local in bindings_seen:
                        uncertain.setdefault(local, token.span)
                    bindings_seen.add(local)
                    if spec.plain_string == '@minecraft/server' and exported in _ROOTS | {'*'}:
                        aliases[local] = exported
        else:
            continue
        ref, diagnostic = _module_reference(kind, spec, token, path, files)
        modules.append(ref)
        if diagnostic:
            diagnostics.append(diagnostic)

    # Scan alias occurrences outside static declarations. Any non-direct use of
    # a name may be a declaration, reassignment or escape; downgrade the entire
    # file for that alias instead of making claims about its lexical scope.
    module_end = -1
    used_aliases: list[tuple[int, Token, str]] = []
    for i, token in enumerate(scan.tokens):
        if i <= module_end:
            continue
        if i in static_ends:
            module_end = static_ends[i]
            continue
        word = token.text
        if token.kind == 'string':
            plain = token.plain_string
            if plain is None:
                note(token, 'escaped-literal', 'Review escaped strings manually; they are not decoded as dependency IDs.')
            elif _CONTENT_ID.fullmatch(plain):
                references.append(LiteralReference(plain, token.span))
        if word not in aliases or text(i - 1) in {'.', '?.'}:
            continue
        if text(i + 1) in {'[', '?.'}:
            note(token, 'indirect-api', 'Review computed or optional API access manually; it is not a direct member pattern.')
        if text(i + 1) != '.':
            if text(i + 1) not in {'[', '?.'}:
                uncertain.setdefault(word, token.span)
            continue
        used_aliases.append((i, token, aliases[word]))

    for i, token, root in used_aliases:
        j = i + 1
        if root == '*':
            root = text(j + 1)
            if root not in _ROOTS:
                continue
            j += 2
        members = []
        while text(j) == '.' and structure.identifier(j + 1):
            members.append(text(j + 1))
            j += 2
        if text(j) in {'[', '?.'}:
            note(token, 'indirect-api', 'Review computed or optional API access manually; it is not a direct member pattern.')
        if not members:
            continue
        shadowed = token.text in uncertain
        confidence: Confidence = 'candidate' if shadowed or not scan.complete else 'direct-pattern'
        span = Span(token.span.start, scan.tokens[j - 1].span.end, token.span.line, token.span.column)
        use = ApiUse(root, tuple(members), span, confidence)
        if text(j) != '(':
            accesses.append(use)
            continue
        calls.append(use)
        if len(members) == 3 and members[0] in {'beforeEvents', 'afterEvents'} and members[2] in {'subscribe', 'unsubscribe'}:
            handler = structure.handler(j)
            if handler is None:
                note(token, 'handler-uncertain', 'Trace this handler expression manually; only named or inline handler shapes are inventoried.')
            events.append(EventUse(root, *members, handler, span, confidence))
    for name, span in uncertain.items():
        if name in aliases:
            diagnostics.append(Diagnostic(path, 'binding-uncertain',
                                          f'Review possible shadowing, reassignment or escape of import {name!r}.', span))
    return ScriptAnalysis(path, scan, tuple(modules), tuple(calls), tuple(accesses), tuple(events),
                          tuple(references), tuple(sorted(diagnostics, key=lambda d: d.span.start if d.span else -1)))


def analyze_pack_scripts(files: Mapping[str, bytes], entries: Iterable[str]) -> PackScriptAnalysis:
    """Inventory explicit entries and their static relative imports/re-exports.

    Visits are deterministic (entry order, then import source order). Resolution
    never asks a filesystem, runtime or other pack to satisfy a dependency.
    """
    scripts: list[ScriptAnalysis] = []
    diagnostics: list[Diagnostic] = []
    pending: deque[str] = deque()
    seen: set[str] = set()
    total_bytes = total_tokens = 0
    module_limit = False

    def queue(path: str) -> None:
        nonlocal module_limit
        if path in seen:
            return
        if len(seen) == MAX_MODULES:
            if not module_limit:
                diagnostics.append(Diagnostic(path, 'module-limit', f'Graph exceeds {MAX_MODULES} modules; review unvisited scripts manually.'))
                module_limit = True
            return
        seen.add(path)
        pending.append(path)

    for index, path in enumerate(entries):
        # Bound even streams of duplicate entries.
        if index == MAX_MODULES:
            if not module_limit:
                diagnostics.append(Diagnostic(path, 'module-limit', f'Graph exceeds {MAX_MODULES} entries; review unvisited scripts manually.'))
                module_limit = True
            break
        queue(path)
    while pending:
        path = pending.popleft()
        if not _script_path(path):
            diagnostics.append(Diagnostic(path, 'unsafe-entry', 'Supply a safe in-pack .js or .mjs entry path.'))
            continue
        raw = files.get(path)
        if raw is None:
            diagnostics.append(Diagnostic(path, 'missing-entry', 'Check that this entry exists at its exact path in the supplied pack.'))
            continue
        if len(raw) > MAX_SOURCE_CHARS:
            diagnostics.append(Diagnostic(path, 'source-limit', f'Script exceeds {MAX_SOURCE_CHARS} bytes; review or split it manually.'))
            continue
        total_bytes += len(raw)
        if total_bytes > _MAX_PACK_BYTES:
            diagnostics.append(Diagnostic(path, 'pack-source-limit', 'Script graph exceeds its byte budget; review unvisited scripts manually.'))
            break
        try:
            source = raw.decode('utf-8')
        except UnicodeDecodeError:
            diagnostics.append(Diagnostic(path, 'invalid-utf8', 'Save this script as UTF-8 or review it manually.'))
            continue
        script = analyze_script(path, source, files=files)
        total_tokens += len(script.scan.tokens)
        if total_tokens > _MAX_PACK_TOKENS:
            diagnostics.append(Diagnostic(path, 'pack-token-limit', 'Script graph exceeds its token budget; review unvisited scripts manually.'))
            break
        scripts.append(script)
        for edge in script.modules:
            if edge.target is not None:
                queue(edge.target)
    return PackScriptAnalysis(tuple(scripts), tuple(diagnostics))
