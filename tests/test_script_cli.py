import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from types import ModuleType
from unittest.mock import patch

from bedrock_port.__main__ import main


class ScriptCliTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.pack = self.root / "Logic"
        self.uuid = "00000000-0000-4000-8000-000000000001"
        self.doc = {
            "format_version": 2,
            "header": {"name": "Test scripts", "uuid": self.uuid, "version": [1, 0, 0]},
            "modules": [{"type": "data"}, {"type": "script", "language": "javascript", "entry": "scripts/main.js"}],
            "dependencies": [{"module_name": "@minecraft/server", "version": "2.0.0"}],
        }
        self.put("manifest.json", json.dumps(self.doc, indent=2))
        self.put("scripts/main.js", "import './handler.js';\n")
        self.put("scripts/handler.js", "import { world } from '@minecraft/server';\n"
                 "world.afterEvents.entityDie.subscribe(event => event.deadEntity.addTag('demo:marker'));\n")
        self.put("scripts/orphan.js", "throw Error('must not run');\n")
        self.put("items/tonic.json", '{\n  "minecraft:item": {\n'
                 '    "description": {"identifier": "demo:tonic"},\n'
                 '    "components": {\n'
                 '      "minecraft:food": {},\n'
                 '      "minecraft:custom_components": ["demo:legacy"],\n'
                 '      "demo:finish": {},\n'
                 '      "minecraft:other": {"demo:nested": {}}\n'
                 '    }\n  }\n}\n')

    def put(self, name, data):
        path = self.pack / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data, encoding="utf-8")

    def cli(self, *args):
        before = {path: path.read_bytes() for path in self.root.rglob("*") if path.is_file()}
        result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", *map(str, args)],
                                capture_output=True, text=True, encoding="utf-8")
        self.assertEqual({path: path.read_bytes() for path in self.root.rglob("*") if path.is_file()}, before)
        return result.returncode, result.stdout, result.stderr

    def report(self, source=None):
        code, stdout, stderr = self.cli("analyze-scripts", source or self.pack)
        self.assertEqual((code, stderr), (0, ""))
        report = json.loads(stdout)
        self.assertEqual(stdout, json.dumps(report, indent=2, sort_keys=True) + "\n")
        return report

    def test_analysis_is_static_and_reports_bindings_and_separate_counts(self):
        report = self.report()
        pack, = report["packs"]
        self.assertEqual((pack["uuid"], pack["status"], pack["independence_proven"]), (self.uuid, "unknown", False))
        self.assertEqual([row["path"] for row in pack["scripts"]], ["scripts/main.js", "scripts/handler.js"])
        self.assertEqual(pack["unreached_scripts"], ["scripts/orphan.js"])
        self.assertEqual(pack["scripts"][0]["imports"][0]["target"], "scripts/handler.js")
        self.assertEqual(pack["scripts"][1]["events"][0]["span"]["line"], 2)
        item, = pack["items"]
        self.assertEqual((item["id"], item["status"]), ("demo:tonic", "blocked"))
        self.assertEqual([(row["component"], row["line"], row["status"]) for row in item["bindings"]],
                         [("demo:legacy", 6, "blocked"), ("demo:finish", 7, "blocked"), ("demo:nested", 8, "blocked")])
        self.assertEqual(report["metrics"], {"scripts_analyzed": 2, "functions_recognized": 1, "events_recognized": 1,
                                            "functions_candidates": 0, "events_candidates": 0,
                                            "patterns_recognized": 0, "mechanics_fully_translated": 0,
                                            "mechanics_partially_translated": 0, "elements_unlocked": 0,
                                            "functional_entities_generated": 0, "mechanics_emitted": 0,
                                            "behaviors_verified_in_game": 0, "registration_sites": 0,
                                            "registrations_resolved": 0, "registrations_selected": 0})

    def test_strict_archive_and_manifest(self):
        archive = self.root / "pack.mcpack"
        with zipfile.ZipFile(archive, "w") as zipped:
            for path in self.pack.rglob("*"):
                if path.is_file():
                    zipped.write(path, path.relative_to(self.pack).as_posix())
        self.assertEqual(self.report(archive), self.report())
        with zipfile.ZipFile(archive, "a") as zipped:
            zipped.writestr("../outside.js", "not executable")
        self.assertEqual(self.cli("analyze-scripts", archive), (1, "", "error: unsafe path: '../outside.js'\n"))
        self.put("manifest.json", '{"format_version":2,"format_version":2}')
        self.assertEqual(self.cli("analyze-scripts", self.pack),
                         (1, "", "error: .: invalid JSON: duplicate JSON key: format_version\n"))

    def test_missing_import_and_undeclared_api_have_remediation(self):
        self.doc.pop("dependencies")
        self.put("manifest.json", json.dumps(self.doc))
        self.put("scripts/main.js", "import './Missing.js';\nimport { system } from '@minecraft/server';\n")
        pack, = self.report()["packs"]
        self.assertEqual(pack["status"], "unknown")
        for code, line in [("missing-module", 1), ("undeclared-api-module", 2)]:
            row, = [row for row in pack["diagnostics"] if row["code"] == code]
            self.assertEqual((row["path"], row["line"]), ("scripts/main.js", line))
            self.assertTrue(row["remediation"])

    def test_recognized_branch_is_partial_with_live_unknown_sibling(self):
        self.put("scripts/handler.js", """\
import { system } from '@minecraft/server';
system.beforeEvents.startup.subscribe(startup => {
    startup.itemComponentRegistry.registerCustomComponent('demo:finish', {
        onConsume(event) {
            const eater = event.source;
            if (eater?.isValid && eater.hasTag('demo_ready')) {
                eater.addEffect('slowness', 20 * 3, { amplifier: 0 });
            }
        }
    });
});
""")
        self.put("scripts/main.js", "import './handler.js';\nimport './orphan.js';\n")
        report = self.report()
        pack, = report["packs"]
        item, = pack["items"]
        pattern, = pack["patterns"]
        self.assertEqual((pack["status"], pack["import_closure_complete"], item["status"]), ("partial", True, "blocked"))
        self.assertEqual(pattern["selectors"], [])
        self.assertEqual(pack['registrations'][0]['status'], 'ambiguous')

        self.put("scripts/orphan.js", "const inert = 'install';\n")
        report = self.report()
        pack, = report['packs']
        item, = pack['items']
        pattern, = pack['patterns']
        selector, = pattern['selectors']
        self.assertEqual((pack['status'], pack['graph']['status']), ('closed', 'closed'))
        self.assertEqual((selector["item"], selector["component"], selector["path"], selector["line"], selector["status"]),
                         ("demo:tonic", "demo:finish", "items/tonic.json", 7, "partial"))
        self.assertEqual(set(selector["pending"]), {"other-item-bindings", "external-tag-producer"})
        self.assertEqual([b["status"] for b in item["bindings"]], ["blocked", "resolved", "blocked"])
        self.assertEqual((report["metrics"]["patterns_recognized"], report["metrics"]["mechanics_partially_translated"]), (1, 0))

        self.put("scripts/main.js", "import './handler.js';\nimport './missing.js';\n")
        blocked, = self.report()["packs"]
        pattern, = blocked["patterns"]
        self.assertEqual((pattern["generation_status"], pattern["selectors"]), ("blocked", []))
        self.assertEqual(blocked["items"][0]["bindings"][1]["status"], "blocked")
        self.assertIn("incomplete-script-loading", {row["code"] for row in blocked["diagnostics"]})

    def test_generate_dispatch_requires_explicit_partial_option(self):
        mod = ModuleType("bedrock_port.script_native")
        calls = []

        def generate(*args):
            calls.append(args)
            return {"selected": args[2:4], "partial": args[4]}

        mod.generate_mechanic = generate
        for options, expected in [((), False), (("--partial",), True)]:
            args = ("generate-mechanic", str(self.pack), str(self.root / "output"),
                    "--item", "demo:tonic", "--component", "demo:finish", *options)
            stdout, stderr = StringIO(), StringIO()
            with patch.dict(sys.modules, {mod.__name__: mod}), redirect_stdout(stdout), redirect_stderr(stderr):
                self.assertEqual(main(args), 0)
            self.assertEqual(calls[-1], (args[1], args[2], "demo:tonic", "demo:finish", expected))
            self.assertEqual(stdout.getvalue(), json.dumps({"selected": ["demo:tonic", "demo:finish"],
                                                          "partial": expected}, indent=2, sort_keys=True) + "\n")
            self.assertEqual(stderr.getvalue(), "")
        self.assertFalse((self.root / "output").exists())
