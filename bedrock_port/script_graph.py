"""Report Script API dependence without reading or executing addon code."""
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

from .reader import InputError, safe_path


_DOMAINS = {"players", "entities", "blocks", "items", "world", "geometry_bytes"}


@dataclass(frozen=True)
class EffectScope:
    """Pattern-proven domains, including effects reached indirectly at runtime.

    An empty scope is a positive proof of no effects, not a parsing default.
    """

    reads: tuple[str, ...] = ()
    writes: tuple[str, ...] = ()
    reaches: tuple[str, ...] = ()


@dataclass(frozen=True)
class ScriptModule:
    """One analyzed BP member; preserve duplicates in the module inventory.

    Imports are decoded literal static import/re-export specifiers. Withhold a
    complete scope (None), or include a blocking diagnostic, for any unproven
    behavior, including dynamic imports, handlers and unverified API usage.
    """

    path: str
    imports: tuple[str, ...] = ()
    effects: EffectScope | None = None
    diagnostics: tuple[str, ...] = ()


@dataclass(frozen=True)
class DeclarativeAsset:
    """Caller-validated declarative artifact, not its in-game behavior.

    geometry_bytes means an isolated geometry artifact, not a rendered entity,
    a resource-pack feature, or permission to emit a playable pack.
    """

    path: str
    domain: str


def _canonical(path):
    if not isinstance(path, str) or '%' in path or '#' in path:
        return False
    try:
        safe_path(path)
    except InputError:
        return False
    return True


def _js_path(path):
    return _canonical(path) and path.endswith(".js")


def _relative_target(source, specifier):
    parent = source.split("/")[:-1]
    # Allow leading relative navigation only. Check the suffix before joining
    # so neither empty segments nor path syntax can disappear in normalization.
    specifier = specifier.removeprefix("./")
    while specifier.startswith("../"):
        if not parent:
            return None
        parent.pop()
        specifier = specifier[3:]
    if _js_path(specifier):
        path = "/".join([*parent, specifier])
        if _js_path(path):
            return path
    return None


def _prefixes(path):
    while path:
        yield path
        path = path.rpartition("/")[0]


def _cycles(adjacency):
    """Yield back edges without recursion or treating shared imports as cycles."""
    seen, active = set(), set()
    for path in adjacency:
        if path in seen:
            continue
        seen.add(path)
        active.add(path)
        stack = [(path, iter(adjacency[path]))]
        while stack:
            source, targets = stack[-1]
            target = next(targets, None)
            if target is None:
                active.remove(source)
                stack.pop()
            elif target in active:
                yield source, target
            elif target not in seen:
                seen.add(target)
                active.add(target)
                stack.append((target, iter(adjacency[target])))


def _asset_report(asset, status, effects):
    overlap = [kind for kind, domains in effects.items() if asset.domain in domains]
    if not _canonical(asset.path):
        result, reason, overlap = "unknown", "asset path is not canonical", []
    elif overlap:
        result, reason = "dependent", "declared script effects overlap this domain"
    elif status != "closed":
        result, reason = "unknown", "script graph is not closed or fully recognized"
    elif asset.domain == "geometry_bytes":
        # Recognized gameplay effects may change what is rendered, but they do
        # not change the bytes of an isolated static geometry artifact.
        result, reason = "independent", "declared gameplay effects do not affect standalone geometry bytes"
    else:
        result, reason = "unknown", "no standalone independence proof for this asset domain"
    return {"path": asset.path, "domain": asset.domain, "status": result, "overlap": overlap, "reason": reason}


def analyze_script_graph(pack_uuid: str, entries: Iterable[str | None], modules: Iterable[ScriptModule],
                         assets: Iterable[DeclarativeAsset] = ()) -> dict:
    """Report a single BP's manifest roots and reachable static imports as JSON data.

    Supply every script entry (None for a missing entry) and the BP's complete
    script inventory. No cross-pack lookup, extension guessing, or JS execution.
    Graph status is closed (no blocking diagnostics), partial (some known
    scope but blocking diagnostics), or unknown (no usable scope). Asset
    status is dependent (known overlap), independent (closed and an isolated
    geometry artifact), or unknown (no proof). Dependence is not a statement
    about native translation or runtime parity. Check every affecting pack
    before using the result; never use it to authorize whole-pack conversion.
    """
    entries = list(entries)
    diagnostics, edges = [], []
    effects = {"reads": set(), "writes": set(), "reaches": set()}

    def diagnostic(code, source=None, detail=None):
        diagnostics.append({"code": code, "source": source, "detail": detail})

    index = defaultdict(list)
    shapes = defaultdict(set)
    for module in modules:
        if not _js_path(module.path):
            diagnostic("invalid_module_path", module.path)
            continue
        index[module.path.casefold()].append(module)
        for prefix in _prefixes(module.path):
            shapes[prefix.casefold()].add((prefix, prefix == module.path))

    pending = []

    def resolve(path):
        candidates = index.get(path.casefold(), ())
        if len(candidates) > 1 or any(len(shapes.get(prefix.casefold(), ())) > 1 for prefix in _prefixes(path)):
            return "ambiguous_module"
        if not candidates:
            return "missing_module"
        if candidates[0].path != path:
            return "module_case_mismatch"
        pending.append(candidates[0])
        return "resolved"

    if not entries:
        diagnostic("missing_entry")
    for entry in entries:
        status = resolve(entry) if _js_path(entry) else "invalid_entry"
        if status != "resolved":
            diagnostic(status, detail=entry)

    adjacency = {}
    has_known_scope = False
    while pending:
        module = pending.pop()
        if module.path in adjacency:
            continue
        targets = adjacency[module.path] = []
        complete_scope = module.effects is not None
        if module.effects is None:
            diagnostic("missing_effect_scope", module.path)
        else:
            for kind, domains in effects.items():
                for domain in getattr(module.effects, kind):
                    if domain in _DOMAINS:
                        domains.add(domain)
                    else:
                        diagnostic("unknown_effect_domain", module.path, domain)
                        complete_scope = False
            has_known_scope |= complete_scope
        for detail in module.diagnostics:
            diagnostic("module_diagnostic", module.path, detail)

        for specifier in module.imports:
            target = None
            if specifier.startswith(("./", "../")):
                target = _relative_target(module.path, specifier)
                status = resolve(target) if target is not None else "invalid_import"
            elif not _canonical(specifier):
                status = "invalid_import"
            elif specifier == "@minecraft/server" and complete_scope and not module.diagnostics:
                # The module's supplied effect proof covers its use of this API.
                status = "recognized_api"
            else:
                status = "unknown_import"

            if status == "resolved":
                targets.append(target)
            elif status != "recognized_api":
                diagnostic(status, module.path, specifier)
                target = None
            edges.append({"source": module.path, "specifier": specifier, "target": target, "status": status})

    for source, target in _cycles(adjacency):
        diagnostic("import_cycle", source, target)

    status = "closed" if not diagnostics else "partial" if has_known_scope or any(effects.values()) else "unknown"
    return {"pack_uuid": pack_uuid, "basis": "standalone_artifact_only", "status": status, "entries": entries,
            "reachable": sorted(adjacency), "edges": sorted(edges, key=lambda edge: edge["source"]),
            "effects": {kind: sorted(domains) for kind, domains in effects.items()},
            "diagnostics": sorted(diagnostics, key=lambda row: row["source"] or ""),
            "assets": [_asset_report(asset, status, effects) for asset in assets]}
