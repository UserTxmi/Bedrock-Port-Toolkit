"""Build the synthetic position fixture, overlay its native oracle, or check a run."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import xml.etree.ElementTree as ET
from zipfile import ZipFile

from tests.fixtures import _pack, _zip
from tests.structure_fixture import _BYTE, _COMPOUND, _INT, _LIST, _compound, _int, _list, _state, _string, encode_structure
from tools.verify_build import verify_jar

_ASSETS = Path(__file__).with_name("structure_position_probe_assets")
_MOD = "bedrock_port_gametest"
_RESO = "data/position_lab/"
_CASES = {f"{_MOD}:structure/position_lab/layout/-place", f"{_MOD}:position_oracle/layout",
          f"{_MOD}:position_oracle/predicates"}


def build(output, *, ender_chest=False):
    bp, _ = _pack("position_lab", "Position Lab", 900, extra=False)
    del bp["manifest.json"]["dependencies"]
    palette = [("minecraft:barrel", {"facing_direction": 2, "open_bit": False}),
               ("minecraft:enchanting_table", {}), ("minecraft:air", {}),
               *(("minecraft:polished_tuff_slab", {"minecraft:vertical_half": half}) for half in ("bottom", "top"))]
    cells = {(0, 0, 0): 0, (1, 0, 2): 1, (1, 0, 1): 2, (0, 0, 2): 3, (1, 0, 0): 4}
    if ender_chest:
        cells[2, 0, 1] = len(palette)
        palette.append(("minecraft:ender_chest", {"minecraft:cardinal_direction": "west"}))
    layout = encode_structure((3 if ender_chest else 2, 1, 3), palette, cells)

    def stack(name, slot, count):
        return _compound(_state("Name", f"minecraft:{name}"), ("Slot", _BYTE, bytes([slot])),
                         ("Count", _BYTE, bytes([count])), ("Damage", 2, b"\0\0"), _state("WasPickedUp", False))

    def record(offset, kind, x, z, items=()):
        entity = _compound(_state("id", kind), _state("isMovable", True),
                           _state("x", x), _state("y", 60), _state("z", z), ("Items", _LIST, _list(_COMPOUND, items)))
        return str(offset), _COMPOUND, _compound(("block_entity_data", _COMPOUND, entity))

    def replace(field, tag, old, new, payload):
        key = bytes([tag]) + _string(field)
        if payload.count(key + old) != 1:
            raise ValueError(f"fixture field must be unique: {field}")
        return payload.replace(key + old, key + new, 1)

    layout = replace("structure_world_origin", _LIST, _list(_INT, map(_int, (0, 0, 0))),
                     _list(_INT, map(_int, (12, 60, -4))), layout)
    items = (stack("cookie", 26, 64), stack("cooked_fish", 0, 3), stack("muttoncooked", 8, 2),
             stack("emerald", 11, 9), stack("cooked_chicken", 5, 7))
    records = [record(0, "Barrel", 12, -4, items), record(5, "EnchantTable", 13, -2)]
    if ender_chest:
        records.append(record(7, "EnderChest", 14, -3))
    layout = replace("block_position_data", _COMPOUND, _compound(), _compound(*records), layout)
    files = {"manifest.json": bp["manifest.json"], "structures/position_lab/layout.mcstructure": layout}
    for name in ("grass", "deadbush", "diamond_block"):
        files[f"features/{name}.json"] = {"format_version": "1.21.60", "minecraft:single_block_feature": {
            "description": {"identifier": f"position_lab:{name}"}, "places_block": "minecraft:diamond_block" if name != "diamond_block" else "minecraft:obsidian",
            "enforce_placement_rules": False, "enforce_survivability_rules": False, "may_replace": [f"minecraft:{name}"],
        }}
    with output.open("xb") as stream:
        _zip(files, stream)


def prepare(project, destination, rotation):
    project, destination = project.resolve(), destination.resolve()
    if destination.is_relative_to(project) or project.is_relative_to(destination):
        raise ValueError("oracle overlay must be outside the converted project")
    source = project / "src/generated/gametest"
    metadata = json.loads((source / "resources/fabric.mod.json").read_bytes())
    metadata["entrypoints"]["main"].append("bedrockport.oracle.StructurePositionOracle")
    instances = Path("resources/data") / _MOD / "test_instance"
    template = json.loads((source / instances / "structure/position_lab/layout/-place.json").read_bytes())
    destination.mkdir(parents=True)
    for folder in ("java", "resources"):
        shutil.copytree(source / folder, destination / folder)
    (destination / "resources/fabric.mod.json").write_text(json.dumps(metadata), encoding="utf-8")
    oracle = Path("java/bedrockport/oracle/StructurePositionOracle.java")
    (destination / oracle).parent.mkdir(parents=True)
    source_java = (_ASSETS / oracle).read_text(encoding="utf-8")
    (destination / oracle).write_text(source_java.replace("@ROTATION@", str(rotation)), encoding="utf-8")
    folder = destination / instances / "position_oracle"
    folder.mkdir()
    for name in ("layout", "predicates"):
        (folder / f"{name}.json").write_text(json.dumps(dict(template, function=f"{_MOD}:position_oracle/{name}")),
                                             encoding="utf-8")
    (destination / "overlay.gradle").write_text(f"""gradle.projectsEvaluated {{
    def project = gradle.rootProject
    def overlay = new File(java.net.URI.create('{destination.as_uri()}'))
    project.sourceSets.gametest.java.setSrcDirs([new File(overlay, 'java')])
    project.sourceSets.gametest.resources.setSrcDirs([new File(overlay, 'resources')])
}}
""", encoding="utf-8")


def check(project):
    report = ET.parse(project / "build/test-results/gameTest/results.xml").getroot()
    cases = report.findall(".//testcase")
    if len(cases) != len(_CASES) or {case.get("name") for case in cases} != _CASES:
        raise ValueError("expected exactly the three named position GameTests")
    for case in cases:
        if any(case.find(tag) is not None for tag in ("failure", "error", "skipped")):
            raise ValueError(f"GameTest did not pass: {case.get('name')}")
    verify_jar(project)
    jar_path = project / "build/libs/bedrock-port-generated-1.0.0.jar"
    expected = {_RESO + "structure/layout.nbt"} | {
        _RESO + f"worldgen/feature/{name}.json" for name in ("grass", "deadbush", "diamond_block")}
    with ZipFile(jar_path) as jar:
        names = jar.namelist()
        if any(name.startswith("bedrockport/oracle/") for name in names):
            raise ValueError("production JAR contains the native oracle")
        if sorted(name for name in names if name.startswith(_RESO) and not name.endswith("/")) != sorted(expected):
            raise ValueError("production JAR does not contain the exact fixture resources")
        for name in expected:
            if jar.read(name) != (project / "src/generated/main/resources" / name).read_bytes():
                raise ValueError(f"production JAR does not match generated resource: {name}")
    for name in sorted(_CASES):
        print(f"PASS {name}")
    print(f"Production JAR SHA-256: {sha256(jar_path.read_bytes()).hexdigest()}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("build").add_argument("output", type=Path)
    overlay = commands.add_parser("prepare")
    overlay.add_argument("project", type=Path)
    overlay.add_argument("destination", type=Path)
    overlay.add_argument("rotation", type=int, choices=(0, 90))
    commands.add_parser("check").add_argument("project", type=Path)
    args = parser.parse_args()
    if args.command == "build":
        build(args.output, ender_chest=True)
    elif args.command == "prepare":
        prepare(args.project, args.destination, args.rotation)
    else:
        check(args.project)


if __name__ == "__main__":
    main()
