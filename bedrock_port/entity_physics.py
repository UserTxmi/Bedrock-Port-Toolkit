"""Normalize explicitly supported Bedrock physical components in source units."""


def _fields(payload, allowed, required=()):
    if not isinstance(payload, dict):
        raise ValueError("expected an object")
    if payload.keys() - allowed:
        raise ValueError("unsupported fields")
    for field in required:
        if field not in payload:
            raise ValueError(f"missing required field: {field}")


def _number(payload, field, minimum, maximum):
    value = payload[field]
    # Bounded comparisons reject NaN and infinities without converting large ints.
    if type(value) not in (int, float) or not minimum <= value <= maximum:
        raise ValueError(f"{field}: expected a number in [{minimum}, {maximum}]")
    return value


def _bounds(values):
    if "max" in values:
        for field in ("min", "value"):
            if field in values and values[field] > values["max"]:
                raise ValueError(f"{field} must not exceed max")
    if "value" in values and "min" in values and values["value"] < values["min"]:
        raise ValueError("value must not be below min")


def _health(payload):
    limits = {"value": (0, 1024), "min": (0, 1024), "max": (1, 1024)}
    _fields(payload, limits)
    if "value" not in payload and "max" not in payload:
        raise ValueError("expected value or max")
    values = {field: _number(payload, field, *bounds) for field, bounds in limits.items() if field in payload}
    _bounds(values)
    if "value" in values:
        values["current"] = values.pop("value")
    return values


def _attack(payload):
    _fields(payload, ("damage",), ("damage",))
    return _number(payload, "damage", 0, 2048)


def _attribute(payload, upper):
    _fields(payload, ("value", "max"), ("value",))
    values = {field: _number(payload, field, 0, upper) for field in ("value", "max") if field in payload}
    _bounds(values)
    return values


def _collision_box(payload):
    fields = ("width", "height")
    _fields(payload, fields, fields)
    return {field: _number(payload, field, 1 / 1024, 64) for field in fields}


def _flags(payload, fields):
    _fields(payload, fields)
    if not payload:
        raise ValueError("expected at least one explicit field")
    values = {}
    for field in fields:
        if field in payload:
            if type(payload[field]) is not bool:
                raise ValueError(f"{field}: expected a boolean")
            values[field] = payload[field]
    return values


# A fixed order keeps accepted and rejected diagnostics stable regardless of input order.
_COMPONENTS = {
    "minecraft:attack": ("attack_damage", _attack),
    "minecraft:collision_box": ("collision_box", _collision_box),
    "minecraft:health": ("health", _health),
    "minecraft:knockback_resistance": ("knockback_resistance", lambda p: _attribute(p, 1)),
    "minecraft:movement": ("movement_speed", lambda p: _attribute(p, 1024)),
    "minecraft:physics": ("physics", lambda p: _flags(p, ("has_collision", "has_gravity"))),
    "minecraft:pushable": ("pushable", lambda p: _flags(p, ("is_pushable", "is_pushable_by_piston"))),
}


def analyze_physics(components: dict) -> dict:
    """Report normalized values and source keys accepted or rejected, one component at a time.

    Missing fields have no inferred defaults. Unowned keys are not reported.
    Acceptance is shape validation, not a claim of Java runtime equivalence.
    """
    if not isinstance(components, dict):
        raise TypeError("components must be a dict")
    values, accepted, rejected = {}, [], {}
    for key, (name, normalize) in _COMPONENTS.items():
        if key not in components:
            continue
        try:
            values[name] = normalize(components[key])
        except ValueError as exc:
            rejected[key] = str(exc)
        else:
            accepted.append(key)
    return {"values": values, "accepted": accepted, "rejected": rejected}
