"""Independent normalization for bounded, event-free Bedrock entity goals."""

import re
import struct
import sys

_PREFIX = "minecraft:"
_WALK = _PREFIX + "navigation.walk"
_TARGET = _PREFIX + "behavior.nearest_attackable_target"
_MODES = {"navigation.walk": ("navigation", "walk"),
          "movement.basic": ("movement", "basic"), "jump.static": ("jump", "static")}
_MODE_PREFIXES = ("navigation.", "movement.", "jump.")
_OTHER_LOCOMOTION = {"can_climb", "can_fly", "can_power_jump", "flying_speed", "underwater_movement",
                     "lava_movement", "buoyant", "input_ground_controlled", "variable_max_auto_step"}
_INTERACTIONS = {"interact", "healable", "rideable", "tameable", "breedable", "ageable", "equippable",
                 "leashable", "balloonable", "spawn_egg_interaction", "trade_resupply", "economy_trade_table"}
_INLINE_EVENTS = {"on_target_acquired", "on_target_escape", "on_hurt", "on_hurt_by_player", "on_death",
                  "on_friendly_anger", "on_ignite", "entity_sensor", "environment_sensor", "damage_sensor", "timer"}
_NONSTATIC = {"component_groups", "events", "spawn_rules", "spawn_rule"}
# Resource conflicts match the generated Java goal flags. Keep target and action priorities separate.
_GOAL_FLAGS = {"nearest_attackable_target": {"target"}, "hurt_by_target": {"target"},
               "melee_attack": {"move", "look"}, "random_stroll": {"move"}, "tempt": {"move", "look"},
               "look_at_player": {"look"}, "random_look_around": {"look"}}
# These families have a bounded vanilla counterpart. This is not a general is_family translator.
_TEMPT_ITEMS = frozenset(("wheat", "wheat_seeds", "beetroot_seeds", "melon_seeds",
                          "pumpkin_seeds", "pitcher_pod", "torchflower_seeds"))
_TARGET_TYPES = {"player": "minecraft:player", "cow": "minecraft:cow"}


def _object(value, allowed, field="component"):
    if not isinstance(value, dict):
        raise ValueError(f"{field} must be an object")
    unknown = sorted(value.keys() - allowed)
    if unknown:
        raise ValueError(f"unsupported {field} fields: {', '.join(unknown)}")
    return value


def _number(value, field):
    # Compare before converting, so oversized JSON integers cannot overflow float().
    if type(value) not in (int, float) or not 0 < value <= sys.float_info.max:
        raise ValueError(f"{field} must be a positive finite number")
    return float(value)


def _fields_equal(value, allowed, field="component"):
    _object(value, allowed.keys(), field)
    for key, supplied in value.items():
        if supplied is not allowed[key]:  # bool only, not JSON numbers 0/1
            raise ValueError(f"unsupported {key}: expected {str(allowed[key]).lower()}")


def _target(value):
    if value.get("must_see") is not True:
        raise ValueError("must_see must be true for supported target acquisition and retention")
    must_reach = value.get("must_reach", False)
    if type(must_reach) is not bool:
        raise ValueError("must_reach must be a boolean")
    if value.get("reselect_targets", False) is not False:
        raise ValueError("reselect_targets must be false")
    rules = value.get("entity_types")
    if not isinstance(rules, list) or len(rules) != 1:
        raise ValueError("entity_types must contain one target rule")
    rule = _object(rules[0], {"filters", "max_dist"}, "target rule")
    predicate = _object(rule.get("filters"), {"test", "subject", "operator", "value"}, "target filter")
    family = predicate.get("value")
    if (predicate.get("test") != "is_family" or predicate.get("subject") != "other"
            or predicate.get("operator", "equals") not in ("equals", "==")
            or not isinstance(family, str) or family not in _TARGET_TYPES):
        raise ValueError("target filter must be positive is_family on other for player or vanilla cow")
    return {"family": family, "entity_type": _TARGET_TYPES[family], "must_see": True,
            "must_reach": must_reach, "max_dist": _number(rule.get("max_dist"), "max_dist"),
            "within_radius": _number(value.get("within_radius"), "within_radius")}


def _look_number(value, field, *, probability=False):
    if probability:
        if (type(value) not in (int, float) or not 0 <= value <= 1
                or (value and not struct.unpack(">f", struct.pack(">f", value))[0])):
            raise ValueError(f"{field} must be a Java float in [0, 1]")
    elif type(value) not in (int, float) or not 0 < value <= 16 or value * value == 0:
        raise ValueError(f"{field} must be a positive number no greater than 16 Java blocks")
    return float(value) if value else 0.0


def _goal(kind, value):
    extra = {"nearest_attackable_target": {"entity_types", "must_see", "must_reach", "within_radius", "reselect_targets"},
             "melee_attack": {"track_target"}, "tempt": {"items", "can_get_scared"}, "random_stroll": set(),
             "hurt_by_target": {"alert_same_type", "hurt_owner"}, "look_at_player": {"look_distance", "probability"},
             "random_look_around": set()}
    flags = _GOAL_FLAGS[kind]
    is_target = "target" in flags
    _object(value, extra[kind] | {"priority"} | ({"speed_multiplier"} if "move" in flags else set()))
    priority = value.get("priority")
    # Integer.MAX_VALUE is the Java selector's empty-goal sentinel priority.
    if type(priority) is not int or not 0 <= priority < 2**31 - 1:
        raise ValueError("priority must be an integer from 0 to 2147483646")
    result = {"kind": kind, "selector": "target" if is_target else "goal", "priority": priority}
    if kind == "nearest_attackable_target":
        return result | _target(value)
    if kind == "hurt_by_target":
        for key in ("alert_same_type", "hurt_owner"):
            if value.get(key, False) is not False:
                raise ValueError(f"unsupported {key}: expected false")
    elif kind == "look_at_player":
        result["look_distance"] = _look_number(value.get("look_distance", 8), "look_distance")
        result["probability"] = _look_number(value.get("probability", 0.02), "probability", probability=True)
    if "move" in flags:
        result["speed_multiplier"] = _number(value.get("speed_multiplier", 1), "speed_multiplier")
    if kind == "melee_attack":
        track = value.get("track_target", False)
        if type(track) is not bool:
            raise ValueError("track_target must be a boolean")
        result["track_target"] = track
    elif kind == "tempt":
        if value.get("can_get_scared", False) is not False:
            raise ValueError("can_get_scared must be false")
        items = value.get("items")
        if not isinstance(items, list) or not 1 <= len(items) <= len(_TEMPT_ITEMS):
            raise ValueError("tempt requires a nonempty bounded vanilla item list")
        canonical = set()
        for item in items:
            key = item.removeprefix(_PREFIX) if isinstance(item, str) else None
            if key not in _TEMPT_ITEMS or key in canonical:
                raise ValueError("tempt requires distinct supported vanilla item identifiers")
            canonical.add(key)
        ids = sorted(_PREFIX + key for key in canonical)
        if len(ids) == 1:  # Preserve the original singleton report contract.
            result["item"] = ids[0]
        else:
            result["items"] = ids
    return result


def _dependencies(components, accepted, goals):
    required_ground = {_WALK, _PREFIX + "movement.basic", _PREFIX + "jump.static", _PREFIX + "movement"}
    # Validation of movement speed and attack damage belongs to the physical profile.
    present = accepted | (components.keys() & {_PREFIX + "movement", _PREFIX + "attack"})
    checks = {key: required_ground - {key} for key in accepted if key == _WALK}
    for key, goal in goals.items():
        required = required_ground.copy()
        if goal["kind"] == "melee_attack":
            required.update({_TARGET, _PREFIX + "attack"})
        checks[key] = required
    return {key: sorted(required - present) for key, required in sorted(checks.items()) if required - present}


def analyze_goals(components: dict) -> dict:
    """Report independently recognized pieces; do not decide whole-entity eligibility.

    Pass the base components without expanding groups or applying events. A
    whole-entity caller must also reject nonconverted root sections, unowned
    components, and missing/invalid physical-profile attributes. Accepted goal
    records can still have unmet prerequisites in values.missing_dependencies.
    """
    values, accepted, rejected, goals = {}, set(), {}, {}
    incompatible = []
    for key, value in sorted(components.items()):
        if key.removeprefix(_PREFIX) in _NONSTATIC:
            rejected[key] = "not convertible as a static component"
        if not key.startswith(_PREFIX):
            continue
        name = key[len(_PREFIX):]
        try:
            if name in _MODES:
                options = {"can_walk": True, "is_amphibious": False} if name == "navigation.walk" else {}
                _fields_equal(value, options)
                field, mode = _MODES[name]
                values[field] = mode
            elif name.startswith(_MODE_PREFIXES) or name in _OTHER_LOCOMOTION:
                incompatible.append(key)
                raise ValueError("outside the terrestrial movement subset")
            elif name == "type_family":
                families = _object(value, {"family"}).get("family")
                if (not isinstance(families, list) or not families
                        or not all(isinstance(family, str) and re.fullmatch(r"[a-z0-9_:-]+", family) for family in families)
                        or len(set(families)) != len(families)):
                    raise ValueError("family must be a nonempty list of distinct family identifiers")
                values["families"] = list(families)
            elif name.startswith("behavior."):
                kind = name.removeprefix("behavior.")
                if kind not in _GOAL_FLAGS:
                    raise ValueError("outside the supported goal subset")
                goals[key] = _goal(kind, value)
            elif name in _INTERACTIONS:
                raise ValueError("direct player interaction has no supported conversion")
            elif name in _INLINE_EVENTS:
                raise ValueError("entity events and triggers are not converted")
            else:
                continue
        except ValueError as exc:
            rejected[key] = str(exc)
        else:
            accepted.add(key)

    if incompatible and _WALK in accepted:
        accepted.remove(_WALK)
        values.pop("navigation")
        rejected[_WALK] = "conflicts with unsupported locomotion: " + ", ".join(incompatible)

    # Do not let Java insertion order break ties between goals competing for a flag.
    by_priority = {}
    for key, goal in goals.items():
        by_priority.setdefault((goal["selector"], goal["priority"]), []).append(key)
    for (selector, priority), keys in by_priority.items():
        flags = {key: _GOAL_FLAGS[goals[key]["kind"]] for key in keys}
        for key in keys:
            conflicts = [other for other in keys if key != other and flags[key] & flags[other]]
            if not conflicts:
                continue
            if selector == "target":
                label = "target goals"
            elif "move" in flags[key] and all("move" in flags[other] for other in conflicts):
                label = "movement goals"
            else:
                label = "conflicting action goals"
            accepted.remove(key)
            del goals[key]
            rejected[key] = f"goal priority {priority} is shared by {label}"

    values["goals"] = sorted(goals.values(), key=lambda goal: (goal["selector"] != "target", goal["priority"]))
    values["missing_dependencies"] = _dependencies(components, accepted, goals)
    return {"values": values, "accepted": sorted(accepted), "rejected": dict(sorted(rejected.items()))}
