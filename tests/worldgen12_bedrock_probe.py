"""Write original, isolated Bedrock packs for the issue #12 coordinate witness.

This only authors input. It does not run Minecraft or attest to engine results.
"""
import argparse
import hashlib
import json
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5


DX, DZ = 7, 5
FIXED_Y, HEIGHT_PAD = 250, 96
NULL, ZERO, BASE, FINAL, OTHER, WRONG_X = 192, 208, 224, 229, 240, 244
MARKER = "minecraft:lime_concrete"
NAMESPACE = "bpt_coord_witness"


def validate_origin(bx, bz):
    if (type(bx) is not int or type(bz) is not int or bx % 16 or bz % 16
            or not -64 <= bx <= 64 or not -64 <= bz <= 64 or bz == 0):
        raise ValueError("use chunk-aligned X/Z from -64 to 64 and a nonzero Z origin")


def cases(bx, bz):
    validate_origin(bx, bz)
    px, pz = bx + DX, bz + DZ
    classify = (f"((v.worldx ?? -999) != {px}) ? {WRONG_X} : "
                f"(((v.worldz ?? -999) == -999) ? {NULL} : "
                f"((v.worldz == 0) ? {ZERO} : "
                f"((v.worldz == {bz}) ? {BASE} : ((v.worldz == {pz}) ? {FINAL} : {OTHER}))))")
    height = f"query.heightmap((v.worldx ?? 0), (v.worldz ?? 0)) + {HEIGHT_PAD}"
    return {
        "fixed": ("xyz", FIXED_Y),
        "raw_xyz": ("xyz", classify), "raw_xzy": ("xzy", classify),
        "height_xyz": ("xyz", height), "height_xzy": ("xzy", height),
        "height_zero": ("xzy", f"query.heightmap({px}, 0) + {HEIGHT_PAD}"),
        "height_base": ("xzy", f"query.heightmap({px}, {bz}) + {HEIGHT_PAD}"),
        "height_final": ("xzy", f"query.heightmap({px}, {pz}) + {HEIGHT_PAD}"),
    }


def build(out, case, bx, bz):
    by_case = cases(bx, bz)
    order, y = by_case[case]
    name = f"Issue 12 coordinate witness: {case} at {bx},{bz}"

    def pack_id(role):
        return str(uuid5(NAMESPACE_URL, f"bedrock-port-toolkit/worldgen12/v1/{case}/{bx}/{bz}/{role}"))

    documents = {
        "manifest.json": {"format_version": 2,
                          "header": {"name": name, "description": "Original Bedrock QA fixture",
                                     "uuid": pack_id("header"), "version": [1, 0, 0],
                                     "min_engine_version": [1, 21, 110]},
                          "modules": [{"type": "data", "uuid": pack_id("data"), "version": [1, 0, 0]}]},
        "features/marker.json": {"format_version": "1.21.10", "minecraft:single_block_feature": {
            "description": {"identifier": f"{NAMESPACE}:marker"}, "places_block": MARKER,
            "may_replace": ["minecraft:air"], "enforce_placement_rules": False,
            "enforce_survivability_rules": False}},
        "feature_rules/marker_rule.json": {"format_version": "1.21.10", "minecraft:feature_rules": {
            "description": {"identifier": f"{NAMESPACE}:marker_rule", "places_feature": f"{NAMESPACE}:marker"},
            "conditions": {"placement_pass": "surface_pass",
                           "minecraft:biome_filter": [{"test": "has_biome_tag", "operator": "==",
                                                       "value": "overworld"}]},
            "distribution": {"iterations": 1, "coordinate_eval_order": order, "x": DX, "y": y, "z": DZ}}},
    }
    out.mkdir()  # Same pack name active only once per world. Do not replace an existing directory.
    hashes = {}
    for rel, document in documents.items():
        path = out / rel
        path.parent.mkdir(exist_ok=True)
        data = (json.dumps(document, indent=2, sort_keys=True) + "\n").encode("utf-8")
        path.write_bytes(data)
        hashes[rel] = hashlib.sha256(data).hexdigest()
    return {"case": case, "coordinate_eval_order": order, "y_expression": y,
            "expected_marker_xz": [bx + DX, bz + DZ], "chunk_origin_xz": [bx, bz],
            "block": MARKER, "files_sha256": hashes, "evidence": "input_only_no_engine_run"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=tuple(cases(0, 16)))
    parser.add_argument("new_directory", type=Path)
    parser.add_argument("--base-x", type=int, required=True)
    parser.add_argument("--base-z", type=int, required=True)
    args = parser.parse_args()
    try:
        result = build(args.new_directory, args.case, args.base_x, args.base_z)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"{parser.prog}: {exc}\n")
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
