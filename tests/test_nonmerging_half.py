import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from bedrock_port.generator import convert_addon
from bedrock_port.planner import plan_addon
from tests.advanced_fixture import build
from tests.test_convert import snapshot

ASSETS = Path(__file__).parent / "half_piece_assets"
ID = "enamelworks:nonmerging_half"


def fixture(parent):
    root = build(parent)
    block = root / "Logic/blocks/nonmerging_half.json"
    mesh = root / "Art/models/blocks/nonmerging_half.geo.json"
    mesh.parent.mkdir(parents=True)
    block.write_bytes((ASSETS / "block.json").read_bytes())
    mesh.write_bytes((ASSETS / "geometry.json").read_bytes())
    return root, block, mesh


class NonMergingHalfTests(unittest.TestCase):
    def test_convert_dry_half(self):
        with tempfile.TemporaryDirectory() as d:
            parent = Path(d)
            root, _, _ = fixture(parent)
            out = parent / "java"
            proc = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", "convert", str(root), str(out)],
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn(ID, [e["id"] for e in json.loads(proc.stdout)["emitted"]])
            bs, = out.rglob("blockstates/nonmerging_half.json")
            self.assertEqual(set(json.loads(bs.read_text())["variants"]), {"half=bottom", "half=top"})
            self.assertFalse(list(out.rglob("nonmerging_half_double.json")))
            self.assertEqual(len(list(out.rglob("NonMergingHalfBlock.java"))), 1)
            self.assertEqual(len(list(out.rglob("block_half_piece/enamelworks/nonmerging_half.json"))), 1)
            gt, = out.rglob("GeneratedGameTests.java")
            self.assertIn('checkHalfPiece(test, "enamelworks:nonmerging_half"', gt.read_text())

    def test_manual_half_helper_collision_is_atomic(self):
        cases = ("bedrockport/generated/NonMergingHalfBlock.java",
                 "BEDROCKPORT/GENERATED/nonmerginghalfblock.JAVA")
        for relative in cases:
            for update in (False, True):
                with self.subTest(relative=relative, update=update), tempfile.TemporaryDirectory() as d:
                    parent = Path(d)
                    root, _, _ = fixture(parent / "candidate")
                    out = parent / "java"
                    if update:
                        initial = build(parent / "initial")
                        convert_addon(plan_addon(initial), initial, out)
                    manual = out / "src/main/java" / relative
                    manual.parent.mkdir(parents=True, exist_ok=True)
                    manual.write_text("package bedrockport.generated; public final class NonMergingHalfBlock {}\n")
                    before = snapshot(out)
                    before_paths = sorted(out.rglob("*"))
                    proc = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", "convert", str(root), str(out)],
                                          capture_output=True, text=True)
                    self.assertNotEqual(proc.returncode, 0, "convert accepted an occupied manual class path")
                    self.assertIn("conflicting generated helper:", proc.stderr)
                    self.assertIn(f"src/main/java/{relative}", proc.stderr)
                    self.assertEqual(snapshot(out), before)
                    self.assertEqual(sorted(out.rglob("*")), before_paths)

    def test_unsafe_near_misses_do_not_emit(self):
        def inside(b):
            return b["minecraft:block"]
        def c(b):
            return inside(b)["components"]
        for name, mutate in {
            "waterlogged": lambda b,g: c(b)["minecraft:liquid_detection"]["detection_rules"][0].update(can_contain_liquid=True),
            "no water evidence": lambda b,g: c(b).pop("minecraft:liquid_detection"),
            "wrong box": lambda b,g: c(b)["minecraft:collision_box"].update(size=[16,16,16]),
            "bool coordinate": lambda b,g: c(b)["minecraft:selection_box"].update(origin=[-8,False,-8]),
            "different mesh id": lambda b,g: c(b).update({"minecraft:geometry":"geometry.other"}),
            "custom script hook": lambda b,g: c(b).update({"mypack:combine":{}}),
            "extra state": lambda b,g: inside(b)["description"].update(states={"mypack:double":[False,True]}),
            "wrong condition": lambda b,g: inside(b)["permutations"][0].update(condition="true"),
            "wrong translation": lambda b,g: inside(b)["permutations"][0]["components"]["minecraft:transformation"].update(translation=[0,1,0]),
            "full mesh": lambda b,g: g["minecraft:geometry"][0]["bones"][0]["cubes"][0].update(size=[16,16,16]),
            "rotated mesh": lambda b,g: g["minecraft:geometry"][0]["bones"][0].update(rotation=[45,0,0]),
            "different uv": lambda b,g: g["minecraft:geometry"][0]["bones"][0]["cubes"][0]["uv"]["east"].update(uv=[2,0]),
        }.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as d:
                root, block, mesh = fixture(Path(d))
                b, g = [json.loads(p.read_text()) for p in (block,mesh)]
                mutate(b, g)
                block.write_text(json.dumps(b))
                mesh.write_text(json.dumps(g))
                plan = plan_addon(root)
                self.assertNotIn(ID, [e.id for e in plan.planned])

    def test_resource_resolution_and_materials_fail_closed(self):
        for edit in ("missing", "ambiguous", "override", "patterned", "alpha", "script"):
            with self.subTest(edit), tempfile.TemporaryDirectory() as d:
                root, _, mesh = fixture(Path(d))
                if edit == "missing":
                    mesh.unlink()
                elif edit == "ambiguous":
                    mesh.with_name("other.geo.json").write_bytes(mesh.read_bytes())
                elif edit == "override":
                    (root / "Art/blocks.json").write_text("{}")
                elif edit == "script":
                    manifest = root / "Logic/manifest.json"
                    doc = json.loads(manifest.read_text())
                    doc["modules"].append({"type":"script", "language":"javascript", "entry":"scripts/main.js",
                                           "uuid":"00000000-1000-4000-8000-000000000303","version":[1,0,0]})
                    manifest.write_text(json.dumps(doc))
                else:
                    from struct import pack
                    import zlib

                    def chunk(tag, body):
                        return pack(">I", len(body)) + tag + body + pack(">I", zlib.crc32(tag + body))
                    # Valid RGBA PNG, two pixels, either non-opaque or visibly nonuniform.
                    body = b"\0" + bytes([1, 2, 3, 245] * 2 if edit == "alpha" else [1, 2, 3, 255, 3, 2, 1, 255])
                    (root / "Art/textures/art/tile.png").write_bytes(b"\x89PNG\r\n\x1a\n" +
                        chunk(b"IHDR", pack(">IIBBBBB", 2, 1, 8, 6, 0, 0, 0)) +
                        chunk(b"IDAT", zlib.compress(body)) + chunk(b"IEND", b""))
                self.assertNotIn(ID, [e.id for e in plan_addon(root).planned])

    def test_removing_qualifying_rule_cleans_only_owned_helper(self):
        with tempfile.TemporaryDirectory() as d:
            parent = Path(d)
            root, block, _ = fixture(parent)
            out = parent / "java"
            convert_addon(plan_addon(root), root, out)
            helper, = out.rglob("NonMergingHalfBlock.java")
            preserved = out / "src/main/java/example/NonMergingHalfBlock.java"
            preserved.parent.mkdir(parents=True)
            preserved.write_text("// player-authored\n")
            doc = json.loads(block.read_text())
            del doc["minecraft:block"]["components"]["minecraft:liquid_detection"]
            block.write_text(json.dumps(doc))
            result = convert_addon(plan_addon(root), root, out)
            self.assertNotIn(ID, [row["id"] for row in result["emitted"]])
            self.assertFalse(helper.exists())
            self.assertEqual(preserved.read_text(), "// player-authored\n")

    def test_each_png_filter_is_supported_for_uniform_multicolor_channels(self):
        from struct import pack
        import zlib
        from bedrock_port.half_piece import uniform_opaque
        def chunk(tag, body):
            return pack(">I", len(body)) + tag + body + pack(">I", zlib.crc32(tag + body))
        def paeth(a, b, c):
            vals = (a,b,c)
            return min(vals, key=lambda t: abs(t - (a+b-c)))
        for channels, color in [(3,2),(4,6)]:
            for rotate in range(5):
                for patterned in (True, False):
                    pixel = [17, 150, 213, 255][:channels]
                    before = [0] * (channels * 4)
                    scan = bytearray()
                    for y in range(5):
                        row = pixel * 4
                        if y == 4 and patterned:
                            row[-channels] += 1
                        mode = (rotate + y) % 5
                        scan.append(mode)
                        for i,value in enumerate(row):
                            left = row[i-channels] if i >= channels else 0
                            corner = before[i-channels] if i >= channels else 0
                            up = before[i]
                            predictor = (0,left,up,(left+up)//2,paeth(left,up,corner))[mode]
                            scan.append((value - predictor) % 256)
                        before = row
                    data = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR",pack(">IIBBBBB",4,5,8,color,0,0,0)) +
                            chunk(b"IDAT",zlib.compress(scan)) + chunk(b"IEND",b""))
                    self.assertEqual(uniform_opaque(data), not patterned)
