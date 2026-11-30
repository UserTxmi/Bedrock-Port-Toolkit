"""Independent analysis of the bounded Bedrock spawn-event subset."""

from .entity_goals import analyze_goals
from .entity_physics import analyze_physics


_SPAWN = "minecraft:entity_spawned"


def _activate(components, groups, events, blockers):
    blockers.extend(f"unsupported entity event: {name}" for name in sorted(events.keys() - {_SPAWN}))
    if _SPAWN not in events:
        if groups:
            blockers.append(f"component groups require {_SPAWN}")
        return []

    spawn = events[_SPAWN]
    if not isinstance(spawn, dict):
        blockers.append(f"{_SPAWN} must be an object")
        return []
    blockers.extend(f"{_SPAWN}: unsupported spawn action: {name}" for name in sorted(spawn.keys() - {"add"}))
    if "add" not in spawn:
        if not spawn:
            blockers.append(f"{_SPAWN} requires an add action")
        return []
    add = spawn["add"]
    active = add.get("component_groups") if isinstance(add, dict) else None
    if (not isinstance(active, list) or not active or add.keys() != {"component_groups"}
            or not all(isinstance(name, str) and name for name in active)):
        blockers.append(f"{_SPAWN}.add must contain only a nonempty component_groups list of names")
        return []

    seen = set()
    for name in active:
        if name in seen:
            blockers.append(f"duplicate group in spawn activation: {name}")
        elif name not in groups:
            blockers.append(f"unknown component group: {name}")
        seen.add(name)
    blockers.extend(f"component group is not reached at spawn: {name}" for name in sorted(groups.keys() - seen))
    if blockers:
        return []

    owner = dict.fromkeys(components, "components")
    for name in sorted(seen):
        path = f"component_groups.{name}"
        group = groups[name]
        if not isinstance(group, dict) or not group:
            blockers.append(f"{path} must be a nonempty object")
            continue
        for key in sorted(group):
            if key in owner:
                blockers.append(f"duplicate component {key}: {owner[key]} and {path}")
            else:
                owner[key] = path
                components[key] = group[key]
    return sorted(seen)


def _state(components, active_groups):
    physics, goals = analyze_physics(components), analyze_goals(components)
    rejected = physics["rejected"] | goals["rejected"]
    owned = set(physics["accepted"]) | set(goals["accepted"])
    blockers = []
    for key in sorted(components):
        if key in rejected:
            blockers.append(f"{key}: {rejected[key]}")
        elif key not in owned:
            blockers.append(f"unsupported component: {key}")
    for key, missing in goals["values"]["missing_dependencies"].items():
        blockers.append(f"{key}: missing dependencies: {', '.join(missing)}")
    return {"active_groups": active_groups, "physics": physics, "goals": goals}, blockers


def analyze_events(entity: dict) -> dict:
    """Analyze a decoded entity body; a spawn profile is conditional on its entry point.

    For a blocker-free spawn result, one execution of spawn_event is required
    on creation. No accepted component can dispatch a later event and no
    removal is modeled. The caller must separately rule out bypasses and
    repeated invocation from outside this entity, and validate its native
    runtime envelope. A profile with blockers is diagnostic only.
    """
    result = {"spawn_event": None, "initial_state": None, "transitions": [], "blockers": []}
    blockers = result["blockers"]
    sections = [entity.get(name, {}) for name in ("components", "component_groups", "events")]
    for name, value in zip(("components", "component_groups", "events"), sections):
        if not isinstance(value, dict):
            blockers.append(f"{name} must be an object")
    if blockers:
        return result

    base, groups, events = sections
    components = base.copy()
    active = _activate(components, groups, events, blockers)
    if blockers:
        return result
    result["initial_state"], component_blockers = _state(components, active)
    result["spawn_event"] = _SPAWN if active else None
    blockers.extend(component_blockers)
    return result
