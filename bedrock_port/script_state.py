"""Pack-local state inventory. Sites and key groups are leads, never data-flow proof."""
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import asdict

from .script_analysis import PackScriptAnalysis, _Structure
from .script_patterns import _RESERVED
from .script_tokens import Span

MAX_STATE_SITES = 2048
_METHODS = {
    'hasTag': ('tag', 'read', (1,)), 'addTag': ('tag', 'write', (1,)),
    'removeTag': ('tag', 'remove', (1,)), 'getTags': ('tag', 'read', (0,)),
    'getDynamicProperty': ('dynamic-property', 'read', (1,)),
    'setDynamicProperty': ('dynamic-property', 'write', (1, 2)),
    'getDynamicPropertyIds': ('dynamic-property', 'read', (0,)),
    'clearDynamicProperties': ('dynamic-property', 'remove', (0,)),
    'getState': ('block-state', 'read', (1,)), 'withState': ('block-state', 'derive', (2,)),
    'triggerEvent': ('entity-event', 'write', (1,)),
    'runCommand': ('command', 'unknown', (1,)), 'runCommandAsync': ('command', 'unknown', (1,)),
}
_SCHEDULERS = {'run', 'runTimeout', 'runInterval', 'runJob'}
_GROUP_OPERATIONS = {'read': 'reads', 'write': 'writes', 'remove': 'removals', 'derive': 'derivations'}
_WRAPPER_ARITIES = {'getDynamicProperty': 3, 'setDynamicProperty': 4}


class _Inventory:
    def __init__(self, script):
        self.script = script
        self.structure = _Structure(script.scan.tokens)
        self.tokens = self.structure.tokens
        self.close = self.structure.closing
        self.text = self.structure.text
        self.ident = self.structure.identifier
        self.parent = {}
        self.labels = defaultdict(list)
        self.constants = {}
        self.non_member_names = defaultdict(list)
        self.sources = {}
        self.functions = {}
        self.direct = {x.span.start: x for x in script.calls if x.confidence == 'direct-pattern'}
        self.events = {x.span.start: x for x in script.events if x.confidence == 'direct-pattern'}
        self._index()

    def span(self, start, end):
        first = self.tokens[start].span
        return asdict(Span(first.start, self.tokens[end - 1].span.end, first.line, first.column))

    def _label(self, body, kind, name, start, end):
        self.labels[body].append(dict(kind=kind, name=name, span=self.span(start, end)))

    def _index(self):
        # Delimiter ancestry includes template substitutions, never template raw
        # text. Map only a complete template to an argument-skipping jump.
        stack = []
        templates = []
        names = Counter()
        for i, t in enumerate(self.tokens):
            if t.kind in {'template-middle', 'template-tail'}:
                stack.pop()
                if t.kind == 'template-tail':
                    self.close[templates.pop()] = i
            self.parent[i] = stack[-1] if stack else None
            if t.kind == 'template-head':
                templates.append(i)
            if t.kind in {'template-head', 'template-middle'} or (t.kind == 'punctuation' and t.text in {'{', '[', '('}):
                stack.append(i)
            elif t.kind == 'punctuation' and t.text in {'}', ']', ')'}:
                stack.pop()
            if t.kind == 'identifier' and self.text(i - 1) not in {'.', '?.'}:
                names[t.text] += 1
                if self.text(i + 1) not in {'.', '?.', '['}:
                    self.non_member_names[t.text].append(i)
        candidates = {}
        for i, t in enumerate(self.tokens):
            word = t.text
            if word == 'const' and self.text(i - 1) in {'', '{', '}', ';', 'export'}:
                if self.ident(i + 1) and self.text(i + 2) == '=' and self.text(i + 4) in {';', '}'}:
                    if (value := self.tokens[i + 3].plain_string) is not None:
                        candidates[self.text(i + 1)] = i, value
            if word in {'if', 'for', 'while', 'switch', 'catch'} and self.text(i - 1) not in {'.', '?.'}:
                header = self.close.get(i + 1)
                if self.text(i + 1) == '(' and header is not None:
                    body = header + 1
                    if word in {'if', 'while', 'switch'}:
                        self._label(i + 1, 'condition', word, i, body)
                    if self.text(body) == '{' and body in self.close:
                        self._label(body, 'branch', word, i, self.close[body] + 1)
            if word == 'else' and self.text(i + 1) == '{' and i + 1 in self.close:
                self._label(i + 1, 'branch', word, i, self.close[i + 1] + 1)
            if word == 'function' and self.ident(i + 1) and self.text(i + 2) == '(':
                body = self.close.get(i + 2, -2) + 1
                if self.text(body) == '{' and body in self.close:
                    self.functions[body] = dict(name=self.text(i + 1), span=self.span(i, self.close[body] + 1))
            if word == 'onConsume' and self.text(i - 1) in {'{', ','} and self.ident(i + 2) and self.text(i + 1) == '(' and self.text(i + 3) == ')':
                body = i + 4
                if self.text(body) == '{' and body in self.close:
                    self._label(body, 'handler', word, i, self.close[body] + 1)
                    if (self.text(body + 1) == 'const' and self.ident(body + 2)
                            and [self.text(body + k) for k in range(3, 8)] == ['=', self.text(i + 2), '.', 'source', ';']):
                        name = self.text(body + 2)
                        uses = self.non_member_names[name]
                        if bisect_left(uses, self.close[body]) - bisect_left(uses, body) == 1:
                            self.sources[body] = (name, body + 2, self.span(body + 1, body + 8))
            use = self.direct.get(t.span.start)
            if use is not None:
                self._api_context(i, use)
        # A key can be aliased only while each bare name occurrence is either
        # this declaration or the sole expression in a recognizable key slot.
        # This rejects shadows, escapes and reassignments rather than modeling JS bindings.
        for name, (declaration, value) in candidates.items():
            self.constants[name] = [declaration, value, names[name] - 1]

    def _api_context(self, start, use):
        opening = start + 1
        while self.text(opening) == '.' and self.ident(opening + 1):
            opening += 2
        if self.text(opening) != '(' or opening not in self.close:
            return
        event = self.events.get(use.span.start)
        if event and event.operation == 'subscribe':
            kind = 'event'
        elif use.root == 'system' and len(use.members) == 1 and use.members[0] in _SCHEDULERS:
            kind = 'scheduler'
        else:
            return
        end = self.close[opening]
        first = opening + 1
        args = self._args(opening, 1)
        if not args:
            return
        param = first + (self.text(first) == 'async' and self.text(first + 1) != '=>')
        if self.text(param) == 'function':
            param += 1
            if self.ident(param):
                param += 1
            body = self.close.get(param, -2) + 1
            if self.text(param) != '(' or self.text(body) != '{':
                return
        else:
            arrow = self.close.get(param, param) + 1
            body = arrow + 1 if self.text(arrow) == '=>' else -1
        if not first <= body < end:
            return
        # A call-parent label applies to expression-bodied arrows only; a
        # block-bodied callback label cannot spill into a delay argument.
        block = self.text(body) == '{'
        tail = args[0][1] - 1
        if tail < body or block and self.close.get(body) != tail:
            return
        row = dict(kind=kind, name='.'.join((use.root, *use.members)), span=self.span(start, end + 1))
        if block:
            self.labels[body].append(row)
        else:
            self.labels[opening].append(dict(row, expression_start=body, expression_end=tail + 1))

    def _args(self, opening, maximum):
        end = self.close[opening]
        first = i = opening + 1
        result = []
        while i < end:
            if self.text(i) == ',':
                result.append((first, i))
                if len(result) >= maximum:
                    return result
                first = i + 1
            i = self.close.get(i, i) + 1
        if first < end:
            result.append((first, end))
        return result

    def _access(self, i):
        t = self.tokens[i]
        if t.kind == 'identifier' and t.text in _METHODS and self.text(i - 1) in {'.', '?.'}:
            args = i + 1
            optional = self.text(i - 1) == '?.' or self.text(args) == '?.'
            return t.text, i - 2, args + (self.text(args) == '?.'), optional
        if t.kind == 'string' and (name := t.plain_string) in _METHODS and self.text(i - 1) == '[' and self.text(i + 1) == ']':
            optional = self.text(i - 2) == '?.'
            receiver = i - (3 if optional else 2)
            # A standalone array or a computed method name is not a member
            # invocation. Optional access and an expression-ending receiver
            # are the only computed shapes admitted to this inventory.
            token = self.structure.at(receiver)
            if not optional and not (token and (token.text in {')', ']', 'this', 'super'} or
                                                 token.kind == 'identifier' and token.text not in _RESERVED)):
                return None
            args = i + 2
            return name, receiver, args + (self.text(args) == '?.'), True
        return None

    def _receiver(self, end):
        start = end
        members = []
        optional = False
        while self.ident(start) and len(members) < 16:
            members.append(self.text(start))
            if self.text(start - 1) not in {'.', '?.'}:
                break
            optional |= self.text(start - 1) == '?.'
            start -= 2
        if not self.ident(start) or self.text(start - 1) in {'.', '?.'}:
            start = max(0, start)  # Only an expression tail is available.
            members.clear()
        if not members and self.text(end) not in {')', ']'}:
            return None
        return start, dict(members=members[::-1], span=self.span(start, end + 1), scope='unknown', origin_span=None), optional

    def _ancestry(self, i):
        parent = self.parent[i]
        while parent is not None:
            yield parent
            parent = self.parent[parent]

    def _raw_sites(self, *, count_aliases):
        for i in range(len(self.tokens)):
            access = self._access(i)
            if not access:
                continue
            method, receiver_end, opening, indirect = access
            if self.text(opening) != '(' or opening not in self.close or receiver_end < 0:
                continue
            shape = self._receiver(receiver_end)
            if shape is None:
                continue
            start, receiver, optional = shape
            args = self._args(opening, _WRAPPER_ARITIES.get(method, 2) + 1)
            kind, operation, arities = _METHODS[method]
            malformed = any(a == b or self.text(a) == '...' for a, b in args)
            indirect |= optional or self.text(start - 1) == 'new' or malformed or kind == 'command'
            first, after = args[0] if args else (opening + 1, opening + 1)
            if count_aliases and after == first + 1 and not malformed and self.ident(first) and self.text(first) in self.constants:
                self.constants[self.text(first)][2] -= 1
            wrapper = not indirect and len(args) == _WRAPPER_ARITIES.get(method)
            indirect |= len(args) not in arities
            yield start, receiver_end, receiver, opening, method, kind, operation, indirect, wrapper, first, after, args

    def sites(self):
        # Use two scans, not an unbounded intermediate list of site rows. The
        # first validates name occurrences before any alias is reported.
        for _ in self._raw_sites(count_aliases=True):
            pass
        for start, receiver_end, receiver, opening, method, kind, operation, indirect, wrapper, first, after, args in self._raw_sites(count_aliases=False):
            key = key_origin = None
            parents = list(self._ancestry(start))
            close = self.close[opening]
            if after == first + 1 and kind != 'command':
                key = self.tokens[first].plain_string
                if key is not None:
                    key_origin = self.span(first, after)
                elif self.ident(first) and (binding := self.constants.get(self.text(first))) and binding[2] == 0:
                    declaration, value, _ = binding
                    scope = self.parent[declaration]
                    if declaration < first and (scope is None or scope in parents):
                        key, key_origin = value, self.span(declaration, declaration + 4)
            if method == 'setDynamicProperty' and len(args) == 1:
                operation = 'remove'
            context = []
            for parent in reversed(parents):
                for label in self.labels.get(parent, ()):
                    if 'expression_start' not in label or label['expression_start'] <= start < label['expression_end']:
                        context.append(dict(kind=label['kind'], name=label['name'], span=label['span']))
            use = self.direct.get(self.tokens[start].span.start)
            confidence = 'untyped-call'
            if use and use.root == 'world' and use.members == (method,) and kind == 'dynamic-property':
                receiver.update(scope='world')
                confidence = 'api-call'
            for parent in parents:
                if parent in self.sources:
                    name, origin, origin_span = self.sources[parent]
                    if receiver_end == start and receiver['members'] == [name] and start > origin:
                        receiver.update(scope='entity-source-candidate', origin_span=origin_span)
                    break
            application = None
            if method == 'withState' and len(receiver['members']) >= 2 and receiver['members'][-1] == 'permutation':
                receiver.update(scope='block-permutation-candidate')
                outer = self.parent[start]
                if (outer == start - 1 and self.text(outer - 1) == 'setPermutation' and self.text(outer - 2) == '.'
                        and self.close.get(outer) == close + 1):
                    target = self._receiver(outer - 3)
                    if target and target[1]['members'] == receiver['members'][:-1] and not target[2] and not indirect:
                        application = self.span(target[0], close + 2)
            if not self.script.scan.complete:
                confidence = 'incomplete-scan'
            elif wrapper and key is not None and receiver['members'] and receiver['scope'] == 'unknown':
                confidence = 'wrapper-candidate'
            elif indirect:
                confidence = 'indirect'
            yield dict(path=self.script.path, span=self.span(start, close + 1), method=method, kind=kind,
                       operation=operation, confidence=confidence, key=key,
                       key_span=self.span(first, after) if after > first else None, key_origin=key_origin,
                       receiver=receiver, context=context, function=next((self.functions[p] for p in parents if p in self.functions), None),
                       application_span=application)


def analyze_state_flow(analysis: PackScriptAnalysis) -> dict:
    """Return JSON-ready evidence for one bounded ``analyze_pack_scripts`` result.

    ``keys`` groups exact spellings by operation family. Its integer references
    index ``sites``, in pack-visit and token order, not execution order. A key
    match may join different objects, scopes, or user-defined methods. ``wrapper_keys``
    separately co-indexes three-argument getter and four-argument setter shapes
    by exact script, receiver spelling and literal argument; no implementation,
    key construction, or receiver identity is inferred. Indirect, unknown-key
    and incomplete-scan sites stay in ``sites`` for manual tracing. An empty
    list never proves no writer, remover, or competing behavior exists.
    """
    sites = []
    groups = {}
    wrappers = {}
    diagnostics = [asdict(d) for d in analysis.diagnostics]
    diagnostics.extend(asdict(d) for script in analysis.scripts for d in script.diagnostics)
    for script in analysis.scripts:
        for row in _Inventory(script).sites():
            if len(sites) >= MAX_STATE_SITES:
                diagnostics.append(dict(path=script.path, code='state-site-limit', span=row['span'],
                                        message='State inventory stopped at its site limit; review omitted sites manually.'))
                break
            key = row['key']
            if key is not None and row['confidence'] in {'api-call', 'untyped-call'}:
                group = groups.setdefault((row['kind'], key), dict(kind=row['kind'], key=key, reads=[], writes=[], removals=[], derivations=[]))
                group[_GROUP_OPERATIONS[row['operation']]].append(len(sites))
            elif row['confidence'] == 'wrapper-candidate':
                receiver = row['receiver']['members']
                group = wrappers.setdefault((row['path'], tuple(receiver), key),
                                            dict(path=row['path'], receiver=receiver, key=key, reads=[], writes=[]))
                group[_GROUP_OPERATIONS[row['operation']]].append(len(sites))
            sites.append(row)
        else:
            continue
        break
    return dict(sites=sites, keys=list(groups.values()), wrapper_keys=list(wrappers.values()),
                diagnostics=diagnostics, execution_proven=False)
