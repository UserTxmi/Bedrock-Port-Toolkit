"""Two closed script packs in one ordinary project, with safe retraction."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

from tests.behavior_probe import build as build_hinge
from tests.callback_probe import _ASSETS
from tests.test_convert import snapshot
from tests.test_convert_consumption import build_star
from tests.test_convert_linked_consumption import HELPER, INIT, MANIFEST, SRC


STAR = "mechanic_probe:star_cracker"
MOON = "callback_probe:moon_biscuit"
HINGE = "behavior_probe:hinge"
STAR_ASSET = SRC + "resources/assets/mechanic_probe/items/star_cracker.json"
MOON_ASSET = SRC + "resources/assets/callback_probe/items/moon_biscuit.json"


class ConsumptionPairTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.bundle = self.root / "bundle"
        self.star = self.bundle / "Star"
        self.moon = self.bundle / "Moon"
        build_star(self.star)
        shutil.copytree(_ASSETS / "fixture", self.moon)
        build_hinge(self.bundle / "Hinge")
        self.output = self.root / "converted"

    def convert(self, addon=None, ok=True):
        p = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", "convert",
                            str(addon or self.bundle), str(self.output)], capture_output=True, text=True)
        if ok:
            self.assertEqual((p.returncode, p.stderr), (0, ""))
            return json.loads(p.stdout)
        self.assertNotEqual(p.returncode, 0)
        return p.stderr

    def assert_ids(self, report, expected):
        self.assertEqual([entry["id"] for entry in report["emitted"]], sorted(expected))

    def _archive(self, reverse=False):
        archive = self.root / f"order-{reverse}.mcaddon"
        with ZipFile(archive, "w") as zip:
            for path in sorted(self.bundle.rglob("*"), reverse=reverse):
                if path.is_file():
                    zip.write(path, path.relative_to(self.bundle))
        return archive

    def test_archive_composes_both_exact_foods_and_hinge_deterministically(self):
        report = self.convert(self._archive())
        self.assert_ids(report, [HINGE, MOON, STAR])
        self.assertEqual(report["counts"], {"emitted": 3, "planned": 3, "unsupported": 7})
        entries = report["inventory"]["entries"]
        foods = [row for row in entries if row["type"] == "item"]
        self.assertEqual({(row["id"], row["source"], row["status"], row["compatibility"]) for row in foods}, {
            (MOON, "Moon/items/moon_biscuit.json", "planned", "manual"),
            (STAR, "Star/items/star_cracker.json", "planned", "manual"),
        })
        self.assertEqual({row["data"]["runtime_validation"] for row in foods}, {"not_run"})
        self.assertEqual({row["source"] for row in entries if row["type"] == "scripts"
                          and row["status"] == "unsupported"},
                         {"Star/scripts/main.js", "Moon/scripts/main.js",
                          "Moon/scripts/bootstrap.js", "Moon/scripts/consumption.js"})
        manifest = json.loads((self.output / MANIFEST).read_bytes())
        self.assertEqual(manifest["entrypoints"], {"main": ["bedrockport.generated.GeneratedMod"],
                                                  "client": ["bedrockport.generated.singlemob.PreviewClient"]})
        init = (self.output / INIT).read_text()
        self.assertEqual(init.count("new bedrockport.generated.consumption.MechanicMod().onInitialize();"), 1)
        self.assertIn("new bedrockport.generated.singlemob.PreviewMod().onInitialize();", init)
        helper = (self.output / HELPER).read_text()
        self.assertEqual(helper.count("class MechanicMod"), 1)
        self.assertEqual(helper.count("Registry.register(BuiltInRegistries.ITEM,"), 2)
        _, moon, star = helper.split("    private static void ")
        self.assertIn('"callback_probe", "moon_biscuit"', moon)
        self.assertIn("MobEffects.SPEED, 149, 2", moon)
        self.assertNotIn("MobEffects.NIGHT_VISION", moon)
        self.assertIn('"mechanic_probe", "star_cracker"', star)
        self.assertIn("MobEffects.NIGHT_VISION, 137, 1", star)
        self.assertNotIn("MobEffects.SPEED", star)
        for path in (MOON_ASSET, STAR_ASSET):
            self.assertTrue((self.output / path).is_file())
        first = snapshot(self.output)
        self.assertFalse(any(path.endswith(".js") for path in first))
        self.assertEqual(self.convert(self._archive(reverse=True)), report)
        self.assertEqual(snapshot(self.output), first)

    def test_pair_fails_closed_without_losing_hinge(self):
        def replaced(path, original, new):
            path.write_text(path.read_text().replace(original, new))

        original = self.root / "original"
        shutil.copytree(self.bundle, original)
        for case in ("cycle", "extra-script", "unknown-effect", "duplicate-id", "duplicate-component",
                     "incoming-component-use", "third-script-pack", "same-shape", "dependency"):
            with self.subTest(case=case):
                shutil.rmtree(self.bundle)
                shutil.copytree(original, self.bundle)
                if case == "cycle":
                    (self.moon / "scripts/bootstrap.js").write_text('import "./main.js";')
                elif case == "extra-script":
                    (self.moon / "scripts/unreachable.js").write_text("// unreachable")
                elif case == "unknown-effect":
                    replaced(self.star / "scripts/main.js", "night_vision", "unknown_custom_effect")
                elif case == "duplicate-id":
                    replaced(self.moon / "items/moon_biscuit.json", MOON, STAR)
                elif case == "duplicate-component":
                    for file in ("scripts/consumption.js", "items/moon_biscuit.json"):
                        replaced(self.moon / file, "callback_probe:after_biscuit", "mechanic_probe:after_cracker")
                elif case == "incoming-component-use":
                    bp = self.bundle / "Hinge/bp"
                    (bp / "items").mkdir()
                    text = (self.star / "items/star_cracker.json").read_text()
                    (bp / "items/copied.json").write_text(text.replace(STAR, "mechanic_probe:another_food"))
                elif case == "third-script-pack":
                    third = self.bundle / "Third"
                    shutil.copytree(self.star, third)
                    path = third / "manifest.json"
                    data = json.loads(path.read_bytes())
                    data["header"]["uuid"] = "56d68339-12b1-4c95-bc6f-969d46eda828"
                    path.write_text(json.dumps(data))
                    replaced(third / "items/star_cracker.json", STAR, "mechanic_probe:other_star")
                    for file in ("scripts/main.js", "items/star_cracker.json"):
                        replaced(third / file, "mechanic_probe:after_cracker", "mechanic_probe:after_other_star")
                elif case == "same-shape":
                    script = (self.star / "scripts/main.js").read_text().replace(
                        "mechanic_probe:after_cracker", "callback_probe:after_biscuit")
                    (self.moon / "scripts/main.js").write_text(script)
                    (self.moon / "scripts/bootstrap.js").unlink()
                    (self.moon / "scripts/consumption.js").unlink()
                else:
                    path = self.moon / "manifest.json"
                    data = json.loads(path.read_bytes())
                    data["dependencies"].append({"uuid": "c4a07060-44d8-4580-a029-c933e435bd2d",
                                                 "version": [1, 0, 0]})
                    path.write_text(json.dumps(data))
                report = self.convert()
                self.assert_ids(report, [HINGE])
                items = [row for row in report["inventory"]["entries"] if row["type"] == "item"]
                self.assertGreaterEqual(len(items), 2)
                self.assertTrue(all(row["status"] == "unsupported" for row in items))
                self.assertFalse((self.output / HELPER).exists())
                self.assertNotIn("MechanicMod", (self.output / INIT).read_text())

    def test_regeneration_retracts_only_owned_files_and_refuses_manual_edits(self):
        self.assert_ids(self.convert(), [HINGE, MOON, STAR])
        helper = self.output / HELPER
        original = helper.read_bytes()
        (self.output / "src/main/java").mkdir(parents=True, exist_ok=True)
        manual = self.output / "src/main/java/Keep.java"
        manual.write_text("// unrelated manual source\n")
        manual_class = self.output / "src/main/java" / HELPER.removeprefix(SRC + "java/").upper()
        manual_class.parent.mkdir(parents=True)
        manual_class.write_text("// conflicting manual class")
        frozen = snapshot(self.output)
        self.assertIn("conflicting generated helper:", self.convert(ok=False))
        self.assertEqual(snapshot(self.output), frozen)
        manual_class.unlink()

        self.star.rename(self.root / "parked-star")
        helper.write_bytes(original + b"// manual edit\n")
        frozen = snapshot(self.output)
        self.convert(ok=False)
        self.assertEqual(snapshot(self.output), frozen)
        helper.write_bytes(original)
        self.assert_ids(self.convert(), [HINGE, MOON])
        self.assertEqual(helper.read_text().count("Registry.register(BuiltInRegistries.ITEM,"), 1)
        self.assertFalse((self.output / STAR_ASSET).exists())
        self.assertTrue((self.output / MOON_ASSET).exists())
        self.moon.rename(self.root / "parked-moon")
        self.assert_ids(self.convert(), [HINGE])
        self.assertFalse(helper.exists())
        self.assertFalse((self.output / MOON_ASSET).exists())
        self.assertEqual(manual.read_text(), "// unrelated manual source\n")
