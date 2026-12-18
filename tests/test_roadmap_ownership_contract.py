"""A manual resource for a recognized ID is not part of a refreshed conversion."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tests.fixtures import build


class OwnershipReportContractTests(unittest.TestCase):
    def cli(self, *args):
        result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", *map(str, args)],
                                capture_output=True, check=True)
        self.assertEqual(result.stderr, b"")
        return json.loads(result.stdout)

    def test_refresh_replaces_owned_content_without_claiming_same_id_manual_resource(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            addon, _ = build(root)
            project = root / "fabric"
            relative = "assets/claylab/items/chip.json"
            manual = f"src/main/resources/{relative}"
            old = f"src/generated/main/resources/{relative}"
            new = "src/generated/main/resources/assets/claylab/items/fresh_chip.json"
            ledger = project / ".bedrock-port-generated.json"
            initial = self.cli("convert", addon, project)
            self.assertIn("claylab:chip", {row["id"] for row in initial["emitted"]})
            self.assertIn(old, json.loads(ledger.read_bytes())["files"])

            manual_bytes = b'{"model":{"type":"minecraft:model","model":"minecraft:item/stick"}}\r\n'
            (project / manual).parent.mkdir(parents=True)
            (project / manual).write_bytes(manual_bytes)

            source = addon / "Logic/items/minerals/chip.json"
            document = json.loads(source.read_bytes())
            fresh = deepcopy(document)
            fresh["minecraft:item"]["description"]["identifier"] = "claylab:fresh_chip"
            source.with_name("fresh_chip.json").write_text(json.dumps(fresh), encoding="utf-8")
            document["minecraft:item"]["components"]["minecraft:glint"] = {"value": True}
            source.write_text(json.dumps(document), encoding="utf-8")

            converted = self.cli("convert", addon, project)
            self.assertEqual(converted["inventory"], self.cli("inspect", addon))
            self.assertEqual({row["id"] for row in converted["emitted"]}, {"claylab:tile", "claylab:fresh_chip"})

            inventory = self.cli("inspect", addon, "--unified", "--details", "--family", "item")
            nodes = {row["id"]: row for row in inventory["nodes"]}
            self.assertEqual((nodes["claylab:chip"]["status"], nodes["claylab:chip"]["emission"]),
                             ("manual", "not_planned"))
            self.assertEqual(nodes["claylab:fresh_chip"]["emission"], "planned")

            self.assertFalse((project / old).exists())
            self.assertEqual((project / manual).read_bytes(), manual_bytes)
            files = json.loads(ledger.read_bytes())["files"]
            self.assertNotIn(old, files)
            self.assertNotIn(manual, files)
            self.assertEqual(files[new], sha256((project / new).read_bytes()).hexdigest())

            observations = self.cli("compare-project", addon, project, "--details", "--family", "item")
            for row in observations["observations"]:
                path = {"claylab:chip": manual, "claylab:fresh_chip": new}[row["id"]]
                with self.subTest(item=row["id"]):
                    self.assertEqual((row["status"], row["confidence"], row["verification"]),
                                     ("present_resource", "path_only", "not_run"))
                    self.assertEqual(row["source_status"], nodes[row["id"]]["status"])
                    self.assertEqual(row["evidence"], [{"kind": "resource_path", "path": path}])
