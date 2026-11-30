"""Read-only evidence for comparing a normalized inventory with a Fabric host."""
from collections import defaultdict
import re

from .fabric_target import _COMPARISON_PRODUCTION, scan_comparison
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
_MINECRAFT_TYPES = {"Registry": "net.minecraft.core.Registry",
                    "BuiltInRegistries": "net.minecraft.core.registries.BuiltInRegistries",
                    "Identifier": "net.minecraft.resources.Identifier"}
_IMPORT = re.compile(r"(?m)^[ \t]*import\s+(static\s+)?([\w$.]+(?:\.\*)?)\s*;")
_RELEVANT_NAME = re.compile(r"(?<![\w$])(?:Registry|BuiltInRegistries|Identifier|net)(?![\w$])")


def _type_reference(name):
    return rf'(?P<{name}>(?:{re.escape(_MINECRAFT_TYPES[name].rsplit(".", 1)[0])}\.)?{name})'


_REGISTRATION = re.compile(
    rf'(?<![\w$.]){_type_reference("Registry")}\s*\.\s*register\s*\(\s*'
    rf'{_type_reference("BuiltInRegistries")}\s*\.\s*(?P<registry>[A-Z_]+)\s*,\s*(?:'
    rf'"(?P<direct>{_ID})"|{_type_reference("Identifier")}\s*\.\s*(?:parse\s*\(\s*"(?P<parsed>{_ID})"\s*\)'
    r'|fromNamespaceAndPath\s*\(\s*"(?P<namespace>[a-z0-9_.-]+)"\s*,\s*"(?P<name>[a-z0-9_./-]+)"\s*\)))\s*,'
)
_REGISTRY = {"ITEM": "item", "BLOCK": "block", "ENTITY_TYPE": "entity"}
_RESOURCE_PATHS = {
    "item": "assets/{ns}/items/{name}.json",
    "block": "assets/{ns}/blockstates/{name}.json",
    "recipe": "data/{ns}/recipe/{name}.json",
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
        production = path.startswith(tuple(root + "/java/" for root in _COMPARISON_PRODUCTION))
        imports = defaultdict(set)

        def record_import(match):
            type_path = match[2]
            imports[type_path.rsplit(".", 1)[-1]].add((bool(match[1]), type_path))
            return re.sub(r"[^\n]", " ", match[0])

        text = _IMPORT.sub(record_import, text)
        matches = list(_REGISTRATION.finditer(text))
        # Without resolving Java scopes, an occurrence outside the supported type
        # positions could be a declaration, type parameter, or shadowing member.
        type_tokens = set()
        for match in matches:
            for name in _MINECRAFT_TYPES:
                if match[name]:
                    type_tokens.add(match.end(name) - len(name))
                    if match[name] != name:
                        type_tokens.add(match.start(name))
        ambiguous = {token[0] for token in _RELEVANT_NAME.finditer(text) if token.start() not in type_tokens}
        wildcard_static = any(static for static, _ in imports.get("*", ()))

        def resolves(match, name):
            reference = match[name]
            if reference is None:
                return True
            if reference != name:
                return "net" not in ambiguous and not imports.get("net") and not wildcard_static
            return (name not in ambiguous and not wildcard_static
                    and imports[name] == {(False, _MINECRAFT_TYPES[name])})

        # A typed call's ID argument is not a bare lead for another type.
        for match in matches:
            leads.update(literal[1] for literal in _LITERAL.finditer(text, end, match.start())
                         if literal[1] in wanted_ids)
            end = match.end()
            identifier = match["direct"] or match["parsed"] or f"{match['namespace']}:{match['name']}"
            identity = (_REGISTRY.get(match["registry"]), identifier)
            before_call = match.start() - 1
            while before_call >= 0 and text[before_call].isspace():
                before_call -= 1
            standalone = before_call < 0 or text[before_call] != "."
            if production and standalone and all(resolves(match, type_name) for type_name in _MINECRAFT_TYPES):
                if identity in wanted:
                    line += text.count("\n", cursor, match.start())
                    cursor = match.start()
                    calls[identity].append({"kind": "registration_call", "path": path, "line": line})
            elif identifier in wanted_ids:
                leads.add(identifier)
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


def _destinations(row, kind, identifier):
    if "resource_locations" in row:
        locations = row["resource_locations"]
        if not isinstance(locations, (list, tuple)) or any(
            not isinstance(path, str) or not path.startswith(("data/", "assets/")) for path in locations
        ):
            raise InputError("invalid inventory resource_locations")
        return sorted({safe_path(path) for path in locations})
    path = _destination(kind, identifier)
    return [path] if path is not None else []


def _resource_evidence(path, roots, host_paths):
    resources, collisions = set(), set()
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
    lookup (e.g. ``family=worldgen, kind=feature_rule``). A supplied
    ``resource_locations`` sequence overrides ID-based lookup, including when
    empty. Locations are exact paths relative to a Java resource root; all
    must be observed to report presence. Loot has no ID-based fallback.
    Edges are not read.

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
        destinations[key] = _destinations(row, kind, identifier)
        if identifier:
            owners[kind, identifier].append(key)

    for source_owners in owners.values():
        source_owners.sort()

    entries, sources, roots, manifests = scan_comparison(host_path)
    host_paths = defaultdict(list)
    for path, folder in entries.items():
        host_paths[path.casefold()].append((path, folder))
    resource_roots = tuple(root + "/resources" for root in _COMPARISON_PRODUCTION)
    other_roots = sorted({root for root in roots if root.endswith("/resources")} - set(resource_roots))
    typed_ids = {identity for identity in owners if identity[0] in _REGISTRY.values()}
    calls, literals = _java_evidence(sources, typed_ids, {identifier for _, identifier in typed_ids})

    observations, existing, pending, conflicts = [], [], [], []
    summary = dict.fromkeys(_STATUS_CONFIDENCE, 0)
    for key, row in sorted(by_key.items()):
        identifier = row.get("id")
        identity = _kind(row), identifier
        resources, collisions, duplicate_paths, candidates = [], set(), set(), set()
        for destination in destinations[key]:
            found, blocked = _resource_evidence(destination, resource_roots, host_paths)
            resources.extend(found)
            collisions.update(blocked)
            if len(found) > 1:
                duplicate_paths.update(found)
            if not found:
                candidates.update(_resource_evidence(destination, other_roots, host_paths)[0])
        locations_present = bool(resources) and len(resources) == len(destinations[key])
        registrations = calls.get(identity, [])
        source_owners = owners.get(identity, ())
        # One alternate owner is enough to diagnose a conflict. Repeating every
        # owner on every row would make the report quadratic in a duplicate group.
        source_conflicts = []
        if len(source_owners) > 1:
            first, second = source_owners[:2]
            source_conflicts = [{"kind": "duplicate_source_id", "key": second if key == first else first,
                                 "owner_count": len(source_owners)}]
        resource_evidence = [{"kind": "duplicate_host_resource" if path in duplicate_paths else "resource_path",
                              "path": path} for path in sorted(resources)]
        confidence = None
        if source_conflicts or collisions or duplicate_paths or len(registrations) > 1:
            status = "conflict"
            conflicts.append(key)
            evidence = (source_conflicts + [{"kind": "destination_path", "path": path} for path in sorted(collisions)]
                        + resource_evidence + registrations)
        elif registrations:
            status, evidence = "apparent_registration", registrations + resource_evidence
        elif locations_present:
            status, evidence = "present_resource", resource_evidence
        elif resources or candidates:
            status, confidence = "uncertain_candidate", "path_only"
            evidence = resource_evidence + [{"kind": "non_production_resource", "path": path}
                                            for path in sorted(candidates)]
        elif identity in typed_ids and identifier in literals:
            status, evidence = "uncertain_candidate", literals[identifier]
        else:
            status, evidence = "missing_or_unobserved", []
        (existing if status in {"present_resource", "apparent_registration"} else pending).append(key)
        summary[status] += 1
        observations.append({"key": key, "family": row["family"], "id": identifier, "path": row.get("path"),
                             "source_status": row["status"], "status": status,
                             "confidence": confidence or _STATUS_CONFIDENCE[status], "verification": "not_run",
                             "evidence": evidence})

    return {"existing_keys": existing, "pending_keys": pending, "conflict_keys": conflicts,
            "summary": summary, "observations": observations,
            "host": {"manifests": manifests, "source_roots": roots},
            "scan_limits": "Static evidence only: root Fabric metadata, conventional src Java/resources and "
                           "src/generated/main. Test, hidden, private and cache paths are excluded. Positive evidence "
                           "requires src/main, src/client or src/generated/main. Resource paths are not opened or "
                           "validated. Direct literal item/block/entity registration calls require explicit Minecraft "
                           "imports or qualified types and no observed name ambiguity. Other calls and ID strings "
                           "are leads only. Java files "
                           "using Unicode escapes are not analyzed. Scan limits: 16384 entries, 1 MiB per read file, "
                           "32 MiB total read. "
                           "No Gradle, Java or JavaScript is executed; custom roots, resolved source sets, "
                           "runtime registration and fidelity are not checked. Unobserved does not mean absent."}
