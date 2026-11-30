"""Read-only evidence for comparing a normalized inventory with a Fabric host."""
from collections import defaultdict
import re

from .fabric_target import scan_comparison
from .reader import InputError, safe_path


_ID = r"[a-z0-9_.-]+:[a-z0-9_./-]+"
_IDENTIFIER = re.compile(_ID)
# Keep only plain identifier-shaped strings; mask comments, other strings, and
# characters without changing offsets or line breaks. No Java source is executed.
_JAVA_TOKEN = re.compile(
    r'//[^\r\n]*|/\*[\s\S]*?(?:\*/|\Z)|"""(?:\\[\s\S]|(?!""")[^\\])*+(?:"""|\Z)'
    r'|"(?:\\[^\r\n]|[^"\\\r\n])*+"?|\'(?:\\[^\r\n]|[^\'\\\r\n])*+\'?'
)
_PLAIN_STRING = re.compile(r'"[a-z0-9_.:/-]+"')
_LITERAL = re.compile(rf'"({_ID})"')
_REGISTRATION = re.compile(
    r'\bRegistry\s*\.\s*register\s*\(\s*BuiltInRegistries\s*\.\s*([A-Z_]+)\s*,\s*(?:'
    rf'"({_ID})"|Identifier\s*\.\s*(?:parse\s*\(\s*"({_ID})"\s*\)'
    r'|fromNamespaceAndPath\s*\(\s*"([a-z0-9_.-]+)"\s*,\s*"([a-z0-9_./-]+)"\s*\)))\s*,'
)
_REGISTRY = {"ITEM": "item", "BLOCK": "block", "ENTITY_TYPE": "entity"}
_RESOURCE_PATHS = {
    "item": "assets/{ns}/items/{name}.json",
    "block": "assets/{ns}/blockstates/{name}.json",
    "recipe": "data/{ns}/recipe/{name}.json",
    "loot": "data/{ns}/loot_table/{name}.json",
    "structure": "data/{ns}/structure/{name}.nbt",
    "biome": "data/{ns}/worldgen/biome/{name}.json",
    "world_feature": "data/{ns}/worldgen/feature/{name}.json",
    "feature_rule": "data/{ns}/worldgen/placed_feature/{name}.json",
    "texture": "assets/{ns}/textures/{name}.png",
    "model": "assets/{ns}/models/{name}.json",
}
_STATUS_CONFIDENCE = {
    "present_resource": "path_only", "apparent_registration": "static_call",
    "uncertain_candidate": "textual_only", "missing_or_unobserved": "none", "conflict": "ambiguous",
}


def _kind(row):
    kind = row.get("kind") or row["family"]
    if kind.startswith("recipe_"):
        return "recipe"
    return {"loot_table": "loot", "configured_feature": "world_feature",
            "placed_feature": "feature_rule"}.get(kind, kind)


def _java_evidence(sources, wanted, wanted_ids):
    calls, literals = defaultdict(list), defaultdict(list)

    def mask(match):
        token = match[0]
        return token if _PLAIN_STRING.fullmatch(token) else re.sub(r"[^\n]", " ", token)

    for path, raw in sorted(sources.items()):
        # Java translates Unicode escapes before tokenization (even in comments).
        # Do not guess what code or text a source file using them contains.
        if b"\\u" in raw:
            continue
        text = raw.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
        text = _JAVA_TOKEN.sub(mask, text)
        line, cursor, end = 1, 0, 0
        leads = set()
        # A recognized call's ID argument is not a bare lead for another type.
        for match in _REGISTRATION.finditer(text):
            leads.update(literal[1] for literal in _LITERAL.finditer(text, end, match.start())
                         if literal[1] in wanted_ids)
            end = match.end()
            registry, direct, parsed, namespace, name = match.groups()
            identifier = direct or parsed or f"{namespace}:{name}"
            identity = (_REGISTRY.get(registry), identifier)
            if identity in wanted:
                line += text.count("\n", cursor, match.start())
                cursor = match.start()
                calls[identity].append({"kind": "registration_call", "path": path, "line": line})
        leads.update(literal[1] for literal in _LITERAL.finditer(text, end) if literal[1] in wanted_ids)
        for identifier in leads:
            literals[identifier].append({"kind": "java_literal", "path": path})
    return calls, literals


def _destination(kind, identifier):
    if kind not in _RESOURCE_PATHS or not identifier or not _IDENTIFIER.fullmatch(identifier):
        return None
    namespace, name = identifier.split(":")
    try:
        safe_path(f"{namespace}/{name}")
        return safe_path(_RESOURCE_PATHS[kind].format(ns=namespace, name=name))
    except InputError:
        # An unrepresentable source ID cannot become a host path.
        return None


def _resource_evidence(path, roots, host_paths):
    resources, collisions = set(), set()
    if path is not None:
        for root in roots:
            parts = f"{root}/{path}".split("/")
            for length in range(1, len(parts) + 1):
                expected = "/".join(parts[:length])
                leaf = length == len(parts)
                for observed, folder in host_paths.get(expected.casefold(), ()):
                    if observed != expected or folder == leaf:
                        collisions.add(observed)
                    elif leaf:
                        resources.add(observed)
    return sorted(resources), sorted(collisions)


def compare_inventory(inventory, host_path):
    """Compare ``inventory['nodes']`` (key/family/id/path/status, optional kind).

    ``id`` and ``path`` may be null. ``kind`` overrides the family for typed
    lookup (e.g. ``family=worldgen, kind=feature_rule``). Edges are not read.

    Results are JSON-compatible. Key lists and observations are sorted by source
    key; ``summary`` counts observation statuses, including zeros. Observations
    retain source metadata and add ``status``, ``confidence``, ``verification``
    and ``evidence``. Evidence identifies a host-relative path (and line for calls)
    or another source key for duplicate IDs. ``conflict_keys`` is a subset of
    ``pending_keys``. ``existing_keys`` is a deduplication hint, never verified
    fidelity or proof that prerequisite work is complete.
    """
    nodes = inventory.get("nodes") if isinstance(inventory, dict) else None
    if not isinstance(nodes, (list, tuple)):
        raise InputError("expected normalized inventory nodes")
    by_key, owners, destinations = {}, defaultdict(list), {}
    for row in nodes:
        if (not isinstance(row, dict) or not all(isinstance(row.get(field), str) and row[field]
                                                for field in ("key", "family", "status"))
                or any(row.get(field) is not None and not isinstance(row[field], str)
                       for field in ("id", "path", "kind"))):
            raise InputError("invalid normalized inventory node")
        key, identifier = row["key"], row.get("id")
        if key in by_key:
            raise InputError(f"duplicate inventory key: {key!r}")
        by_key[key] = row
        kind = _kind(row)
        destinations[key] = _destination(kind, identifier)
        if identifier:
            owners[kind, identifier].append(key)

    for source_owners in owners.values():
        source_owners.sort()

    entries, sources, roots, manifests = scan_comparison(host_path)
    host_paths = defaultdict(list)
    for path, folder in entries.items():
        host_paths[path.casefold()].append((path, folder))
    resource_roots = {root.casefold() for root in roots if root.casefold().endswith("/resources")}
    resource_roots.update(("src/main/resources", "src/generated/main/resources"))
    typed_ids = {identity for identity in owners if identity[0] in _REGISTRY.values()}
    calls, literals = _java_evidence(sources, typed_ids, {identifier for _, identifier in typed_ids})

    observations, existing, pending, conflicts = [], [], [], []
    summary = dict.fromkeys(_STATUS_CONFIDENCE, 0)
    for key, row in sorted(by_key.items()):
        identifier = row.get("id")
        identity = _kind(row), identifier
        resources, collisions = _resource_evidence(destinations[key], resource_roots, host_paths)
        registrations = calls.get(identity, [])
        source_owners = owners.get(identity, ())
        # One alternate owner is enough to diagnose a conflict. Repeating every
        # owner on every row would make the report quadratic in a duplicate group.
        source_conflicts = []
        if len(source_owners) > 1:
            first, second = source_owners[:2]
            source_conflicts = [{"kind": "duplicate_source_id", "key": second if key == first else first,
                                 "owner_count": len(source_owners)}]
        resource_kind = "duplicate_host_resource" if len(resources) > 1 else "resource_path"
        resource_evidence = [{"kind": resource_kind, "path": path} for path in resources]
        if source_conflicts or collisions or len(resources) > 1 or len(registrations) > 1:
            status = "conflict"
            conflicts.append(key)
            evidence = (source_conflicts + [{"kind": "destination_path", "path": path} for path in collisions]
                        + resource_evidence + registrations)
        elif registrations:
            status, evidence = "apparent_registration", registrations + resource_evidence
        elif resources:
            status, evidence = "present_resource", resource_evidence
        elif identity in typed_ids and identifier in literals:
            status, evidence = "uncertain_candidate", literals[identifier]
        else:
            status, evidence = "missing_or_unobserved", []
        (existing if status in {"present_resource", "apparent_registration"} else pending).append(key)
        summary[status] += 1
        observations.append({"key": key, "family": row["family"], "id": identifier, "path": row.get("path"),
                             "source_status": row["status"], "status": status,
                             "confidence": _STATUS_CONFIDENCE[status], "verification": "not_run",
                             "evidence": evidence})

    return {"existing_keys": existing, "pending_keys": pending, "conflict_keys": conflicts,
            "summary": summary, "observations": observations,
            "host": {"manifests": manifests, "source_roots": roots},
            "scan_limits": "Static evidence only: root Fabric metadata, conventional src Java/resources and "
                           "src/generated/main. Test, hidden, private and cache paths are excluded. Resource paths "
                           "are not opened or validated. Only direct literal Registry.register calls in "
                           "item/block/entity registries are recognized; bare ID strings are leads only. Java files "
                           "using Unicode escapes are not analyzed. Scan limits: 16384 entries, 1 MiB per read file, "
                           "32 MiB total read. "
                           "No Gradle, Java or JavaScript is executed; custom roots, resolved source sets, "
                           "runtime registration and fidelity are not checked. Unobserved does not mean absent."}
