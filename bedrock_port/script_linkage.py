"""Conservative ES module linkage and potential registration sites, not execution."""
from dataclasses import asdict


_REGISTRATION = 'registerCustomComponent'
_REGISTRIES = {'itemComponentRegistry', 'blockComponentRegistry'}


def import_linkages(script):
    """Keep member resolution separate from supported linkage. No local symbol loader."""
    tokens = script.scan.tokens
    indices = {token.span.start: i for i, token in enumerate(tokens)}
    for edge in script.modules:
        if edge.kind == 'dynamic-import':
            yield 'dynamic'
            continue
        i = indices[edge.span.start]
        before = tokens[i - 1].text if i else ''
        following = tokens[i + 1] if i + 1 < len(tokens) else None
        if following and (following.text == 'with' or (following.text == 'assert' and (
                following.span.line == edge.span.line or i + 2 < len(tokens) and tokens[i + 2].text == '{'))):
            yield 'unsupported-import-attributes'
        elif following and following.text != ';' and following.span.line == edge.span.line:
            yield 'unsupported-import-terminator'
        elif edge.specifier and edge.specifier.startswith(('./', '../')):
            yield 'side-effect' if edge.kind == 'import' and before == 'import' else 'unsupported-symbol-linkage'
        else:
            yield 'platform-declaration' if edge.status == 'bedrock' else 'unverified'


def registration_attempts(tokens):
    """Inventory literal names and opaque registration access; only a matcher can prove a site."""
    def token(i):
        return tokens[i] if 0 <= i < len(tokens) else None

    def text(i):
        return t.text if (t := token(i)) else ''

    def name(i):
        return (t.plain_string if t.kind == 'string' else t.text) if (t := token(i)) else None

    for i, t in enumerate(tokens):
        if t.kind == 'identifier' and t.text == _REGISTRATION:
            end = i
        elif t.kind == 'string' and t.plain_string == _REGISTRATION and text(i - 1) == '[' and text(i + 1) == ']':
            end = i + 1
        elif name(i) in _REGISTRIES and (t.kind == 'identifier' or text(i - 1) == '[' and text(i + 1) == ']'):
            member = i + (2 if t.kind == 'string' else 1)
            if text(member) == '?.':
                member += 1
            if text(member) == '[' and not (name(member + 1) == _REGISTRATION and text(member + 2) == ']'):
                # A computed method on the registry could call the registration API.
                yield dict(component=None, span=asdict(t.span), confidence='candidate')
            continue
        else:
            continue
        opening = end + (2 if text(end + 1) == '?.' else 1)
        arg = token(opening + 1)
        literal = (arg.plain_string if text(opening) == '(' and arg and text(opening + 2) in {',', ')'} else None)
        yield dict(component=literal, span=asdict(t.span), confidence='candidate')