"""Six literal solid-color directions for one stateless opaque full cube."""
import re
import struct

from .half_piece import uniform_opaque
from .reader import InputError


FACES = ("down", "east", "north", "south", "up", "west")
TEXTURE_DIR = "bedrock_port_faces"
_VERSION = re.compile(r"1\.(0|[1-9][0-9]{0,2})\.(0|[1-9][0-9]{0,2})")
FULL_CUBE = "minecraft:geometry.full_block"
LIMITATION = ("Six opaque face bindings on a full cube; Java particles use the up texture. "
              "Bedrock UV, effects, and in-hand parity are not verified.")


def candidate(materials):
    # Leave the original uniform wildcard path alone, including its diagnostics.
    return isinstance(materials, dict) and bool(materials.keys() - {"*"})


def resolve(document, components, resource_packs, resources, *, pack_closure):
    version = document.get("format_version")
    match = _VERSION.fullmatch(version) if isinstance(version, str) else None
    if not match or tuple(map(int, match.groups())) < (21, 80):
        raise InputError("six-face cube requires block format_version 1.21.80 or newer")
    if document.get("use_beta_features", False) is not False:
        raise InputError("six-face cube does not support beta features")
    if components.get("minecraft:geometry") != FULL_CUBE:
        raise InputError("six-face cube requires literal minecraft:geometry.full_block")
    if components.keys() - {"minecraft:geometry", "minecraft:material_instances", "minecraft:loot"}:
        raise InputError("six-face cube cannot combine additional block behavior")
    if any(path.lower().startswith("scripts/") for pack in pack_closure for path in pack.files):
        raise InputError("six-face cube is not supported in a pack closure with scripts")
    materials = components["minecraft:material_instances"]
    if materials.keys() != set(FACES):
        raise InputError("six-face cube requires exactly down, east, north, south, up and west; no wildcard")
    paths, textures = {}, {}
    for face in FACES:
        material = materials[face]
        if (not isinstance(material, dict) or material.keys() != {"texture", "render_method"}
                or material["render_method"] != "opaque"
                or not isinstance(material["texture"], str) or not material["texture"].strip()):
            raise InputError(f"six-face cube {face}: expected one explicit opaque texture object")
        path, raw = resources.texture(resource_packs, "block", material["texture"])
        # The common resolver already verifies bounded valid PNG data. Uniform
        # color makes orientation irrelevant; do not infer cross-edition UVs.
        if struct.unpack_from(">II", raw, 16) != (16, 16) or not uniform_opaque(raw):
            raise InputError(f"six-face cube {face}: texture must be solid opaque 16x16 PNG")
        paths[face], textures[face] = path, raw
    return paths, textures


def model_and_assets(namespace, name, paths, textures):
    if (not isinstance(paths, dict) or not isinstance(textures, dict)
            or paths.keys() != set(FACES) or paths.keys() != textures.keys()
            or any(not isinstance(paths[side], str) or not isinstance(textures[side], bytes)
                   or not textures[side] for side in FACES)):
        raise InputError(f"invalid six-face cube payload: {namespace}:{name}")
    # Use only the validated registry identifier and canonical face labels for
    # generated names; an atlas key or source path cannot direct writes.
    refs, assets = {}, {}
    for side in FACES:
        location = f"block/{TEXTURE_DIR}/{name}/{side}"
        refs[side] = f"{namespace}:{location}"
        assets[f"assets/{namespace}/textures/{location}.png"] = textures[side]
    refs["particle"] = "#up"
    return {"parent": "minecraft:block/cube", "textures": refs}, assets
