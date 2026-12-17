"""Prepare a small Bedrock pack or compare an exported world region with its witnesses.

This offline tool observes bytes, not gameplay or the meaning of Findable.
Run: python -m tests.nbt_barrel_probe --help
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct

from bedrock_port.structure_codec import _LittleEndianNBT
from tests.test_structure_codec import (
    _field, _fixture, _int_list, _le_int, _list, _position_record, _stack, _state,
)

# Names vary only those two fields. The inventory and secondary-layer cases are controls.
CASES = {
    "plain_compound": (False, 10), "plain_end": (False, 0),
    "findable_compound": (True, 10), "findable_end": (True, 0),
    "filled_control": (False, 10), "secondary_control": (False, 10),
}
SIZE = (2, 1, 3)
AIR, STONE, BARREL = (0, 0, 0), (0, 0, 2), (1, 0, 2)
STACKS = [(0, "minecraft:cookie", 3), (26, "minecraft:black_dye", 2)]


def fixture(case):
    findable, element = CASES[case]
    stacks = STACKS if case == "filled_control" else []
    items = _list(element, len(stacks), b"".join(_stack(name, slot, count) for slot, name, count in stacks))
    record = _position_record("5", "Barrel", (12, -35, 9), items=items,
                              extra=_field(1, "Findable", b"\0") if findable else b"")
    states = _field(3, "facing_direction", _le_int(4)) + _field(1, "open_bit", b"\0")
    palette = [_state("minecraft:barrel", states), _state("minecraft:air"), _state("minecraft:stone")]
    second = [-1] * 6
    if case == "secondary_control":
        palette.append(_state("minecraft:water", _field(3, "liquid_depth", _le_int(0))))
        second[5] = 3
    return _fixture(size=SIZE, primary=_int_list(1, -1, 2, -1, -1, 0), secondary=_int_list(*second),
                    positions=record + b"\0", palette=_list(10, len(palette), b"".join(palette)),
                    origin=_int_list(11, -35, 7))


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def prepare(directory):
    directory.mkdir()  # Never overwrite an existing capture or pack.
    structures = directory / "structures/nbt_barrel"
    structures.mkdir(parents=True)
    manifest = {"format_version": 2, "header": {
        "name": "NBT Barrel Gate", "description": "Bedrock observation fixtures; not evidence of parity",
        "uuid": "f262b7a9-81b4-4844-aa68-e39d05eaa7df", "version": [1, 0, 0], "min_engine_version": [1, 21, 80]},
        "modules": [{"type": "data", "uuid": "0420162c-f540-4468-94a3-34a0d6ec3cf1", "version": [1, 0, 0]}]}
    (directory / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf8")
    hashes = {}
    for case in CASES:
        raw = fixture(case)
        (structures / (case + ".mcstructure")).write_bytes(raw)
        hashes[case] = sha(raw)
    return hashes


def typed(fields, key, tag):
    actual, value = fields[key]
    if actual != tag:
        raise ValueError(f"{key}: expected tag {tag}, got {actual}")
    return value


def list_of(fields, key, tag):
    element, count, payload = typed(fields, key, 9)
    if element != tag:
        raise ValueError(f"{key}: expected list of {tag}, got {element}")
    if tag == 3:
        return list(struct.unpack(f"<{count}i", payload))
    return payload


def compare(raw, case, angle):
    """Read a six-cell export, not an original fixture. No claim of engine provenance."""
    if case == "secondary_control":
        raise ValueError("secondary_control is a converter rejection witness, not a capture case")
    root = _LittleEndianNBT(raw).root()
    if typed(root, "format_version", 3) != 1:
        raise ValueError("unsupported capture format_version; expected 1")
    size = list_of(root, "size", 3)
    origin = list_of(root, "structure_world_origin", 3)
    if angle not in (0, 90) or size != ([2, 1, 3] if angle == 0 else [3, 1, 2]) or len(origin) != 3:
        raise ValueError(f"unexpected rotation, region dimensions or origin: {angle}, {size}, {origin}")
    data = typed(root, "structure", 10)
    default = typed(typed(data, "palette", 10), "default", 10)
    palette = list_of(default, "block_palette", 10)
    primary, secondary = list_of(data, "block_indices", 9)
    layers = []
    for layer in (primary, secondary):
        if layer[:2] != (3, 6):
            raise ValueError("expected six integer cells in both layers")
        layers.append(struct.unpack("<6i", layer[2]))
    first, second = layers
    if any(i < -1 or i >= len(palette) for layer in layers for i in layer):
        raise ValueError("palette index out of range")

    def rotate(p):
        x, y, z = p
        return (2 - z, y, x) if angle == 90 else p

    def offset(p):
        x, y, z = p
        return (x * size[1] + y) * size[2] + z

    omissions = ((0, 0, 1), (1, 0, 0), (1, 0, 1))
    expected = {AIR: "minecraft:air", STONE: "minecraft:stone", BARREL: "minecraft:barrel",
                **{p: "minecraft:gold_block" for p in omissions}}
    mismatches = []
    names = []
    if typed(data, "entities", 9)[1]:
        mismatches.append("capture contains entities")
    for p, wanted in expected.items():
        idx = first[offset(rotate(p))]
        actual = None if idx == -1 else typed(palette[idx], "name", 8)
        names.append((rotate(p), actual))
        if actual != wanted:
            mismatches.append(f"{rotate(p)}: expected {wanted}, observed {actual}")
    if any(i != -1 for i in second):
        mismatches.append("a world cell has a non-empty secondary layer")
    pos = rotate(BARREL)
    barrel_i = first[offset(pos)]
    if barrel_i < 0:
        raise ValueError("missing barrel cell")
    states = typed(palette[barrel_i], "states", 10)
    if any(t not in (1, 3, 8) for t, _ in states.values()):
        raise ValueError("unexpected block-state tag")
    if states.get("open_bit") != (1, 0) or states.get("facing_direction") != (3, 4 if angle == 0 else 2):
        mismatches.append("closed bit or facing differs")
    positions = typed(default, "block_position_data", 10)
    record = typed(positions, str(offset(pos)), 10)
    if set(positions) != {str(offset(pos))}:
        mismatches.append("unexpected additional position records")
    fields = typed(record, "block_entity_data", 10)
    if typed(fields, "id", 8) != "Barrel" or typed(fields, "isMovable", 1) != 1:
        mismatches.append("unexpected barrel id or isMovable value")
    xyz = tuple(typed(fields, k, 3) for k in "xyz")
    if xyz != tuple(a + b for a, b in zip(origin, pos)):
        mismatches.append("block entity coordinates do not match capture origin and offset")
    findable = fields.get("Findable")
    if findable not in (None, (1, 0)):
        raise ValueError(f"unexpected Findable tag/value: {findable[0]}, expected absent or byte 0")
    element, count, stacks = typed(fields, "Items", 9)
    if element not in (0, 10):
        raise ValueError(f"Items list has unexpected element tag {element}")
    items = sorted((typed(s, "Slot", 1), typed(s, "Name", 8), typed(s, "Count", 1)) for s in stacks)
    if items != (STACKS if case == "filled_control" else []):
        mismatches.append("slot indices, item identities or counts differ")
    return {"evidence": "export_comparison_only", "case": case, "rotation": angle, "input_sha256": sha(fixture(case)), "capture_sha256": sha(raw),
            "origin": origin, "size": size, "cells": names, "secondary": second,
            "barrel_position": xyz, "barrel_states": states, "barrel_fields": sorted(fields),
            "record_fields": sorted(record), "findable_tag_value": findable,
            "items_element_tag": element, "items_length": count, "slots": items, "mismatches": mismatches}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("prepare").add_argument("new_directory", type=Path)
    cap = sub.add_parser("capture", help="compare an exported region; a match alone is not runtime parity")
    cap.add_argument("file", type=Path)
    cap.add_argument("case", choices=[c for c in CASES if c != "secondary_control"])
    cap.add_argument("angle", type=int, choices=(0, 90))
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            result = prepare(args.new_directory)
        else:
            with args.file.open("rb") as handle:
                raw = handle.read(16 * 1024 * 1024 + 1)
            result = compare(raw, args.case, args.angle)
    except (OSError, ValueError, KeyError, TypeError, struct.error) as exc:
        parser.exit(2, f"{parser.prog}: {exc}\n")
    print(json.dumps(result, indent=2, sort_keys=True))
    return 1 if result.get("mismatches") else 0


if __name__ == "__main__":
    raise SystemExit(main())
