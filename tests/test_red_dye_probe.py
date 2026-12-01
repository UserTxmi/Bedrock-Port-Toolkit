import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile


class RedDyeProbeTests(unittest.TestCase):
    def run_module(self, module, *args):
        run = subprocess.run([sys.executable, "-B", "-m", module, *map(str, args)],
                             text=True, encoding="utf-8", capture_output=True)
        self.assertEqual((run.returncode, run.stderr), (0, ""), run.stderr)
        return run.stdout

    def test_probe_uses_authored_input_and_keeps_overlay_outside_project(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            pack, project, overlay = (root / path for path in ("probe.mcpack", "project", "overlay"))
            self.assertEqual(self.run_module("tests.red_dye_probe", "build", pack), "")
            before = pack.read_bytes()
            with ZipFile(pack) as source:
                self.assertEqual(set(source.namelist()), {"manifest.json", "recipes/modern.json",
                                 "recipes/legacy.json", "recipes/black.json", "recipes/invalid_metadata.json"})
                legacy = json.loads(source.read("recipes/legacy.json"))["minecraft:recipe_shapeless"]
                self.assertEqual(legacy["result"], {"item": "minecraft:dye", "data": 1, "count": 2})
                invalid = json.loads(source.read("recipes/invalid_metadata.json"))["minecraft:recipe_shapeless"]
                self.assertIs(invalid["result"]["data"], True)
            report = json.loads(self.run_module("bedrock_port", "convert", pack, project))
            self.assertEqual(report["counts"], {"planned": 3, "emitted": 3, "unsupported": 1})
            invalid = next(row for row in report["inventory"]["entries"]
                           if row["id"] == "red_dye_probe:invalid_metadata")
            self.assertEqual(invalid["reason"], "unsupported result fields: data")
            resource = project / "src/generated/main/resources/data/red_dye_probe/recipe"
            self.assertEqual(sorted(p.name for p in resource.glob("*.json")), ["black.json", "legacy.json", "modern.json"])

            def snapshot():
                return {p.relative_to(project): p.read_bytes() for p in project.rglob("*") if p.is_file()}

            original = snapshot()
            self.assertEqual(self.run_module("tests.red_dye_probe", "prepare", project, overlay), "")
            self.assertEqual(snapshot(), original)
            self.assertEqual(pack.read_bytes(), before)
            instances = overlay / "resources/data/bedrock_port_gametest/test_instance/red_dye_oracle"
            self.assertEqual({json.loads(p.read_bytes())["function"] for p in instances.glob("*.json")}, {
                "bedrock_port_gametest:red_dye_oracle/modern_result",
                "bedrock_port_gametest:red_dye_oracle/legacy_count",
                "bedrock_port_gametest:red_dye_oracle/black_control",
                "bedrock_port_gametest:red_dye_oracle/nonmatching_input",
                "bedrock_port_gametest:red_dye_oracle/invalid_metadata_absent",
            })
