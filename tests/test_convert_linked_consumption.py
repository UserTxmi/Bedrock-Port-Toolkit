"""Only the closed Moon Biscuit import chain composes into ordinary conversion."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

from tests.callback_probe import _ASSETS
from tests.fixtures import build as build_plain
from tests.mechanic_probe import build as build_star
from tests.test_convert import snapshot


ITEM = "callback_probe:moon_biscuit"
COMPONENT = "callback_probe:after_biscuit"
SRC = "src/generated/main/"
HELPER = SRC + "java/bedrockport/generated/consumption/MechanicMod.java"
INIT = SRC + "java/bedrockport/generated/GeneratedMod.java"
MANIFEST = SRC + "resources/fabric.mod.json"
ASSET = "assets/callback_probe/items/moon_biscuit.json"
BOOT = "scripts/bootstrap.js"


class LinkedConsumptionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.addon = self.root / "source"
        self.output = self.root / "converted"
        shutil.copytree(_ASSETS / "fixture", self.addon)

    def invoke(self, *args, ok=True):
        result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", *map(str, args)],
                                text=True, capture_output=True)
        if ok:
            self.assertEqual((result.returncode, result.stderr), (0, ""))
            return json.loads(result.stdout)
        self.assertNotEqual(result.returncode, 0)
        return result.stderr

    def test_authored_moon_emits_one_item_in_normal_project(self):
        report = self.invoke("convert", self.addon, self.output)
        self.assertEqual(report["counts"], {"emitted": 1, "planned": 1, "unsupported": 3})
        row, = report["emitted"]
        self.assertEqual(row["id"], ITEM)
        rows = report["inventory"]["entries"]
        item, = (r for r in rows if r["type"] == "item")
        self.assertEqual((item["id"], item["status"], item["compatibility"]), (ITEM, "planned", "manual"))
        self.assertEqual(item["source"], "items/moon_biscuit.json")
        self.assertEqual(item["data"]["runtime_validation"], "not_run")
        self.assertEqual(item["data"]["food"]["use_ticks"], 31)
        self.assertEqual(item["data"]["action"], {"op": "source_add_status_effect", "effect": "minecraft:speed",
                         "duration_ticks": 149, "amplifier": 2, "show_particles": None})
        self.assertEqual({(r["source"], r["status"]) for r in rows if r["type"] == "scripts"},
                         {(f"scripts/{name}.js", "unsupported") for name in ("main", "bootstrap", "consumption")})
        self.assertEqual(report["inventory"]["packs"][0]["whole_pack"]["status"], "blocked")
        manifest = json.loads((self.output / MANIFEST).read_text())
        self.assertEqual((manifest["id"], manifest["entrypoints"]),
                         ("bedrock_port_generated", {"main": ["bedrockport.generated.GeneratedMod"]}))
        init = (self.output / INIT).read_text()
        self.assertEqual(init.count("new bedrockport.generated.consumption.MechanicMod().onInitialize();"), 1)
        self.assertNotIn('registerItem("callback_probe", "moon_biscuit"', init)
        self.assertTrue((self.output / SRC / "resources" / ASSET).is_file())
        expected = self.root / "strict"
        self.invoke("generate-mechanic", self.addon, expected, "--item", ITEM, "--component", COMPONENT)
        source, = expected.rglob("MechanicMod.java")
        self.assertEqual(source.read_text().splitlines()[1:],
                         (self.output / HELPER).read_text().splitlines()[1:])
        first = snapshot(self.output)
        self.assertNotIn("mechanic-report.json", first)
        self.assertFalse(any(name.endswith(".js") for name in first))
        self.assertEqual(report, self.invoke("convert", self.addon, self.output))
        self.assertEqual(first, snapshot(self.output))

    def test_renamed_wrappers_archive_provenance_and_independent_content(self):
        combo, _ = build_plain(self.root / "mixed")
        baseline = self.invoke("convert", combo, self.root / "plain")
        src = combo / "Moon"
        self.addon.rename(src)
        (src / BOOT).rename(src / "scripts/bridge-renamed.js")
        (src / "scripts/main.js").write_text('/* intentional */\nimport "./bridge-renamed.js";\n')
        archive = self.root / "mix.mcaddon"
        with ZipFile(archive, "w") as out:
            for path in sorted(combo.rglob("*")):
                if path.is_file():
                    out.write(path, path.relative_to(combo))
        report = self.invoke("convert", archive, self.output)
        row, = (r for r in report["inventory"]["entries"] if r["id"] == ITEM)
        self.assertEqual(row["source"], "Moon/items/moon_biscuit.json")
        self.assertEqual(report["counts"]["emitted"], baseline["counts"]["emitted"] + 1)
        self.assertEqual({r["id"] for r in report["emitted"]} - {ITEM},
                         {r["id"] for r in baseline["emitted"]})

    def test_non_pure_and_non_linear_shapes_stay_manual(self):
        cases = {
            "extra_const": {BOOT: "import './consumption.js'; const ignored = 1;\n"},
            "extra_call": {BOOT: "import './consumption.js'; unknown();\n"},
            "duplicate_edge": {BOOT: "import './consumption.js'; import './consumption.js';\n"},
            "extra_script": {"scripts/unused.js": "// unreachable\n"},
            "second_route": {"scripts/main.js": "import './bootstrap.js'; import './consumption.js';\n"},
            "missing": {BOOT: "import './missing.js';\n"},
            "cycle": {BOOT: "import './main.js';\n"},
            "wrong_case": {"scripts/main.js": "import './BootStrap.js';\n"},
            "traversal": {BOOT: "import '../../consumption.js';\n"},
            "symbols": {BOOT: "import { run } from './consumption.js';\n"},
            "reexport": {BOOT: "export * from './consumption.js';\n"},
            "dynamic": {BOOT: "import('./consumption.js');\n"},
            "missing_semicolon": {BOOT: "import './consumption.js'\n"},
        }
        for case, updates in cases.items():
            with self.subTest(case=case):
                src = self.root / case
                shutil.copytree(self.addon, src)
                for path, content in updates.items():
                    (src / path).write_text(content)
                self.assertEqual(self.invoke("convert", src, self.output)["emitted"], [])
                self.assertFalse((self.output / HELPER).exists())

    def test_pack_proof_and_native_version_constraints_still_apply(self):
        for version in ("1.17.0", "2.0.0-beta"):
            with self.subTest(version=version):
                manifest = self.addon / "manifest.json"
                data = json.loads(manifest.read_bytes())
                data["dependencies"][0]["version"] = version
                manifest.write_text(json.dumps(data))
                self.assertEqual(self.invoke("convert", self.addon, self.output)["emitted"], [])
        shutil.copyfile(_ASSETS / "fixture/manifest.json", self.addon / "manifest.json")
        item = self.addon / "items/moon_biscuit.json"
        data = json.loads(item.read_bytes())
        data["format_version"] = "1.21.0"
        item.write_text(json.dumps(data))
        self.assertEqual(self.invoke("convert", self.addon, self.output)["emitted"], [])
        shutil.copyfile(_ASSETS / "fixture/items/moon_biscuit.json", item)
        shutil.copyfile(item, item.with_name("duplicate.json"))
        self.assertEqual(self.invoke("convert", self.addon, self.output)["emitted"], [])
        item.with_name("duplicate.json").unlink()
        combo = self.root / "two-script-packs"
        build_star(combo / "star")
        self.addon.rename(combo / "moon")
        self.assertEqual({row["id"] for row in self.invoke("convert", combo, self.output)["emitted"]},
                         {ITEM, "mechanic_probe:star_cracker"})

    def test_case_alias_and_manual_generated_assets_refuse_without_writes(self):
        for path, error in (("java/bedrockport/generated/consumption/MECHANICMOD.JAVA", "helper"),
                            ("resources/ASSETS/callback_probe/items/moon_biscuit.json", "resource")):
            with self.subTest(path=path):
                out = self.root / error
                local = out / "src/main" / path
                local.parent.mkdir(parents=True)
                local.write_text("never replace this")
                before = snapshot(out)
                self.assertIn(f"conflicting generated {error}:",
                              self.invoke("convert", self.addon, out, ok=False))
                self.assertEqual(snapshot(out), before)
        (self.addon / "scripts/BOOTSTRAP.js").write_bytes((self.addon / BOOT).read_bytes())
        self.assertIn("conflicting input path:", self.invoke("convert", self.addon, self.output, ok=False))
        self.assertFalse(self.output.exists())

    def test_retract_owned_files_when_a_bridge_is_no_longer_proven(self):
        self.invoke("convert", self.addon, self.output)
        (self.addon / BOOT).write_text("import './consumption.js'; const ignored = 1;\n")
        java = self.output / HELPER
        original = java.read_bytes()
        java.write_bytes(original + b"// manual edit\n")
        before = snapshot(self.output)
        self.invoke("convert", self.addon, self.output, ok=False)
        self.assertEqual(snapshot(self.output), before)
        java.write_bytes(original)
        self.assertEqual(self.invoke("convert", self.addon, self.output)["emitted"], [])
        self.assertFalse(java.exists())
        self.assertFalse((self.output / SRC / "resources" / ASSET).exists())
