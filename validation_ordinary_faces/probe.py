"""Offline contracts for the isolated Minecraft Java 26.3 six-face observation."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
from struct import unpack
import xml.etree.ElementTree as ET
from zipfile import ZipFile
from zlib import crc32, decompress

from tests.faced_cube_fixture import build

BLOCK = "claylab:tile"
MOD = "bedrock_port_gametest:"
FACES = {"down": "22de51", "up": "ec393b", "north": "2c47d2", "south": "e1c23a",
         "west": "16dadc", "east": "de36d9"}
ASSETS = Path("assets/claylab")
ART = Path("Art/Nested/textures/art")
TEXTURES = ASSETS / "textures/block/bedrock_port_faces/tile"
SLOT = "claylab:block/bedrock_port_faces/tile/"
GENERATED = Path("src/generated")
PRODUCTION = GENERATED / "main/resources"
TEST_RESOURCE = GENERATED / "gametest/resources"
OVERLAY_TEST = "six_faces/survival_full_cube"
CASES = ("block/claylab/tile", "item/claylab/chip", "item/claylab/tile",
         "recipe_shaped/claylab/tile_recipe", OVERLAY_TEST)
REPORT = (("block", BLOCK), ("item", "claylab:chip"), ("item", BLOCK), ("recipe_shaped", "claylab:tile_recipe"))
LIMIT = "Six opaque face bindings on a full cube; Java particles use the up texture. Bedrock UV, effects, and in-hand parity are not verified."
RESOURCE_LIMIT = 1 << 20


def need(ok, why):
    if not ok:
        raise ValueError(why)


def json_load(path):
    def strict(pairs):
        result = dict(pairs)
        need(len(result) == len(pairs), "duplicate JSON keys")
        return result
    return json.loads(path.read_bytes(), object_pairs_hook=strict)


def png_pixels(data, rgb):
    need(len(data) < 512 and data[:8] == b"\x89PNG\r\n\x1a\n", "wrong PNG envelope")
    at = 8
    chunks = []
    while at < len(data):
        size = unpack(">I", data[at:at+4])[0]
        kind, body = data[at+4:at+8], data[at+8:at+8+size]
        need(crc32(kind + body) == unpack(">I", data[at+8+size:at+12+size])[0], "wrong PNG CRC")
        chunks.append((kind, body))
        at += 12 + size
    need([k for k, _ in chunks] == [b"IHDR", b"IDAT", b"IEND"], "unexpected authored PNG chunks")
    need(unpack(">IIBBBBB", chunks[0][1]) == (16, 16, 8, 2, 0, 0, 0), "wrong authored PNG format")
    need(decompress(chunks[1][1]) == (b"\x00" + bytes.fromhex(rgb) * 16) * 16 and not chunks[2][1],
         "authored face pixels not exclusively the exact marker color")


def preflight(source, project, report):
    report = json_load(report)
    need(report["counts"] == {"emitted": 4, "planned": 4, "unsupported": 0}, "wrong ordinary report counts")
    need(tuple((row["type"], row["id"]) for row in report["emitted"]) == REPORT, "wrong original IDs")
    row, = [r for r in report["inventory"]["entries"] if (r["type"], r["id"]) == ("block", BLOCK)]
    need(row["status"] == "planned" and row["compatibility"] == "manual" and row["limitations"] == [LIMIT]
         and row["data"]["runtime_validation"] == "not_run"
         and row["data"]["cube_face_textures"] == {s: f"textures/art/wall_tile_{s}.png" for s in FACES},
         "wrong face bindings or overclaimed report")
    original = json_load(source / "Logic/blocks/tile.json")["minecraft:block"]
    need(original["description"]["identifier"] == BLOCK and
         original["components"]["minecraft:material_instances"] ==
         {s: {"texture": f"wall_tile_{s}", "render_method": "opaque"} for s in FACES},
         "original directional mappings changed")
    resources = project / PRODUCTION
    need(json_load(resources / ASSETS / "models/block/tile.json") == {
        "parent": "minecraft:block/cube", "textures": {"particle": "#up", **{s: SLOT+s for s in FACES}}},
         "block model does not bind exactly six original directions and up particle")
    need(json_load(resources / ASSETS / "blockstates/tile.json") ==
         {"variants": {"": {"model": "claylab:block/tile"}}}, "wrong ordinary original blockstate")
    need({p.name for p in (resources / TEXTURES).iterdir()} == {s+".png" for s in FACES}, "extra sprite siblings")
    for side, rgb in FACES.items():
        original = (source / ART / f"wall_tile_{side}.png").read_bytes()
        png_pixels(original, rgb)
        need((resources / TEXTURES / f"{side}.png").read_bytes() == original, "altered packaged face bytes")
    manifest = json_load(resources / "fabric.mod.json")
    need(manifest["entrypoints"] == {"main": ["bedrockport.generated.GeneratedMod"]}
         and manifest["id"] == "bedrock_port_generated" and manifest["depends"]["minecraft"] == "26.3",
         "not a normal Java 26.3 generated mod")
    java = (project / GENERATED / "main/java/bedrockport/generated/GeneratedMod.java").read_text()
    need(java.count('registerBlock("claylab", "tile", 8);') == 1
         and 'registerItem("claylab", "tile"' not in java, "duplicate or missing paired BlockItem registration")
    need(json_load(resources / ASSETS / "items/tile.json")["model"]["model"] == "claylab:item/tile",
         "separate original BlockItem icon missing")
    need(not any("probe" in p.name.casefold() or "preview" in p.name.casefold()
                 for p in (project / GENERATED / "main").rglob("*")), "native overlay or specialist code leaked")


def overlay(project, assets, out):
    original = project / TEST_RESOURCE
    need(original.is_dir() and not out.exists(), "test overlay output or input wrong")
    original_tests = {p.relative_to(original / "data/bedrock_port_gametest/test_instance").with_suffix("").as_posix()
                      for p in (original / "data/bedrock_port_gametest/test_instance").rglob("*.json")}
    need(original_tests == set(CASES[:-1]), "not the four ordinary generated cases")
    shutil.copytree(original, out)
    meta = out / "fabric.mod.json"
    doc = json_load(meta)
    need(doc["id"] == MOD[:-1] and doc["environment"] == "server" and
         doc["entrypoints"] == {"main": ["bedrockport.gametest.GeneratedGameTests"]},
         "unexpected generated GameTest metadata")
    doc["entrypoints"]["main"].append("bedrockport.faces.CubePlacement")
    meta.write_text(json.dumps(doc, indent=2) + "\n")
    path = out / ("data/bedrock_port_gametest/test_instance/" + OVERLAY_TEST + ".json")
    path.parent.mkdir()
    shutil.copyfile(assets / "survival_full_cube.json", path)
    for p in original.rglob("*"):
        if p.is_file() and p.name != "fabric.mod.json":
            need(p.read_bytes() == (out / p.relative_to(original)).read_bytes(), "replaced generated test resource")


def check_jar(project, jar):
    with ZipFile(jar) as zipped:
        names = zipped.namelist()
        need(len(names) == len(set(names)), "duplicate JAR resource")
        root = project / PRODUCTION
        for p in root.rglob("*"):
            if p.is_file():
                relative = p.relative_to(root).as_posix()
                need(zipped.read(relative) == p.read_bytes(), "packaged production resource bytes changed")
        need("bedrockport/generated/GeneratedMod.class" in names and not any(
            p.startswith(("bedrockport/faces/", "bedrockport/gametest/")) for p in names),
             "ordinary JAR missing production class or carrying test overlay")
    return sha256(jar.read_bytes()).hexdigest()


def xml_result(path):
    raw = path.read_bytes()
    need(0 < len(raw) < RESOURCE_LIMIT and b"<!DOCTYPE" not in raw.upper(), "wrong native XML envelope")
    root = ET.fromstring(raw)
    rows = root.findall("./testsuite/testcase")
    need(root.tag == "testsuite" and rows == list(root.iter("testcase"))
         and sorted(row.get("name", "") for row in rows) == sorted(MOD+c for c in CASES),
         "missing, duplicated, extra or misnamed native GameTest")
    need(not any(node.tag in {"failure", "error", "skipped", "disabled"} or
                 any(k in node.attrib and node.get(k) != "0" for k in ("failures", "errors", "skipped", "disabled"))
                 for node in root.iter()), "native GameTest failed, skipped or disabled")


def rectilinear_receipt(path):
    expected = ["schema=1", "mode=client-baked-atlas-rgb", "block=claylab:tile",
                *[f"{side}={SLOT}{side},{rgb}" for side, rgb in FACES.items()], f"particle={SLOT}up,{FACES['up']}"]
    need(path.read_bytes() == ("\n".join(expected) + "\n").encode("ascii"),
         "missing or incorrect native directional model/atlas/particle observations")


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="action", required=True)
    for action, fields in {"build": ("source",), "preflight": ("source", "project", "report"),
                           "overlay": ("project", "assets", "out"), "verify-server": ("xml",),
                           "result": ("project", "jar", "xml", "receipt")}.items():
        p = sub.add_parser(action)
        for f in fields:
            p.add_argument(f, type=Path)
    a = parser.parse_args()
    if a.action == "build":
        need(not a.source.exists(), "reuse of authored input directory")
        build(a.source, paired=True)
    elif a.action == "preflight":
        preflight(a.source, a.project, a.report)
    elif a.action == "overlay":
        overlay(a.project, a.assets, a.out)
    elif a.action == "verify-server":
        xml_result(a.xml)
    else:
        xml_result(a.xml)
        rectilinear_receipt(a.receipt)
        print(json.dumps({"ordinary_six_face_java_server": "verified", "server_cases": len(CASES),
                          "ordinary_six_face_client_bake": "verified", "faces": FACES,
                          "particle": "up", "framebuffer": "not_measured",
                          "runtime": "Minecraft Java 26.3", "block": BLOCK,
                          "ordinary_jar_sha256": check_jar(a.project, a.jar)}, sort_keys=True))


if __name__ == "__main__":
    main()
