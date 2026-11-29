"""Normalize the Bedrock cuboid subset into native Java entity model data.

Accepts 1.12.0 and 1.16.0 documents with positive integral cube sizes and
nonnegative integral box UVs. Per-face UVs, planes, meshes, scale, and unknown
fields are unsupported. Mirror is inherited from the bone unless overridden by
the cube; it is a box-UV flag, not a transform on the bone or its children.

All pivots/origins/sizes are in model pixels (16 per block), with no entity
root/ground offset baked in. The basis changes from Bedrock to Java by
(x, y, z) -> (-x, -y, z). Euler triples are degrees, applied X then Y then Z
(Rz Ry Rx for column vectors); this basis negates X and Y angles. Java
ModelPart's rotation arguments are the resulting angles in radians.

The returned object maps source geometry identifiers to models. Each model has
integer texture_width/texture_height and a parent-first list of bones. Each
bone has name, parent (null for roots), parent-local pivot, rotation, and cubes.
A cube acts as a child part: its pivot is bone-local and its origin is the
unrotated minimum corner relative to that pivot. It includes size, rotation,
scalar inflate, and Java box-atlas arguments uv=[u, v] and mirror. Inflation
changes vertices, not the atlas layout. A rotated cube must be posed separately
from its bone, e.g. as a child part. Optional visible_bounds_width/height and
visible_bounds_offset are culling metadata in blocks, not pose data. Texture
resource paths belong to the client entity, not the geometry document.
"""

# Keep source numerics bounded before composing local coordinates for Java floats.
_MAX_MAGNITUDE = 2**20
_SUPPORTED_VERSIONS = ("1.12.0", "1.16.0")
_ZERO = [0, 0, 0]


def _object(value, fields, path):
    if not isinstance(value, dict):
        raise ValueError(f"{path}: expected an object")
    for field in value:
        if field not in fields:
            raise ValueError(f"{path}: unsupported field {field!r}")
    return value


def _array(value, path, length=None):
    if not isinstance(value, list) or (length is not None and len(value) != length):
        raise ValueError(f"{path}: expected an array" + (f" of length {length}" if length else ""))
    return value


def _name(value, path):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{path}: expected a nonempty string")
    return value


def _number(value, path, *, integer=False, minimum=-_MAX_MAGNITUDE):
    types = (int,) if integer else (int, float)
    if type(value) not in types or not minimum <= value <= _MAX_MAGNITUDE:
        kind = "integer" if integer else "number"
        raise ValueError(f"{path}: expected a finite {kind} in [{minimum}, {_MAX_MAGNITUDE}]")
    return value


def _vector(value, path, length=3, **limits):
    return [_number(v, f"{path}[{i}]", **limits) for i, v in enumerate(_array(value, path, length))]


def _mirror(value, path):
    if type(value) is not bool:
        raise ValueError(f"{path}: expected a boolean")
    return value


def _java_axes(vector):
    x, y, z = vector
    return [-x, -y, z]


def _difference(point, pivot):
    return [a - b for a, b in zip(point, pivot)]


def _cube(value, bone_pivot, bone_mirror, atlas, path):
    fields = {"origin", "size", "uv", "pivot", "rotation", "inflate", "mirror"}
    cube = _object(value, fields, path)
    x, y, z = _vector(cube.get("origin"), f"{path}.origin")
    # Integral sizes keep the box-UV net on pixel boundaries.
    dx, dy, dz = size = _vector(cube.get("size"), f"{path}.size", integer=True, minimum=1)
    u, v = uv = _vector(cube.get("uv"), f"{path}.uv", 2, integer=True, minimum=0)
    width, height = atlas
    if u + 2 * (dx + dz) > width or v + dz + dy > height:
        raise ValueError(f"{path}.uv: box UV extends outside the {width}x{height} texture atlas")

    rotation = _java_axes(_vector(cube.get("rotation", _ZERO), f"{path}.rotation"))
    if any(rotation) and "pivot" not in cube:
        raise ValueError(f"{path}.pivot: rotated cube requires an explicit pivot")
    pivot = (_java_axes(_vector(cube["pivot"], f"{path}.pivot"))
             if "pivot" in cube else bone_pivot)
    inflate = _number(cube.get("inflate", 0), f"{path}.inflate")
    if min(size) + 2 * inflate <= 0:
        raise ValueError(f"{path}.inflate: inflation collapses or inverts the cuboid")
    return {
        "origin": _difference([-x - dx, -y - dy, z], pivot), "size": size, "uv": uv,
        "pivot": _difference(pivot, bone_pivot), "rotation": rotation, "inflate": inflate,
        "mirror": _mirror(cube.get("mirror", bone_mirror), f"{path}.mirror"),
    }


def _parent_first(bones, path):
    """Resolve each ancestor once, without recursion on input depth."""
    ordered = {}
    for name in bones:
        pending = {}
        while name is not None and name not in ordered:
            if name in pending:
                raise ValueError(f"{path}.bones: parent cycle at bone {name!r}")
            bone = bones[name]
            pending[name] = bone
            parent = bone["parent"]
            if parent is not None and parent not in bones:
                raise ValueError(f"{path}.bones: bone {name!r} has unknown parent {parent!r}")
            name = parent
        for name in reversed(pending):
            ordered[name] = pending[name]
    return list(ordered.values())


def parse_geometry(document: dict) -> dict[str, dict]:
    """Parse modern box-UV cuboids; reject any unsupported entry with ValueError."""
    _object(document, {"format_version", "minecraft:geometry"}, "geometry document")
    if document.get("format_version") not in _SUPPORTED_VERSIONS:
        raise ValueError(f"format_version: expected one of {_SUPPORTED_VERSIONS}")
    geometries = _array(document.get("minecraft:geometry"), "minecraft:geometry")
    models = {}
    for i, entry in enumerate(geometries):
        path = f"minecraft:geometry[{i}]"
        _object(entry, {"description", "bones"}, path)
        desc_path = f"{path}.description"
        desc = _object(entry.get("description"), {
            "identifier", "texture_width", "texture_height", "visible_bounds_width",
            "visible_bounds_height", "visible_bounds_offset",
        }, desc_path)
        identifier = _name(desc.get("identifier"), f"{desc_path}.identifier")
        if not identifier.startswith("geometry.") or not identifier[len("geometry."):].strip():
            raise ValueError(f"{desc_path}.identifier: expected a geometry.* identifier")
        if identifier in models:
            raise ValueError(f"{desc_path}.identifier: duplicate geometry {identifier!r}")
        model = {key: _number(desc.get(key), f"{desc_path}.{key}", integer=True, minimum=1)
                 for key in ("texture_width", "texture_height")}
        for key in ("visible_bounds_width", "visible_bounds_height"):
            if key in desc:
                model[key] = _number(desc[key], f"{desc_path}.{key}", minimum=0)
        if "visible_bounds_offset" in desc:
            model["visible_bounds_offset"] = _java_axes(
                _vector(desc["visible_bounds_offset"], f"{desc_path}.visible_bounds_offset"))
        atlas = (model["texture_width"], model["texture_height"])
        bones = {}
        for j, raw in enumerate(_array(entry.get("bones", []), f"{path}.bones")):
            bone_path = f"{path}.bones[{j}]"
            _object(raw, {"name", "parent", "pivot", "rotation", "cubes", "mirror"}, bone_path)
            name = _name(raw.get("name"), f"{bone_path}.name")
            if name in bones:
                raise ValueError(f"{bone_path}.name: duplicate bone {name!r}")
            parent = _name(raw["parent"], f"{bone_path}.parent") if "parent" in raw else None
            pivot = _java_axes(_vector(raw.get("pivot", _ZERO), f"{bone_path}.pivot"))
            rotation = _java_axes(_vector(raw.get("rotation", _ZERO), f"{bone_path}.rotation"))
            mirror = _mirror(raw.get("mirror", False), f"{bone_path}.mirror")
            cubes = [_cube(cube, pivot, mirror, atlas, f"{bone_path}.cubes[{k}]")
                     for k, cube in enumerate(_array(raw.get("cubes", []), f"{bone_path}.cubes"))]
            bones[name] = {"name": name, "parent": parent, "pivot": pivot,
                           "rotation": rotation, "cubes": cubes}
        model["bones"] = _parent_first(bones, path)
        # Convert absolute pivots to parent-local before modifying any parents.
        for bone in reversed(model["bones"]):
            if bone["parent"] is not None:
                bone["pivot"] = _difference(bone["pivot"], bones[bone["parent"]]["pivot"])
        models[identifier] = model
    return models
