"""Plan a narrow Bedrock shape subset and render its Java 26.3 building blocks.

The JSON rule recognizes placement-face pillars only. Custom slabs, stairs and
walls cannot be identified by a geometry name or a trait alone. Their renderer
accepts an independently verified conversion decision, not a Bedrock property.

The caller owns atlas/PNG resolution, collision checks for generated file names,
registration (including BlockItem), tag merging, loot, names, and pack-level
scripts. Rendering does not translate mining, stripping, sounds, creative tabs,
Bedrock culling or per-face UV differences. A plan describes shape and material
mapping only, not full gameplay parity or a completed port.
"""
from collections.abc import Mapping
from dataclasses import dataclass
import re


_ID = re.compile(r"[a-z0-9_][a-z0-9_.-]*:[a-z0-9_][a-z0-9_.-]*")
_TEXTURE = re.compile(r"[a-z0-9_.-]+:[a-z0-9_./-]+")
_VERSION = re.compile(r"1\.([0-9]{1,3})\.([0-9]{1,3})")
_FACE_TERM = re.compile(
    r"\s*(?:q|query)\.block_state\s*\(\s*(['\"])minecraft:block_face\1\s*\)\s*"
    r"==\s*(['\"])(up|down|north|south|east|west)\2\s*"
)
_HORIZONTAL = ("north", "east", "south", "west")
_AXIS_ROTATIONS = {
    "east": [0, 0, 90], "west": [0, 0, 90], "up": [0, 0, 0], "down": [0, 0, 0],
    "north": [90, 0, 0], "south": [90, 0, 0],
}
_FULL_BOX = {"origin": [-8, 0, -8], "size": [16, 16, 16]}
_CLASSES = {"pillar": "RotatedPillarBlock", "slab": "SlabBlock", "stairs": "StairBlock", "wall": "WallBlock"}
PILLAR_HORIZONTAL_MODELS = "bedrock_port_pillar_horizontal"
_STAIR_TRAITS_ONLY = "stair traits do not establish native corner, geometry, collision or waterlogging behavior"


@dataclass(frozen=True)
class BlockPlan:
    """Result of a planning helper; use those helpers rather than constructing it directly."""

    id: str | None
    family: str | None = None
    texture_keys: tuple[str, ...] = ()
    reason: str | None = None
    light: int = 0
    base_block: str | None = None

    @property
    def status(self) -> str:
        return "manual" if self.reason is not None else "planned"


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _block_id(value):
    return isinstance(value, str) and len(value) <= 255 and _ID.fullmatch(value) and not value.endswith(".")


def _texture_key(value):
    return isinstance(value, str) and bool(value.strip())


def _enabled(traits, trait, state):
    value = traits.get(f"minecraft:{trait}")
    states = value.get("enabled_states") if isinstance(value, dict) else None
    return isinstance(states, list) and f"minecraft:{state}" in states


def _pillar_permutations(permutations):
    _require(isinstance(permutations, list), "block_face permutations must be an array")
    seen = set()
    for permutation in permutations:
        _require(isinstance(permutation, dict) and permutation.keys() == {"condition", "components"},
                 "expected condition and components in each block_face permutation")
        condition = permutation["condition"]
        matches = ([_FACE_TERM.fullmatch(term) for term in condition.split("||")]
                   if isinstance(condition, str) else [])
        _require(matches and all(matches), "unsupported block_face permutation condition")
        components = permutation["components"]
        _require(isinstance(components, dict) and components.keys() == {"minecraft:transformation"},
                 "block_face permutations may only change minecraft:transformation")
        transformation = components["minecraft:transformation"]
        _require(isinstance(transformation, dict) and transformation.keys() == {"rotation"},
                 "block_face transformations must contain only rotation")
        rotation = transformation["rotation"]
        for match in matches:
            face = match[3]
            _require(face not in seen, f"multiple permutations affect block_face {face}")
            _require(isinstance(rotation, list) and all(type(angle) in (int, float) for angle in rotation)
                     and rotation == _AXIS_ROTATIONS[face],
                     f"block_face {face} does not rotate the pillar to the supported axis")
            seen.add(face)
    _require(seen.issuperset(_HORIZONTAL), "block_face permutations do not cover all horizontal faces")


def _pillar_components(components):
    geometry = components.get("minecraft:geometry")
    full_block = "minecraft:geometry.full_block"
    _require(geometry in (full_block, {"identifier": full_block}), "pillar requires built-in full-block geometry")
    for key in ("minecraft:collision_box", "minecraft:selection_box"):
        box = components.get(key, True)
        _require(box is True or (box == _FULL_BOX and all(
            type(coordinate) in (int, float) for vector in box.values() for coordinate in vector
        )), f"pillar requires full-block {key}")
    light = components.get("minecraft:light_emission", 0)
    _require(type(light) is int and 0 <= light <= 15, "minecraft:light_emission must be an integer from 0 to 15")
    materials = components.get("minecraft:material_instances")
    _require(isinstance(materials, dict) and "*" in materials and materials.keys() <= {"*", "up", "down"},
             "pillar material instances must be '*' and optional 'up'/'down' faces")
    for material in materials.values():
        _require(isinstance(material, dict) and material.keys() == {"texture", "render_method"}
                 and material["render_method"] == "opaque" and _texture_key(material["texture"]),
                 "pillar requires explicit opaque material instances")
    side = materials["*"]["texture"]
    top = materials.get("up", materials["*"])["texture"]
    bottom = materials.get("down", materials["*"])["texture"]
    _require(top == bottom, "pillar end faces must use the same texture")
    return tuple(dict.fromkeys((side, top))), light


def plan_block(document: object) -> BlockPlan:
    """Take a parsed Bedrock block JSON document, returning a plan or a manual reason.

    Pillars use the 1.20.20+ placement-position trait and the canonical block_face
    quarter-turns. Conditions may only use disjunctions of face equalities, and
    an omitted up/down permutation leaves the identity transform in effect.
    """
    identifier = None
    try:
        _require(isinstance(document, dict), "expected a Bedrock block document")
        block = document.get("minecraft:block")
        _require(isinstance(block, dict) and isinstance(block.get("description"), dict),
                 "expected minecraft:block and its description")
        description = block["description"]
        candidate = description.get("identifier")
        _require(_block_id(candidate) and not candidate.startswith("minecraft:"), "invalid Bedrock block identifier")
        identifier = candidate
        version = document.get("format_version")
        version = _VERSION.fullmatch(version) if isinstance(version, str) else None
        _require(version and tuple(map(int, version.groups())) >= (20, 20),
                 "expected a Bedrock block format_version of 1.20.20 or newer")
        _require(document.keys() <= {"format_version", "minecraft:block", "use_beta_features"},
                 "unsupported Bedrock block document fields")
        _require(block.keys() <= {"description", "components", "permutations"}, "unsupported minecraft:block fields")
        _require(description.keys() <= {"identifier", "menu_category", "traits", "states"},
                 "unsupported block description fields")
        traits = description.get("traits", {})
        _require(isinstance(traits, dict), "block traits must be an object")
        if _enabled(traits, "connection", "cardinal_connections"):
            raise ValueError("cardinal connections do not establish native wall post, height or neighbor rules")
        if _enabled(traits, "placement_position", "vertical_half"):
            if "minecraft:placement_direction" in traits:
                raise ValueError(_STAIR_TRAITS_ONLY)
            raise ValueError("vertical_half alone does not establish native slab geometry, merging or waterlogging")
        _require(_enabled(traits, "placement_position", "block_face"), "no supported native shape traits")
        _require(traits == {"minecraft:placement_position": {"enabled_states": ["minecraft:block_face"]}},
                 "pillar requires only the block_face placement trait")
        _require(document.get("use_beta_features", False) is False, "beta block features are not supported for pillars")
        _require(description.get("states", {}) == {}, "custom block states are not supported for pillars")
        components = block.get("components")
        _require(isinstance(components, dict), "block components must be an object")
        extra = components.keys() - {"minecraft:geometry", "minecraft:material_instances", "minecraft:collision_box",
                                     "minecraft:selection_box", "minecraft:light_emission"}
        _require(not extra, f"unsupported block component: {', '.join(sorted(extra))}")
        textures, light = _pillar_components(components)
        _pillar_permutations(block.get("permutations", []))
        return BlockPlan(identifier, "pillar", textures, light=light)
    except ValueError as error:
        return BlockPlan(identifier, reason=str(error))


def verified_native_shape(identifier: str, family: str, texture_key: str, *, base_block: str | None = None) -> BlockPlan:
    """Plan rendering after separate verification of a uniform opaque native shape.

    This is not a classifier. The caller must establish source geometry, boxes,
    UV/material compatibility and native placement, waterlogging, and neighbor
    behavior (including slab merging, stair corners, or wall sides/post). Stairs
    require the Java ID of a distinct base block registered before the stairs.
    """
    _require(_block_id(identifier) and not identifier.startswith("minecraft:"), "invalid custom block identifier")
    _require(family in ("slab", "stairs", "wall"), "expected slab, stairs or wall")
    _require(_texture_key(texture_key), "expected one opaque material texture key")
    if family == "stairs":
        _require(_block_id(base_block) and base_block != identifier,
                 "stairs require a distinct registered Java base block identifier")
    else:
        _require(base_block is None, "only stairs take a base block identifier")
    return BlockPlan(identifier, family, (texture_key,), base_block=base_block)


def _require_planned(plan):
    _require(plan.status == "planned", "cannot render a manual block plan")


def render_registration(plan: BlockPlan) -> str:
    """Return a constructor expression for GeneratedMod's registerBlock body.

    The host provides blockKey, BlockBehaviour, BuiltInRegistries and Identifier,
    and performs actual registration. The empty stair body accesses the protected
    vanilla constructor without overriding any behavior. The generator must
    compile this expression against its Minecraft target before publishing.
    """
    _require_planned(plan)
    properties = "BlockBehaviour.Properties.of().setId(blockKey)"
    if plan.light:
        properties += f".lightLevel(state -> {plan.light})"
    if plan.family == "half_piece":
        return f"new NonMergingHalfBlock({properties}.noOcclusion())"
    constructor = f"new net.minecraft.world.level.block.{_CLASSES[plan.family]}"
    if plan.family == "stairs":
        namespace, name = plan.base_block.split(":")
        base = (f'BuiltInRegistries.BLOCK.getOptional(Identifier.fromNamespaceAndPath("{namespace}", "{name}"))'
                ".orElseThrow().defaultBlockState()")
        return f"{constructor}({base}, {properties}) {{}}"
    return f"{constructor}({properties})"


def _variant(model, *, x=0, y=0, uvlock=False):
    value = {"model": model}
    if x:
        value["x"] = x
    if y:
        value["y"] = y
    if uvlock:
        value["uvlock"] = True
    return value


def _stairs(model):
    variants = {}
    for index, facing in enumerate(("east", "south", "west", "north")):
        for half in ("bottom", "top"):
            for shape in ("straight", "inner_left", "inner_right", "outer_left", "outer_right"):
                corner, _, direction = shape.partition("_")
                suffix = f"_{corner}" if direction else ""
                x = 180 if half == "top" else 0
                y = (index * 90 - 90 * (direction == "left") + 90 * bool(x and direction)) % 360
                variants[f"facing={facing},half={half},shape={shape}"] = _variant(
                    model + suffix, x=x, y=y, uvlock=bool(x or y))
    return variants


def _wall(model):
    parts = [{"when": {"up": "true"}, "apply": _variant(model + "_post")}]
    for index, face in enumerate(_HORIZONTAL):
        for state, suffix in (("low", "_side"), ("tall", "_side_tall")):
            parts.append({"when": {face: state}, "apply": _variant(model + suffix, y=index * 90, uvlock=True)})
    return parts


def render_resources(plan: BlockPlan, textures: Mapping[str, str]) -> dict[str, dict]:
    """Return fresh JSON values by resource-root-relative path (not serialized).

    Textures map each requested Bedrock atlas key to a validated, namespaced Java
    texture location without the textures/ prefix or .png suffix. The caller
    must provide the actual asset and merge the wall tag contribution.
    """
    _require_planned(plan)
    for key in plan.texture_keys:
        ref = textures.get(key)
        _require(isinstance(ref, str) and _TEXTURE.fullmatch(ref)
                 and not ref.endswith(".png") and len(ref) <= 512
                 and ref.split(":", 1)[0] not in (".", "..")
                 and all(part and part not in (".", "..") and not part.endswith(".")
                         for part in ref.split(":", 1)[1].split("/")),
                 f"invalid or missing Java texture for {key!r}")
    texture = textures[plan.texture_keys[0]]
    namespace, name = plan.id.split(":")
    assets = f"assets/{namespace}"
    model = f"{namespace}:block/{name}"
    item_model = model
    files = {}

    def model_file(suffix, parent, model_textures, *, directory="block"):
        files[f"{assets}/models/{directory}/{name}{suffix}.json"] = {
            "parent": f"minecraft:block/{parent}", "textures": dict(model_textures),
        }

    if plan.family == "pillar":
        model_textures = {"side": texture, "end": textures[plan.texture_keys[-1]]}
        model_file("", "cube_column", model_textures)
        model_file("", "cube_column_horizontal", model_textures, directory=PILLAR_HORIZONTAL_MODELS)
        horizontal_model = f"{namespace}:{PILLAR_HORIZONTAL_MODELS}/{name}"
        state = {"variants": {"axis=x": _variant(horizontal_model, x=90, y=90),
                              "axis=y": _variant(model), "axis=z": _variant(horizontal_model, x=90)}}
    elif plan.family == "half_piece":
        model_file("", "slab", dict.fromkeys(("top", "bottom", "side"), texture))
        state = {"variants": {"half=bottom": _variant(model), "half=top": _variant(model, x=180)}}
    elif plan.family == "slab":
        model_textures = dict.fromkeys(("top", "bottom", "side"), texture)
        model_file("", "slab", model_textures)
        model_file("_top", "slab_top", model_textures)
        model_file("_double", "cube_all", {"all": texture})
        state = {"variants": {"type=bottom": _variant(model), "type=top": _variant(model + "_top"),
                              "type=double": _variant(model + "_double")}}
    elif plan.family == "stairs":
        for suffix, parent in (("", "stairs"), ("_inner", "inner_stairs"), ("_outer", "outer_stairs")):
            model_file(suffix, parent, dict.fromkeys(("top", "bottom", "side"), texture))
        state = {"variants": _stairs(model)}
    else:
        for suffix, parent in (("_post", "template_wall_post"), ("_side", "template_wall_side"),
                               ("_side_tall", "template_wall_side_tall"), ("_inventory", "wall_inventory")):
            model_file(suffix, parent, {"wall": texture})
        item_model += "_inventory"
        state = {"multipart": _wall(model)}
        files["data/minecraft/tags/block/walls.json"] = {"replace": False, "values": [plan.id]}
    files[f"{assets}/blockstates/{name}.json"] = state
    files[f"{assets}/items/{name}.json"] = {"model": {"type": "minecraft:model", "model": item_model}}
    return files
