import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tests.fixtures import build


class FidelityTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.directory, self.archive = build(self.root)
        self.output = self.root / "fabric"

    def cli(self, *args):
        result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", *map(str, args)],
                                text=True, encoding="utf-8", capture_output=True)
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stdout)
        report = json.loads(result.stdout)
        self.assertEqual(result.stdout, json.dumps(report, indent=2, sort_keys=True) + "\n")
        return report

    def test_menu_metadata_loss_is_reported_for_emitted_item_and_block(self):
        for kind, relative, category in (("item", "items/minerals/chip.json", "nature"),
                                         ("block", "blocks/tile.json", "none")):
            path = self.directory / "Logic" / relative
            definition = json.loads(path.read_bytes())
            definition[f"minecraft:{kind}"]["description"]["menu_category"] = {"category": category}
            path.write_text(json.dumps(definition), encoding="utf-8")

        inspection = self.cli("inspect", self.directory)
        conversion = self.cli("convert", self.directory, self.output)
        self.assertEqual(conversion["inventory"], inspection)
        self.assertEqual(conversion["counts"], {"planned": 3, "emitted": 3, "unsupported": 0})
        self.assertEqual(conversion["emitted"], [
            {"type": "block", "id": "claylab:tile"},
            {"type": "item", "id": "claylab:chip"},
            {"type": "recipe_shaped", "id": "claylab:tile_recipe"},
        ])
        entries = {entry["id"]: entry for entry in inspection["entries"]}
        for id_, category in (("claylab:chip", "nature"), ("claylab:tile", "none")):
            with self.subTest(id=id_):
                entry = entries[id_]
                self.assertEqual(entry["status"], "planned")
                self.assertEqual(entry["data"]["menu_category"], category)
                self.assertEqual(entry.get("limitations"), [
                    "Emission does not preserve description.menu_category (creative menu category, group, or visibility)."
                ])
        self.assertNotIn("limitations", entries["claylab:tile_recipe"])

    def test_unknown_components_are_not_emitted(self):
        inspection = self.cli("inspect", self.archive)
        conversion = self.cli("convert", self.archive, self.output)
        self.assertEqual(conversion["inventory"], inspection)
        self.assertEqual(conversion["counts"], {"planned": 3, "emitted": 3, "unsupported": 4})
        self.assertEqual({entry["id"] for entry in conversion["emitted"]},
                         {"pixelkiln:chip", "pixelkiln:tile", "pixelkiln:tile_recipe"})
        entries = {entry["id"]: entry for entry in inspection["entries"]}
        for id_, component, kind in (("bright", "minecraft:glint", "item"), ("marked", "tag:marked", "block")):
            with self.subTest(id=id_):
                entry = entries[f"pixelkiln:{id_}"]
                self.assertEqual(entry["status"], "unsupported")
                self.assertEqual(entry["reason"], f"unsupported components: {component}")
                self.assertNotIn("data", entry)
                self.assertFalse((self.output / f"src/generated/main/resources/assets/pixelkiln/models/{kind}"
                                  / f"{id_}.json").exists())
