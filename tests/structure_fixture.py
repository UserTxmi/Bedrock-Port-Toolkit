"""Generate the original Structure Lab pack: python -m tests.structure_fixture OUTPUT.

Expected Java placement, with coordinates relative to the template origin:
- structure_lab:axis_sample (3 x 2 x 4): stone at (0, 0, 0) and (1, 0, 3),
  air at (0, 0, 1), and bone_block[axis=x] at (2, 1, 1). Prefill (0, 0, 1)
  and (0, 0, 2) with non-air: placement should clear the first and leave
  the second unchanged (the second is omitted, not air).
- structure_lab:nested/stone_sample (1 x 1 x 2): stone at (0, 0, 1);
  (0, 0, 0) is omitted.
- structure_lab:missing_dependency references the undefined
  structure_lab:missing_block at (0, 0, 0); structure_lab:malformed is truncated
  NBT. Neither should be emitted.
"""
import json
from pathlib import Path
import struct
import sys


_BYTE, _INT, _STRING, _LIST, _COMPOUND = 1, 3, 8, 9, 10
_BLOCK_VERSION = 18168865


def _int(value):
    return struct.pack("<i", value)


def _string(value):
    encoded = value.encode("utf-8")
    return struct.pack("<H", len(encoded)) + encoded


def _list(element, payloads):
    payloads = tuple(payloads)
    return bytes([element]) + _int(len(payloads)) + b"".join(payloads)


def _compound(*fields):
    return b"".join(bytes([tag]) + _string(name) + payload for name, tag, payload in fields) + b"\0"


def _state(name, value):
    if isinstance(value, bool):
        return name, _BYTE, struct.pack("<b", value)
    if isinstance(value, int):
        return name, _INT, _int(value)
    return name, _STRING, _string(value)


def encode_structure(size, palette, cells):
    """Encode an original little-endian template with an empty second layer.

    Palette entries are (block ID, state mapping), with bool, int and str
    states representing NBT Byte, Int and String. Cells map (x, y, z) to a
    palette index; absent coordinates are omitted rather than set to air.
    """
    width, height, depth = size
    primary = _list(_INT, (_int(cells.get((x, y, z), -1))
                          for x in range(width) for y in range(height) for z in range(depth)))
    secondary = _list(_INT, [_int(-1)] * (width * height * depth))
    blocks = _list(_COMPOUND, (
        _compound(("name", _STRING, _string(name)),
                  ("states", _COMPOUND, _compound(*(_state(key, value) for key, value in states.items()))),
                  ("version", _INT, _int(_BLOCK_VERSION)))
        for name, states in palette
    ))
    default = _compound(("block_palette", _LIST, blocks), ("block_position_data", _COMPOUND, _compound()))
    structure = _compound(("block_indices", _LIST, _list(_LIST, (primary, secondary))),
                          ("entities", _LIST, _list(_COMPOUND, ())),
                          ("palette", _COMPOUND, _compound(("default", _COMPOUND, default))))
    return bytes([_COMPOUND]) + _string("") + _compound(
        ("format_version", _INT, _int(1)),
        ("size", _LIST, _list(_INT, map(_int, size))),
        ("structure_world_origin", _LIST, _list(_INT, [_int(0)] * 3)),
        ("structure", _COMPOUND, structure),
    )


def build(directory):
    """Write the Structure Lab behavior pack and return its root."""
    root = Path(directory) / "structure-lab"
    root.mkdir(parents=True, exist_ok=True)
    manifest = {
        "format_version": 2,
        "header": {"name": "Structure Lab", "description": "Original structure conversion fixtures",
                   "uuid": "c5334478-d96a-4819-a836-f9fe1f9784dd", "version": [1, 0, 0],
                   "min_engine_version": [1, 21, 80]},
        "modules": [{"type": "data", "uuid": "0385eea4-9755-4d3a-b24a-103e55b4fecb",
                     "version": [1, 0, 0]}],
    }
    (root / "manifest.json").write_bytes((json.dumps(manifest, indent=2) + "\n").encode("utf-8"))
    stone = ("minecraft:stone", {})
    structures = root / "structures" / "structure_lab"
    for name, content in {
        "axis_sample": encode_structure((3, 2, 4),
                                        [stone, ("minecraft:air", {}),
                                         ("minecraft:bone_block", {"deprecated": False, "pillar_axis": "x"})],
                                        {(0, 0, 0): 0, (0, 0, 1): 1, (1, 0, 3): 0, (2, 1, 1): 2}),
        "nested/stone_sample": encode_structure((1, 1, 2), [stone], {(0, 0, 1): 0}),
        "missing_dependency": encode_structure((1, 1, 1), [("structure_lab:missing_block", {})], {(0, 0, 0): 0}),
        "malformed": b"\x0a\x00\x00\x03",  # A named Int tag without even its name length.
    }.items():
        path = structures / f"{name}.mcstructure"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    return root


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python -m tests.structure_fixture OUTPUT")
    build(sys.argv[1])
