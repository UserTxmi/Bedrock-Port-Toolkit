"""Translate Bedrock structure palette entries and rotate local structure coordinates."""
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from .block_rules import _block_id


_STATELESS = frozenset(f"minecraft:{name}" for name in (
    "air", "stone", "blackstone", "obsidian", "crying_obsidian", "chiseled_tuff",
    "chiseled_tuff_bricks", "polished_tuff", "tuff_bricks", "enchanting_table",
))
_CARDINAL = ("north", "east", "south", "west")
_FACING_DIRECTION = ("down", "up", "north", "south", "west", "east")
# block_rules proves the rotations of these six placement faces for native pillars.
_FACE_AXIS = {"east": "x", "west": "x", "up": "y", "down": "y", "north": "z", "south": "z"}


@dataclass(frozen=True)
class JavaBlockState:
    id: str
    properties: Mapping[str, str]


@dataclass(frozen=True)
class PaletteTranslation:
    family: str | None
    state: JavaBlockState | None = None
    reason: str | None = None

    @property
    def status(self) -> str:
        return "manual" if self.state is None else "automatic"


@dataclass(frozen=True)
class CustomBlockDependency:
    """The target registration and proven shape of a converted custom block."""

    java_id: str
    family: str


CustomBlockResolver = Callable[[str], CustomBlockDependency | None]


def _quarter_turns(rotation: int) -> int:
    if type(rotation) is not int or rotation not in (0, 90, 180, 270):
        raise ValueError("rotation must be 0, 90, 180, or 270 degrees")
    return rotation // 90


def _rotate_axis(axis: str, turns: int) -> str:
    if turns % 2 and axis != "y":
        return "z" if axis == "x" else "x"
    return axis


def _rotate_facing(facing: str, turns: int) -> str:
    return _CARDINAL[(_CARDINAL.index(facing) + turns) % 4] if facing in _CARDINAL else facing


def _stateless(name: str, states: Mapping[str, object], family: str, java_id: str) -> PaletteTranslation:
    if states:
        return PaletteTranslation(family, reason=f"{name}: expected no states")
    return PaletteTranslation(family, JavaBlockState(java_id, {}))


def translate_palette_entry(name: str, states: Mapping[str, object], *, rotation: int = 0,
                            resolve_custom: CustomBlockResolver | None = None) -> PaletteTranslation:
    """Translate a decoded name and complete state map, with clockwise rotation viewed from above.

    The resolver is scoped to the source structure's behavior pack and its visible
    dependencies. Return a dependency only for a proven converted block registered
    in the target (cube or block_rules pillar), not merely an ID match. Return None
    for missing or invisible blocks. Vanilla blocks never use the resolver.
    """
    turns = _quarter_turns(rotation)
    if not _block_id(name):
        return PaletteTranslation(None, reason=f"invalid Bedrock block identifier {name!r}")
    if not isinstance(states, Mapping):
        return PaletteTranslation(None, reason=f"{name}: states must be a mapping")
    if name in _STATELESS:
        return _stateless(name, states, "vanilla_stateless", name)
    if name == "minecraft:bone_block":
        family = "vanilla_pillar"
        deprecated, axis = states.get("deprecated"), states.get("pillar_axis")
        if (states.keys() == {"deprecated", "pillar_axis"} and type(deprecated) is int
                and deprecated == 0 and axis in ("x", "y", "z")):
            return PaletteTranslation(family, JavaBlockState(name, {"axis": _rotate_axis(axis, turns)}))
        return PaletteTranslation(family, reason=f"{name}: expected deprecated=0 and pillar_axis=x/y/z only")
    if name == "minecraft:carved_pumpkin":
        family = "vanilla_facing"
        key = "minecraft:cardinal_direction"
        facing = states.get(key)
        if states.keys() == {key} and facing in _CARDINAL:
            rotated = _rotate_facing(facing, turns)
            return PaletteTranslation(family, JavaBlockState(name, {"facing": rotated}))
        return PaletteTranslation(family, reason=f"{name}: expected only {key}=north/east/south/west")
    if name == "minecraft:barrel":
        facing, opened = states.get("facing_direction"), states.get("open_bit")
        if (states.keys() == {"facing_direction", "open_bit"} and type(facing) is int
                and 0 <= facing < len(_FACING_DIRECTION) and type(opened) is int and opened == 0):
            return PaletteTranslation("vanilla_barrel", JavaBlockState(name, {
                "facing": _rotate_facing(_FACING_DIRECTION[facing], turns), "open": "false",
            }))
        return PaletteTranslation("vanilla_barrel", reason=f"{name}: expected facing_direction=0..5 and open_bit=0 only")
    if name == "minecraft:polished_tuff_slab":
        key = "minecraft:vertical_half"
        half = states.get(key)
        if states.keys() == {key} and half in ("bottom", "top"):
            return PaletteTranslation("vanilla_slab", JavaBlockState(name, {"type": half, "waterlogged": "false"}))
        return PaletteTranslation("vanilla_slab", reason=f"{name}: expected only {key}=bottom/top")
    if name.startswith("minecraft:"):
        return PaletteTranslation(None, reason=f"{name}: no verified vanilla block rule")

    dependency = resolve_custom(name) if resolve_custom is not None else None
    if dependency is None:
        return PaletteTranslation(None, reason=f"{name}: no pack-visible converted block dependency")
    if dependency.family not in ("cube", "pillar"):
        return PaletteTranslation(None, reason=f"{name}: incompatible converted block family {dependency.family!r}")
    java_id = dependency.java_id
    if not _block_id(java_id) or java_id.startswith("minecraft:"):
        return PaletteTranslation(None, reason=f"{name}: invalid custom Java block identifier {java_id!r}")
    if dependency.family == "cube":
        return _stateless(name, states, "custom_cube", java_id)
    key = "minecraft:block_face"
    face = states.get(key)
    if states.keys() == {key} and isinstance(face, str) and face in _FACE_AXIS:
        return PaletteTranslation("custom_pillar", JavaBlockState(java_id, {"axis": _rotate_axis(_FACE_AXIS[face], turns)}))
    return PaletteTranslation("custom_pillar", reason=f"{name}: expected only {key}=east/west/up/down/north/south")


def translate_ender_chest(states: Mapping[str, object], rotation: int) -> PaletteTranslation:
    """Translate a dry ender chest backed by a validated position record."""
    name, family = "minecraft:ender_chest", "vanilla_ender_chest"
    key = "minecraft:cardinal_direction"
    facing = states.get(key)
    if states.keys() == {key} and facing in _CARDINAL:
        return PaletteTranslation(family, JavaBlockState(name, {
            "facing": _rotate_facing(facing, _quarter_turns(rotation)), "waterlogged": "false",
        }))
    return PaletteTranslation(family, reason=f"{name}: expected only {key}=north/east/south/west")


def _dimensions(size: Sequence[int]) -> tuple[int, int, int]:
    if (not isinstance(size, Sequence) or len(size) != 3
            or not all(type(n) is int and n > 0 for n in size)):
        raise ValueError("size must contain three positive integers")
    x, y, z = size
    return x, y, z


def rotate_size(size: Sequence[int], rotation: int) -> tuple[int, int, int]:
    """Return the rotated (width, height, depth)."""
    turns = _quarter_turns(rotation)
    width, height, depth = _dimensions(size)
    return (depth, height, width) if turns % 2 else (width, height, depth)


def rotate_position(position: Sequence[int], size: Sequence[int], rotation: int) -> tuple[int, int, int]:
    """Rotate a zero-based (x, y, z) clockwise into the new zero-based bounds."""
    turns = _quarter_turns(rotation)
    width, height, depth = _dimensions(size)
    if (not isinstance(position, Sequence) or len(position) != 3 or not all(
        type(p) is int and 0 <= p < limit for p, limit in zip(position, (width, height, depth))
    )):
        raise ValueError("position must contain three in-bounds integers")
    x, y, z = position
    if turns == 1:
        return depth - 1 - z, y, x
    if turns == 2:
        return width - 1 - x, y, depth - 1 - z
    if turns == 3:
        return z, y, width - 1 - x
    return x, y, z
