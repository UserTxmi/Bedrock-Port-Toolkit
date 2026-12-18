"""Opt a single closed consumption binding into the ordinary project, not its script pack."""
from dataclasses import dataclass, field, replace

from .planner import Entry, _source
from .reader import InputError


_PACKAGE = "bedrockport.generated.consumption"
CONSUMPTION_JAVA = "java/" + _PACKAGE.replace(".", "/") + "/MechanicMod.java"
_SCRIPT_ISSUES = {"unsupported manifest module: script", "unsupported module dependency: @minecraft/server"}


@dataclass(frozen=True)
class ConsumptionEntry(Entry):
    java: bytes = field(default=b"", repr=False)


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
    """Only the three-member Moon shape: entry → pure bridge → proven leaf."""
    scripts = {script["path"]: script for script in record["scripts"]}
    if (scripts.keys() != set(script_paths) or set(record["graph"]["reachable"]) != scripts.keys()
            or any(not script["complete"] for script in scripts.values())):
        return None
    entry, = record["entries"]
    if entry not in scripts:
        return None
    bridge = _pure_bridge(pack, scripts[entry])
    if bridge not in scripts or bridge == entry:
        return None
    leaf = _pure_bridge(pack, scripts[bridge])
    if leaf not in scripts or leaf in {entry, bridge}:
        return None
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


def plan_consumption(plan):
    # Do not scan script-free packs or speculatively follow a cross-pack binding.
    script_packs = [p for p in plan.packs if "unsupported manifest module: script" in p.issues]
    if len(script_packs) != 1:
        return plan
    pack, = script_packs
    if (pack.kind != "data" or pack.dependencies or set(plan.pack_issues[pack.uuid]) != _SCRIPT_ISSUES
            or any(any(uuid == pack.uuid for uuid, _ in p.dependencies) for p in plan.packs)):
        return plan
    scripts = [p for p in pack.files if p.lower().endswith((".js", ".mjs", ".cjs"))]
    linked = len(scripts) == 3 and all(path.endswith(".js") for path in scripts)
    if len(scripts) != 1 and not linked:
        return plan

    # Keep the dependency on the script analyzer lazy. The standalone generator
    # and this route share *exactly* the same strict food/binding/opcode resolver.
    from . import script_java
    from .script_native import resolve_mechanic
    from .script_report import analyze_script_packs

    report = analyze_script_packs((pack,))
    record, = report["packs"]
    if (record["status"] != "closed" or record["diagnostics"] or record["loading_blocked"]
            or not record["import_closure_complete"] or len(record["entries"]) != 1
            or record["unreached_scripts"] or len(record["patterns"]) != 1 or len(record["registrations"]) != 1
            or record["module_dependencies"].keys() != {"@minecraft/server"}):
        return plan
    pattern, = record["patterns"]
    if linked:
        leaf = _linked_consumption_leaf(pack, record, scripts)
        if leaf is None or pattern["action"]["op"] != "source_add_status_effect":
            return plan
    else:
        if record["entries"] != scripts:
            return plan
        leaf, = scripts
    if (pattern["path"] != leaf or pattern["status"] != "module-closed"
            or len(pattern["selectors"]) != 1):
        return plan
    selector, = pattern["selectors"]
    item, component = selector["item"], pattern["component_id"]
    if selector["status"] != "eligible" or selector["pending"]:
        return plan
    claimants = [e for e in plan.entries if e.kind in {"block", "item"} and e.id in (None, item)]
    if len(claimants) != 1:
        return plan
    old, = claimants
    if (old.id != item or old.kind != "item" or old.pack_uuid != pack.uuid
            or old.source != _source(pack, selector["path"]) or old.reason is None):
        return plan
    try:
        result, opcode = resolve_mechanic((pack,), report, item, component)
    except InputError:
        return plan
    food = result["food"]
    source = script_java.source(_PACKAGE, *item.split(":"), food, *opcode)
    entry = ConsumptionEntry("item", item, old.source, old.pack_uuid,
                             manual=True, limitations=tuple(result["limitations"]),
                             data={"stack_size": food["stack_size"], "conversion": "strict_consumption",
                                   "component": component, "food": food, "action": pattern["action"],
                                   "guards": pattern["guards"], "runtime_validation": "not_run"},
                             java=source.encode())
    return replace(plan, entries=tuple(entry if e is old else e for e in plan.entries))
