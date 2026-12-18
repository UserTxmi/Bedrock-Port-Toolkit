"""A loot table belongs to the full block ID, not its filename or local name."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tests.fixtures import build


class LootOwnershipContractTests(unittest.TestCase):
    def cli(self, *args):
        run = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", *map(str, args)],
                             capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout)

    def test_namespaces_separate_custom_loot_from_same_named_self_drop(self):
        with TemporaryDirectory() as tmp:
            addon, _ = build(tmp)
            logic = addon / "Logic"
            table = "loot_tables/authored/drop.json"
            block = json.loads((logic / "blocks/tile.json").read_bytes())
            block["minecraft:block"]["description"]["identifier"] = "other-pack:tile"
            block["minecraft:block"]["components"]["minecraft:loot"] = table
            (logic / "blocks/second.json").write_text(json.dumps(block), encoding="utf-8")
            (logic / table).parent.mkdir(parents=True)
            (logic / table).write_text(json.dumps({"pools": [{"rolls": 1, "entries": [
                {"type": "item", "name": "claylab:chip"}]}]}), encoding="utf-8")

            inventory = self.cli("inspect", addon, "--unified", "--details")
            blocks = {n["id"]: n["key"] for n in inventory["nodes"] if n["kind"] == "block"}
            loot, = [n for n in inventory["nodes"] if n["kind"] == "loot_table" and n["path"] == table]
            custom_path = "data/other-pack/loot_table/blocks/tile.json"
            default_path = "data/claylab/loot_table/blocks/tile.json"
            self.assertEqual(loot["id"], "other-pack:blocks/tile")
            self.assertEqual(loot["resource_locations"], [custom_path])
            self.assertEqual(loot["resource_owners"], {custom_path: blocks["other-pack:tile"]})

            out = Path(tmp) / "fabric"
            self.cli("convert", addon, out)
            resources = out / "src/generated/main/resources"
            files = {p.relative_to(resources).as_posix() for p in resources.glob("data/*/loot_table/**/*.json")}
            self.assertEqual(files, {custom_path, default_path})
            for path, drop in ((custom_path, "claylab:chip"), (default_path, "claylab:tile")):
                with self.subTest(path=path):
                    payload = json.loads((resources / path).read_bytes())
                    self.assertEqual(payload["pools"][0]["entries"], [{"type": "minecraft:item", "name": drop}])
