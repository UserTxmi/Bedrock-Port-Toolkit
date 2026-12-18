"""Public convert composes a closed consumption binding, not the rest of a script pack."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from tests.fixtures import build as build_plain
from tests.mechanic_probe import build as build_star
from tests.test_convert import snapshot


ITEM = "mechanic_probe:star_cracker"
COMPONENT = "mechanic_probe:after_cracker"
ROOT = "src/generated/main"
CLASS = ROOT + "/java/bedrockport/generated/consumption/MechanicMod.java"
INIT = ROOT + "/java/bedrockport/generated/GeneratedMod.java"
MANIFEST = ROOT + "/resources/fabric.mod.json"
MODEL = ROOT + "/resources/assets/mechanic_probe/items/star_cracker.json"


class OrdinaryConsumptionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.addon = self.root / "addon"
        self.output = self.root / "converted"
        build_star(self.addon)

    def invoke(self, *args, ok=True):
        result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", *map(str, args)],
                                text=True, capture_output=True)
        if ok:
            self.assertEqual((result.returncode, result.stderr), (0, ""))
            return json.loads(result.stdout)
        self.assertNotEqual(result.returncode, 0)
        return result.stderr

    def test_normal_project_one_original_registration_and_closed_branch_only(self):
        report = self.invoke("convert", self.addon, self.output)
        rows = report["inventory"]["entries"]
        self.assertEqual(report["counts"], {"emitted": 1, "planned": 1, "unsupported": 1})
        item, = (r for r in rows if r["type"] == "item")
        self.assertEqual((item["id"], item["status"], item["compatibility"]), (ITEM, "planned", "manual"))
        self.assertEqual(item["data"]["runtime_validation"], "not_run")
        self.assertEqual(next(r for r in rows if r["type"] == "scripts")["status"], "unsupported")
        self.assertEqual(report["inventory"]["packs"][0]["whole_pack"]["status"], "blocked")
        self.assertEqual(report["emitted"][0]["id"], ITEM)
        manifest = json.loads((self.output / MANIFEST).read_text())
        self.assertEqual((manifest["id"], manifest["entrypoints"]["main"]),
                         ("bedrock_port_generated", ["bedrockport.generated.GeneratedMod"]))
        init = (self.output / INIT).read_text()
        self.assertEqual(init.count("new bedrockport.generated.consumption.MechanicMod().onInitialize();"), 1)
        self.assertNotIn('registerItem("mechanic_probe", "star_cracker"', init)
        self.assertTrue((self.output / MODEL).is_file())
        self.assertFalse((self.output / ".bedrock-port-entity-preview").exists())
        self.assertFalse((self.output / "mechanic-report.json").exists())
        standalone = self.root / "standalone"
        self.invoke("generate-mechanic", self.addon, standalone, "--item", ITEM, "--component", COMPONENT)
        expected, = standalone.rglob("MechanicMod.java")
        self.assertEqual(expected.read_text().splitlines()[1:], (self.output / CLASS).read_text().splitlines()[1:])
        first = snapshot(self.output)
        self.assertEqual(report, self.invoke("convert", self.addon, self.output))
        self.assertEqual(first, snapshot(self.output))

    def test_independent_content_survives_and_id_collision_never_duplicates(self):
        combo, _ = build_plain(self.root / "mixed")
        normal = self.root / "plain"
        baseline = self.invoke("convert", combo, normal)
        shutil.copytree(self.addon, combo / "meal")
        merged = self.invoke("convert", combo, self.output)
        self.assertEqual(merged["counts"]["emitted"], baseline["counts"]["emitted"] + 1)
        for file in ("build.gradle", "settings.gradle", MANIFEST):
            self.assertEqual((self.output / file).read_bytes(), (normal / file).read_bytes())
        self.assertIn("claylab", (self.output / INIT).read_text())
        self.assertTrue((self.output / CLASS).is_file())
        block_file = combo / "Logic/blocks/tile.json"
        body = json.loads(block_file.read_text())
        body["minecraft:block"]["description"]["identifier"] = ITEM
        block_file.write_text(json.dumps(body))
        self.invoke("convert", combo, self.output)
        self.assertFalse((self.output / CLASS).exists())
        self.assertNotIn("MechanicMod", (self.output / INIT).read_text())

    def test_missing_food_proof_retracts_owned_output_but_respects_edits(self):
        self.invoke("convert", self.addon, self.output)
        p = self.addon / "items/star_cracker.json"
        body = json.loads(p.read_text())
        del body["minecraft:item"]["components"]["minecraft:food"]["saturation_modifier"]
        p.write_text(json.dumps(body))
        file = self.output / CLASS
        content = file.read_bytes()
        file.write_bytes(content + b"// user edit\n")
        before = snapshot(self.output)
        self.invoke("convert", self.addon, self.output, ok=False)
        self.assertEqual(snapshot(self.output), before)
        file.write_bytes(content)
        report = self.invoke("convert", self.addon, self.output)
        self.assertFalse(file.exists())
        self.assertFalse((self.output / MODEL).exists())
        self.assertEqual(report["emitted"], [])

    def test_manual_helper_source_blocks_project_before_any_write(self):
        for case in ("bedrockport/generated/consumption/MechanicMod.java",
                     "BEDROCKPORT/GENERATED/consumption/mechanicmod.JAVA"):
            with self.subTest(path=case):
                out = self.root / case.split("/")[0]
                manual = out / "src/main/java" / case
                manual.parent.mkdir(parents=True)
                manual.write_text("// authored class, never replace")
                before = snapshot(out)
                self.assertIn("conflicting generated helper:", self.invoke("convert", self.addon, out, ok=False))
                self.assertEqual(snapshot(out), before)

    def test_complex_sources_stay_manual(self):
        for name in ("second_script", "duplicate_item", "pending_action", "wrong_api", "other_module"):
            with self.subTest(name=name):
                addon = self.root / name
                shutil.copytree(self.addon, addon)
                script = addon / "scripts/main.js"
                if name == "second_script":
                    (addon / "scripts/unrelated.js").write_text("// no assumed equivalence\n")
                elif name == "duplicate_item":
                    shutil.copy(addon / "items/star_cracker.json", addon / "items/duplicate.json")
                elif name == "pending_action":
                    script.write_text(script.read_text() + "\nunknown();\n")
                else:
                    manifest = addon / "manifest.json"
                    data = json.loads(manifest.read_text())
                    if name == "wrong_api":
                        data["dependencies"][0]["version"] = "1.17.0"
                    else:
                        data["dependencies"].append({"module_name": "@minecraft/server-ui", "version": "2.0.0"})
                    manifest.write_text(json.dumps(data))
                report = self.invoke("convert", addon, self.output)
                self.assertEqual(report["emitted"], [])
                self.assertFalse((self.output / CLASS).exists())
