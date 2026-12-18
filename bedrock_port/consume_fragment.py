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
    if len(scripts) != 1:
        return plan

    # Keep the dependency on the script analyzer lazy. The standalone generator
    # and this route share *exactly* the same strict food/binding/opcode resolver.
    from . import script_java
    from .script_native import resolve_mechanic
    from .script_report import analyze_script_packs

    report = analyze_script_packs((pack,))
    record, = report["packs"]
    if (record["status"] != "closed" or record["diagnostics"] or record["loading_blocked"]
            or not record["import_closure_complete"] or record["entries"] != scripts
            or record["unreached_scripts"] or len(record["patterns"]) != 1 or len(record["registrations"]) != 1
            or record["module_dependencies"].keys() != {"@minecraft/server"}):
        return plan
    pattern, = record["patterns"]
    if (pattern["path"] != scripts[0] or pattern["status"] != "module-closed"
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
