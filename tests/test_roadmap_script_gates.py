"""A supported script branch does not opt the whole add-on into conversion."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


_SOURCE = Path(__file__).parent / "callback_probe_assets/fixture"
_ITEM = "callback_probe:moon_biscuit"
_COMPONENT = "callback_probe:after_biscuit"
_MODEL = "src/generated/main/resources/assets/callback_probe/items/moon_biscuit.json"


class ScriptModeContractTests(unittest.TestCase):
    def cli(self, command, *args):
        completed = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", command,
                                    str(_SOURCE), *map(str, args)], check=True, capture_output=True)
        self.assertEqual(completed.stderr, b"")
        return json.loads(completed.stdout)

    def test_same_binding_emits_in_both_routes_without_claiming_scripts_or_runtime(self):
        recognized = self.cli("analyze-scripts")
        pack, = recognized["packs"]
        pattern, = pack["patterns"]
        selected, = pattern["selectors"]
        self.assertEqual((pattern["component_id"], selected["item"], selected["status"]),
                         (_COMPONENT, _ITEM, "eligible"))
        self.assertEqual(recognized["metrics"]["mechanics_emitted"], 0)
        self.assertEqual(recognized["metrics"]["behaviors_verified_in_game"], 0)

        with TemporaryDirectory() as directory:
            project = Path(directory) / "whole-addon"
            converted = self.cli("convert", project)
            item, = [entry for entry in converted["inventory"]["entries"] if entry["id"] == _ITEM]
            self.assertEqual((item["status"], item["compatibility"], item["data"]["runtime_validation"]),
                             ("planned", "manual", "not_run"))
            self.assertEqual([(row["type"], row["id"]) for row in converted["emitted"]], [("item", _ITEM)])
            scripts = [row for row in converted["inventory"]["entries"] if row["type"] == "scripts"]
            self.assertEqual([row["status"] for row in scripts], ["unsupported"] * 3)
            self.assertEqual(converted["inventory"]["packs"][0]["whole_pack"]["status"], "blocked")
            self.assertTrue((project / _MODEL).is_file())

            mechanic = Path(directory) / "selected-branch"
            generated = self.cli("generate-mechanic", mechanic, "--item", _ITEM, "--component", _COMPONENT)
            self.assertEqual((generated["status"], generated["generated_item"], generated["runtime_validation"]),
                             ("complete", _ITEM, "not_run"))
            self.assertEqual(generated["input"]["binding"], selected)
            source_paths = {"manifest": "manifest.json", "item": selected["path"], "script": pattern["path"]}
            for label, relative in source_paths.items():
                with self.subTest(source=label):
                    self.assertEqual(generated["input"][f"{label}_sha256"],
                                     sha256((_SOURCE / relative).read_bytes()).hexdigest())
            self.assertEqual(generated["metrics"]["mechanics_emitted"], 1)
            self.assertEqual(generated["metrics"]["behaviors_verified_in_game"], 0)
            self.assertEqual(json.loads((mechanic / "mechanic-report.json").read_bytes()), generated)
            self.assertTrue((mechanic / _MODEL).is_file())
            self.assertFalse((project / "mechanic-report.json").exists())
