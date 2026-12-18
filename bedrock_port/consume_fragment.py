"""Compose proven local consumption bindings, not executable Bedrock scripts."""
from dataclasses import dataclass, field, replace

from .planner import Entry, _source
from .reader import InputError


CONSUMPTION_PACKAGE = "bedrockport.generated.consumption"
CONSUMPTION_JAVA = "java/" + CONSUMPTION_PACKAGE.replace(".", "/") + "/MechanicMod.java"
_SCRIPT_ISSUES = {"unsupported manifest module: script", "unsupported module dependency: @minecraft/server"}


@dataclass(frozen=True)
class ConsumptionEntry(Entry):
    opcode: tuple = field(default=(), repr=False)


def _pure_bridge(pack, script):
    """Prove exactly one literal side-effect import; neutral JS is not enough."""
    from .script_tokens import scan_script

    if (script["status"] != "no-local-effects" or script["registration_coverage"] != "non-registering"
            or len(script["imports"]) != 1):
        return None
    edge, = script["imports"]
    if ((edge["kind"], edge["status"], edge["linkage"]) != ("import", "resolved", "side-effect")
            or edge["symbol_bindings"]):
        return None
    try:
        scan = scan_script(pack.files[script["path"]].decode("utf-8"))
    except UnicodeError:
        return None
    if (not scan.complete or len(scan.tokens) != 3
            or scan.tokens[0].text != "import" or scan.tokens[1].plain_string != edge["specifier"]
            or scan.tokens[2].text != ";"):
        return None
    return edge["target"]


def _linked_consumption_leaf(pack, record, script_paths):
    """Follow one or two pure local imports to the sole registration file."""
    scripts = {script["path"]: script for script in record["scripts"]}
    if (scripts.keys() != set(script_paths) or set(record["graph"]["reachable"]) != scripts.keys()
            or any(not script["complete"] for script in scripts.values())):
        return None
    leaf, = record["entries"]
    if leaf not in scripts:
        return None
    visited = {leaf}
    for _ in range(len(scripts) - 1):
        leaf = _pure_bridge(pack, scripts[leaf])
        if leaf not in scripts or leaf in visited:
            return None
        visited.add(leaf)
    script = scripts[leaf]
    if (script["status"] != "recognized" or script["registration_coverage"] != "accounted"
            or len(script["imports"]) != 1):
        return None
    edge, = script["imports"]
    if ((edge["kind"], edge["status"], edge["linkage"], edge["specifier"], edge["target"])
            != ("import", "bedrock", "platform-declaration", "@minecraft/server", None)
            or edge["symbol_bindings"]):
        return None
    return leaf


def _candidate(plan, pack):
    if (pack.kind != "data" or pack.dependencies or set(plan.pack_issues[pack.uuid]) != _SCRIPT_ISSUES
            or any(any(uuid == pack.uuid for uuid, _ in p.dependencies) for p in plan.packs)):
        return None
    scripts = [p for p in pack.files if p.lower().endswith((".js", ".mjs", ".cjs"))]
    # Shortening the pure import chain is supported only in an isolated pack.
    # Do not broaden the existing two-pack composition gate with this profile.
    linked = (len(scripts) == 3 or (len(scripts) == 2 and len(plan.packs) == 1)) and all(
        path.endswith(".js") for path in scripts)
    if len(scripts) != 1 and not linked:
        return None

    # Keep the dependency on the script analyzer lazy. The standalone generator
    # and this route share *exactly* the same strict food/binding/opcode resolver.
    from .script_native import resolve_mechanic
    from .script_report import analyze_script_packs

    report = analyze_script_packs((pack,))
    record, = report["packs"]
    if (record["status"] != "closed" or record["diagnostics"] or record["loading_blocked"]
            or not record["import_closure_complete"] or len(record["entries"]) != 1
            or record["unreached_scripts"] or len(record["patterns"]) != 1 or len(record["registrations"]) != 1
            or record["module_dependencies"].keys() != {"@minecraft/server"}):
        return None
    pattern, = record["patterns"]
    if linked:
        leaf = _linked_consumption_leaf(pack, record, scripts)
        if leaf is None or pattern["action"]["op"] != "source_add_status_effect":
            return None
    else:
        if record["entries"] != scripts:
            return None
        leaf, = scripts
    if (pattern["path"] != leaf or pattern["status"] != "module-closed"
            or len(pattern["selectors"]) != 1):
        return None
    selector, = pattern["selectors"]
    item, component = selector["item"], pattern["component_id"]
    if selector["status"] != "eligible" or selector["pending"]:
        return None
    claimants = [e for e in plan.entries if e.kind in {"block", "item"} and e.id in (None, item)]
    if len(claimants) != 1:
        return None
    old, = claimants
    if (old.id != item or old.kind != "item" or old.pack_uuid != pack.uuid
            or old.source != _source(pack, selector["path"]) or old.reason is None):
        return None
    try:
        # The ordered two-effect opcode is proven only for one direct entry in
        # the entire add-on. Never promote it from an import chain or alongside
        # another pack, even one without a script module.
        result, opcode = resolve_mechanic((pack,), report, item, component,
                                         allow_pair=not linked and len(plan.packs) == 1)
    except InputError:
        return None
    food = result["food"]
    entry = ConsumptionEntry("item", item, old.source, old.pack_uuid,
                             manual=True, limitations=tuple(result["limitations"]),
                             data={"stack_size": food["stack_size"], "conversion": "strict_consumption",
                                   "component": component, "food": food, "action": pattern["action"],
                                   "guards": pattern["guards"], "runtime_validation": "not_run"},
                             opcode=opcode)
    return old, entry, linked, selector


def _closed_pair(plan, candidates):
    # Keep this expansion to one direct entry and one proven import chain.
    # Local closure alone cannot prove competing global identifiers or bindings.
    if {linked for _, _, linked, _ in candidates} != {True, False}:
        return False
    entries = [entry for _, entry, _, _ in candidates]
    items = {entry.id for entry in entries}
    components = {entry.data["component"] for entry in entries}
    packs = {entry.pack_uuid for entry in entries}
    if len(items) != 2 or len(components) != 2 or any(
            entry.data["guards"] != [{"op": "source_valid"}]
            or entry.data["action"]["op"] != "source_add_status_effect" for entry in entries):
        return False
    if any(entry.kind == "entity" and (entry.id is None or entry.id in items) for entry in plan.entries):
        return False
    if any(pack.uuid not in packs and any(path.lower().endswith((".js", ".mjs", ".cjs"))
                                         for path in pack.files) for pack in plan.packs):
        return False

    from .script_report import analyze_script_packs

    report = analyze_script_packs(plan.packs)
    by_uuid = {record["uuid"]: record for record in report["packs"]}
    if any(record["status"] != "no-script-module" or record["loading_blocked"]
           or any(issue["code"] in {"invalid-definition", "invalid-component-binding"}
                  for issue in record["diagnostics"])
           for uuid, record in by_uuid.items() if uuid not in packs):
        return False
    # A component claimed anywhere else may affect content outside the pair.
    uses = [binding["component"] for record in by_uuid.values()
            for asset in record["items"] + record["other_content"]
            for binding in asset["bindings"] if binding["component"] in components]
    if sorted(uses) != sorted(components):
        return False
    # The normal report remains conservative. Discharge only its blanket
    # other-pack reservation, and only after *both* local candidates passed.
    pending = ["other-pack-registered-mechanics"]
    for _, entry, _, selector in candidates:
        record = by_uuid[entry.pack_uuid]
        if (record["status"] != "closed" or record["loading_blocked"] or record["dependencies"]
                or len(record["diagnostics"]) != 1 or len(record["patterns"]) != 1
                or len(record["registrations"]) != 1):
            return False
        issue, = record["diagnostics"]
        pattern, = record["patterns"]
        if (issue["code"] != "partial-item-mechanic" or issue.get("pending") != pending
                or issue.get("item") != entry.id or issue.get("component") != entry.data["component"]
                or pattern["selectors"] != [dict(selector, status="partial", pending=pending)]):
            return False
    return True


def plan_consumption(plan):
    # Keep standalone behavior unchanged. Only the strictly closed pair can
    # opt out of the single script-bearing pack rule.
    packs = [pack for pack in plan.packs if "unsupported manifest module: script" in pack.issues]
    if len(packs) not in {1, 2}:
        return plan
    candidates = [_candidate(plan, pack) for pack in packs]
    if any(candidate is None for candidate in candidates):
        return plan
    if len(candidates) == 2 and not _closed_pair(plan, candidates):
        return plan
    updates = {id(old): entry for old, entry, _, _ in candidates}
    return replace(plan, entries=tuple(updates.get(id(entry), entry) for entry in plan.entries))
