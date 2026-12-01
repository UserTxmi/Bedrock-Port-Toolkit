"""Read-only evidence for the bounded straight-stair near-miss in #16."""

from .block_rules import _enabled
from .port_relations import arr, obj


_COLLISION = "minecraft:collision_box"
_SHAPE_OVERRIDES = {_COLLISION, "minecraft:selection_box", "minecraft:geometry", "minecraft:transformation"}
_FULL = (-8, 0, -8, 8, 16, 8)
_BASE = (-8, 0, -8, 8, 8, 8)
_TREADS = {(-8, 8, -8, 0, 16, 8), (0, 8, -8, 8, 16, 8),
           (-8, 8, -8, 8, 16, 0), (-8, 8, 0, 8, 16, 8)}


def straight_stair_tread(model):
    """Find the upper tread of one full lower half plus one upper quarter.

    Use the validated cuboids, not names, textures, or arbitrary mesh bounds.
    Only support one unrotated bone with two unrotated closed cuboids.
    """
    bones = model["bones"]
    if len(bones) != 1:
        return None
    bone, = bones
    if any(bone["rotation"]) or len(bone["cubes"]) != 2:
        return None
    bounds = set()
    for cube in bone["cubes"]:
        if any(cube["rotation"]) or cube["inflate"] or ("faces" in cube and len(cube["faces"]) != 6):
            return None
        x, y, z = (a + b + c for a, b, c in zip(bone["pivot"], cube["pivot"], cube["origin"]))
        dx, dy, dz = cube["size"]
        # Undo the Java basis change to compare with Bedrock block box coordinates.
        bounds.add((-x - dx, -y - dy, z, -x, -y, z + dz))
    if _BASE in bounds and (treads := bounds & _TREADS):
        return treads.pop()
    return None


def stair_geometry(block):
    """Return the authored geometry reference only with the two stair traits."""
    traits = obj(obj(block.get("description")).get("traits"))
    if not (_enabled(traits, "placement_position", "vertical_half")
            and _enabled(traits, "placement_direction", "cardinal_direction")):
        return None
    components = obj(block.get("components"))
    if "minecraft:transformation" in components:
        return None
    geometry = components.get("minecraft:geometry")
    if isinstance(geometry, dict) and geometry.keys() == {"identifier"}:
        geometry = geometry["identifier"]
    return geometry if isinstance(geometry, str) else None


def _box_bounds(value):
    if value is True:
        return _FULL
    if not isinstance(value, dict) or value.keys() != {"origin", "size"}:
        return None
    origin, size = value["origin"], value["size"]
    if (not all(isinstance(vector, list) and len(vector) == 3 for vector in (origin, size))
            or not all(type(n) in (int, float) and abs(n) <= 2**20 for n in origin + size)
            or not all(n > 0 for n in size)):
        return None
    return (*origin, *(a + b for a, b in zip(origin, size)))


def _contains(outer, inner):
    return all(outer[i] <= inner[i] and outer[i + 3] >= inner[i + 3] for i in range(3))


def _collision(components, tread):
    value = components.get(_COLLISION)
    box = _box_bounds(value)
    if value is False or (box is not None and not _contains(box, tread)):
        reason = "Base collision box omits the visible tread"
    elif box is None:
        return dict(status="unverified", field=_COLLISION, reason="No supported explicit base collision box")
    elif not _contains(box, _BASE):
        reason = "Base collision box omits part of the visible lower half"
    else:
        # A single rectangular box enclosing both cuboids necessarily fills the step recess.
        reason = "Base collision box fills space outside the visible step"
    return dict(status="conflict", field=_COLLISION, value=value, reason=reason)


def stair_candidate(node, block, model, tread, script_blockers, bindings):
    components = obj(block.get("components"))
    blockers = ["Waterlogging behavior is unverified"]
    if any(obj(obj(permutation).get("components")).keys() & _SHAPE_OVERRIDES
           for permutation in arr(block.get("permutations"))):
        blockers.append("Geometry and collision overrides in permutations are unverified")
    if script_blockers or bindings:
        blockers.append("Script effects are unverified")
    evidence = {key: model[key] for key in ("id", "source", "entry", "pack_uuid")}
    evidence["basis"] = "two axis-aligned cuboids form a straight stair profile"
    result = dict(id=node["id"], source=node["source"], family="stairs", candidate_class="StairBlock",
                  parity="not_verified", geometry=evidence,
                  traits=["minecraft:cardinal_direction", "minecraft:vertical_half"],
                  collision=_collision(components, tread), blockers=blockers, validation=[
                      "Compare source and Java placement, facing, half and neighbor-driven corners",
                      "Compare occupied collision and selection shapes for resolved states against vanilla stairs",
                      "Test jump-free player traversal up and down against vanilla stairs",
                      "Verify waterlogging and any callback effects before choosing a native implementation",
                  ])
    if bindings:
        result["callback"] = {key: bindings[0][key] for key in ("component", "pointer")} | {"count": len(bindings)}
    return result
