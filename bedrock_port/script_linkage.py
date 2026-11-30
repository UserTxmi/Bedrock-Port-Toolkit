"""Conservative ES module linkage and potential registration sites, not execution."""
from dataclasses import asdict
import re

from .script_registration import analyze_registrations
from .script_symbols import SymbolLinker


_REGISTRATION = 'registerCustomComponent'
_REGISTRIES = {'itemComponentRegistry', 'blockComponentRegistry'}


def _edge_kinds(script):
    """Classify inventory edges before asking for static binding proof."""
    tokens = script.scan.tokens
    indices = {token.span.start: i for i, token in enumerate(tokens)}
    for edge in script.modules:
        if edge.kind == 'dynamic-import':
            yield 'dynamic'
            continue
        if edge.specifier is None:
            yield 'unsupported-module'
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
            yield 'side-effect' if edge.kind == 'import' and before == 'import' else 'local-symbols'
        else:
            yield 'platform-declaration' if edge.status == 'bedrock' else 'unverified'


class ScriptLinkages:
    """Combine member inventory, exact symbol resolution and evaluation evidence."""

    def __init__(self, scripts):
        self.kinds = {script.path: tuple(_edge_kinds(script)) for script in scripts}
        self.symbols = SymbolLinker(scripts, self.kinds)

    def imports(self, script):
        for i, edge in enumerate(script.modules):
            linkage = self.kinds[script.path][i]
            bindings = self.symbols.bindings.get((script.path, i), [])
            if linkage == 'local-symbols':
                if (script.path, i) not in self.symbols.bindings:
                    linkage = 'unsupported-symbol-linkage'
                elif failed := next((row['status'] for row in bindings if row['status'] != 'resolved'), None):
                    linkage = failed
                elif (not self.symbols.syntax_supported(script.path) or not self.symbols.local_initializers_proven(script.path)
                      or edge.target not in self.symbols.neutral):
                    linkage = 'unproven-symbol-evaluation'
                else:
                    linkage = 'resolved-symbols'
            yield dict(asdict(edge), linkage=linkage, symbol_bindings=bindings)


def registration_evidence(records, packs):
    """Analyze all reached sources once against pack-qualified, verified side-effect edges."""
    sources, locations, imports = {}, {}, {}
    for pack in packs:
        record = records[pack.uuid]
        for script in record['scripts']:
            path = script['path']
            key = f'{pack.uuid}/{path}'
            # A separate closed grammar already proved this module has no
            # local effects. Keep its vertex and account for each dependency
            # independently; only such a module may stand in as inert input.
            sources[key] = b'' if script['status'] == 'no-local-effects' else pack.files[path]
            locations[key] = record, script
            for edge in script['imports']:
                if (edge['linkage'] == 'side-effect' and edge['status'] == 'resolved'
                        and not any(c in edge['target'] for c in '%#')):
                    imports[key, edge['specifier']] = f"{pack.uuid}/{edge['target']}"
    evidence = analyze_registrations(sources, imports)
    coverage = {row['path']: row['coverage'] for row in evidence['modules']}
    diagnostics = {}
    for row in evidence['diagnostics']:
        diagnostics.setdefault(row['path'], []).append(row)

    incomplete = any(record['loading_blocked'] for record in records.values())
    for key, (record, script) in locations.items():
        status = coverage.get(key, 'unknown')
        rows = diagnostics.get(key, [])
        version = record['module_dependencies'].get('@minecraft/server')
        if status == 'accounted' and not (version and re.fullmatch(r'2\.[0-9]+\.[0-9]+', version)):
            status = 'unknown'
            rows = [*rows, dict(code='unverified-registration-api', span=None,
                                message='Registration coverage requires stable @minecraft/server 2.x.')]
        script['registration_coverage'] = status
        incomplete |= status == 'unknown'
        for row in rows:
            yield record, script['path'], row

    # Preserve the analyzer's duplicate/conditional classification; caller
    # loading and platform checks can only take away a positive proof.
    for site in evidence['registrations']:
        record, script = locations[site['path']]
        row = dict(site, path=script['path'])
        if row['status'] == 'resolved' and incomplete:
            row['status'] = 'ambiguous'
        if row['status'] == 'ambiguous' and incomplete:
            row['reason'] = 'incomplete-registration-coverage'
        record['registrations'].append(row)


def registration_attempts(tokens, patterns):
    """Inventory registration access and join direct calls to their proven handlers."""
    handlers = {p['spans']['handler']['start']: p for p in patterns}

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
        handler = token(opening + 4)
        pattern = handlers.get(handler.span.start) if handler else None
        if (pattern and text(i - 1) == '.' and text(opening) == '(' and text(opening + 2) == ','
                and text(opening + 3) == '{' and pattern['spans']['registration']['start'] <= t.span.start):
            yield dict(component=pattern['component_id'], span=asdict(t.span), confidence='proven')
        else:
            yield dict(component=literal, span=asdict(t.span), confidence='candidate')