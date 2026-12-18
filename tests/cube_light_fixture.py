"""Author an Enamel Works lighting fixture. Test overlays are disposable."""
import copy
import json
from pathlib import Path

from bedrock_port.gametest import GAMETEST_MOD_ID, GAMETEST_ROOT
from bedrock_port.structure_codec import JavaState, encode_java_structure
from tests.advanced_fixture import build as build_enamel

LIGHT = "minecraft:light_emission"
GATE = "cube_light/emission"
TILE = "enamelworks:tile"


def build(directory):
    root = build_enamel(directory)
    path = root / "Logic/blocks/tile.json"
    document = json.loads(path.read_bytes())
    document["minecraft:block"]["components"][LIGHT] = 7
    path.write_text(json.dumps(document), encoding="utf-8")
    for name, level in (("dark_control", 0), ("high_light", 15)):
        variant = copy.deepcopy(document)
        block = variant["minecraft:block"]
        block["description"]["identifier"] = f"enamelworks:{name}"
        del block["components"]["minecraft:loot"]
        block["components"][LIGHT] = level
        path.with_name(f"{name}.json").write_text(json.dumps(variant), encoding="utf-8")
    return root


def attach_gate(project):
    """Add only to an already-converted, disposable GameTest source set."""
    gametests = project / GAMETEST_ROOT
    java = gametests / "java/bedrockport/gametest"
    data = gametests / f"resources/data/{GAMETEST_MOD_ID}"
    generated = java / "GeneratedGameTests.java"
    source = generated.read_text(encoding="utf-8")
    anchor = "    public void onInitialize() {\n"
    blocks = ("tile", "dark_control", "high_light")
    if source.count(anchor) != 1 or GATE in source or any(
        f'register("block/enamelworks/{name}",' not in source for name in blocks
    ):
        raise ValueError("Expected a fresh ordinary conversion of the lighting fixture")
    if not (project / ".bedrock-port-generated.json").is_file():
        raise ValueError("Missing generated ownership ledger")
    arena = "cube_light_arena"
    files = {
        java / "CubeLightGameTest.java": (Path(__file__).parent / "cube_light_assets/CubeLightGameTest.java").read_bytes(),
        data / f"test_instance/{GATE}.json": json.dumps({
            "type": "minecraft:function", "function": f"{GAMETEST_MOD_ID}:{GATE}",
            "environment": "minecraft:default", "structure": f"{GAMETEST_MOD_ID}:{arena}",
            "max_ticks": 200,
        }, indent=2, sort_keys=True).encode() + b"\n",
        data / f"structure/{arena}.nbt": encode_java_structure(
            (16, 8, 16), [JavaState("minecraft:stone")], [((8, 0, 8), 0)]),
    }
    if any(path.exists() or path.is_symlink() for path in files):
        raise ValueError("Refusing to replace existing test resources")
    for path, content in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    generated.write_text(source.replace(anchor, anchor + (
        f'        register("{GATE}", CubeLightGameTest::run);\n')), encoding="utf-8")
