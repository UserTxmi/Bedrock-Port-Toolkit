import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tests.advanced_fixture import build
from tests.test_convert import RESOURCES, snapshot


class PillarCollisionTests(unittest.TestCase):
    def test_pillar_and_horizontal_named_cube_convert_and_regenerate(self):
        with TemporaryDirectory() as scratch:
            root = Path(scratch)
            source = build(root)
            output = root / "fabric"
            blocks = source / "Logic/blocks"
            cube = json.loads((blocks / "tile.json").read_bytes())
            cube["minecraft:block"]["description"]["identifier"] = "enamelworks:spindle_horizontal"
            del cube["minecraft:block"]["components"]["minecraft:loot"]
            (blocks / "spindle_horizontal.json").write_text(json.dumps(cube), encoding="utf-8")

            def cli(command, *args):
                result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", command, str(source),
                                         *map(str, args)], text=True, encoding="utf-8", capture_output=True)
                self.assertEqual((result.returncode, result.stderr), (0, ""), result.stdout)
                report = json.loads(result.stdout)
                self.assertEqual(result.stdout, json.dumps(report, indent=2, sort_keys=True) + "\n")
                return report

            def convert(expected_blocks):
                inventory = cli("inspect")
                self.assertEqual({entry["id"] for entry in inventory["entries"]
                                  if entry["type"] == "block" and entry["compatibility"] == "automatic"},
                                 expected_blocks)
                report = cli("convert", output)
                self.assertEqual(report["inventory"], inventory)
                planned = sum(entry["status"] == "planned" for entry in inventory["entries"])
                self.assertEqual(report["counts"], {"planned": planned, "emitted": planned, "unsupported": 2})
                self.assertEqual([entry for entry in report["emitted"] if entry["type"] == "block"],
                                 [{"type": "block", "id": identifier} for identifier in sorted(expected_blocks)])
                return report

            expected_blocks = {"enamelworks:tile", "enamelworks:spindle", "enamelworks:spindle_horizontal"}
            report = convert(expected_blocks)
            assets = f"{RESOURCES}/assets/enamelworks"
            aux = f"{assets}/models/bedrock_port_pillar_horizontal/spindle.json"
            base = f"{assets}/models/block/spindle.json"
            cube_model = f"{assets}/models/block/spindle_horizontal.json"
            cube_state = f"{assets}/blockstates/spindle_horizontal.json"
            state = f"{assets}/blockstates/spindle.json"
            files = snapshot(output)
            self.assertEqual(json.loads(files[state]), {"variants": {
                "axis=x": {"model": "enamelworks:bedrock_port_pillar_horizontal/spindle", "x": 90, "y": 90},
                "axis=y": {"model": "enamelworks:block/spindle"},
                "axis=z": {"model": "enamelworks:bedrock_port_pillar_horizontal/spindle", "x": 90},
            }})
            self.assertEqual(json.loads(files[aux]), {"parent": "minecraft:block/cube_column_horizontal",
                "textures": {"side": "enamelworks:block/spindle", "end": "enamelworks:block/pillar_end/spindle"}})
            self.assertEqual(json.loads(files[cube_state]), {
                "variants": {"": {"model": "enamelworks:block/spindle_horizontal"}}})
            self.assertEqual(json.loads(files[cube_model]), {"parent": "minecraft:block/cube_all",
                "textures": {"all": "enamelworks:block/spindle_horizontal"}})

            manual = output / "src/main/resources/manual.txt"
            manual.write_bytes(b"manual\n")
            before = snapshot(output)
            self.assertEqual(convert(expected_blocks), report)
            self.assertEqual(snapshot(output), before)

            (blocks / "spindle.json").unlink()
            convert(expected_blocks - {"enamelworks:spindle"})
            after = snapshot(output)
            for stale in (aux, base, state):
                self.assertNotIn(stale, after)
            for preserved in (cube_model, cube_state, "src/main/resources/manual.txt"):
                self.assertEqual(after[preserved], before[preserved])
