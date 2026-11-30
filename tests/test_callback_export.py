"""Public CLI tests for the static, artifact-only consumption callback lane."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tests.test_script_native import COMPONENT, DEFINITION, ITEM, SCRIPT, orchard_fixture


class CallbackExportTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.input = orchard_fixture(self.root / "input")
        self.output = self.root / "callback"
        (self.input / "scripts/index.js").write_text("import './wafer.js';\nimport './missing.js';\n",
                                                    encoding="utf-8")

    @staticmethod
    def snapshot(root):
        return {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}

    def cli(self, command, *flags, output=None):
        before = self.snapshot(self.input)
        args = [command, str(self.input)]
        if command != "analyze-scripts":
            args.extend([str(output or self.output), "--item", ITEM, "--component", COMPONENT, *flags])
        result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", *args],
                                capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(self.snapshot(self.input), before)
        return result.returncode, result.stdout, result.stderr

    def rejected(self, message, *flags, output=None):
        destination = output or self.output
        before = self.snapshot(destination), destination.exists()
        self.assertEqual(self.cli("export-callback", *flags, output=destination), (1, "", f"error: {message}\n"))
        self.assertEqual((self.snapshot(destination), destination.exists()), before)

    def exported(self, *flags):
        code, stdout, stderr = self.cli("export-callback", *flags)
        self.assertEqual((code, stderr), (0, ""), stdout + stderr)
        report = json.loads(stdout)
        self.assertEqual(stdout, json.dumps(report, indent=2, sort_keys=True) + "\n")
        files = self.snapshot(self.output)
        self.assertEqual(set(files), {Path(name) for name in (
            "callback-report.json", "ConsumptionCallback.java", "ConsumptionProbeAdapter.java")})
        self.assertEqual(json.loads(files[Path("callback-report.json")]), report)
        self.assertEqual(report["status"], "artifact-only")
        self.assertIs(report["native_eligible"], False)
        self.assertEqual(report["runtime_validation"], "not_run")
        self.assertEqual(report["metrics"], {"callback_artifacts_exported": 1, "mechanics_emitted": 0,
                                            "mechanics_fully_translated": 0, "mechanics_partially_translated": 0,
                                            "elements_unlocked": 0, "behaviors_verified_in_game": 0})
        return report, files[Path("ConsumptionCallback.java")].decode(), files[Path("ConsumptionProbeAdapter.java")].decode()

    def test_guarded_fragment_does_not_enable_either_native_mode(self):
        original = self.cli("analyze-scripts")
        report, body, adapter = self.exported()
        self.assertEqual(report["callback"]["action"], {
            "op": "source_add_status_effect", "effect": "minecraft:slowness", "duration_ticks": 140,
            "amplifier": 0, "show_particles": None})
        self.assertEqual(report["callback"]["guards"], [
            {"op": "source_valid"}, {"op": "source_has_tag", "tag": "orchard_ready"}])
        self.assertEqual(report["source"]["spans"]["registration"]["line"], 3)
        self.assertEqual(report["source"]["sha256"], sha256((self.input / SCRIPT).read_bytes()).hexdigest())
        self.assertIn('sourceValid && hasTag.test("orchard_ready")', body)
        self.assertIn('new Effect("minecraft:slowness", 140, 0, true)', body)
        self.assertIn('ConsumptionCallback.evaluate(', adapter)
        self.assertIn('source.addEffect(new MobEffectInstance(', adapter)
        self.assertEqual(report["selection"]["item"], ITEM)
        self.assertEqual(report["selection"]["component"], COMPONENT)
        self.assertEqual(report["selection"]["original_components"]["minecraft:use_modifiers"],
                         {"use_duration": 1.5, "movement_modifier": 0.5})
        self.assertEqual({row["code"] for row in report["unresolved"]}, {
            "registration-and-reachability", "external-tag-producer"})
        self.assertIn("missing-module", {row["code"] for row in report["diagnostics"]})
        self.assertEqual(self.cli("analyze-scripts"), original)
        native = self.root / "native"
        for mode in [(), ("--partial",)]:
            self.assertEqual(self.cli("generate-mechanic", *mode, output=native),
                             (1, "", f"error: no unambiguous supported binding of {COMPONENT} to {ITEM}\n"))
            self.assertFalse(native.exists())

    def test_validity_only_preserves_other_binding_and_missing_saturation(self):
        script = self.input / SCRIPT
        script.write_text(script.read_text().replace(" && eater.hasTag('orchard_ready')", ""), encoding="utf-8")
        path = self.input / DEFINITION
        item = json.loads(path.read_text())
        fields = item["minecraft:item"]["components"]
        del fields["minecraft:food"]["saturation_modifier"]
        fields["orchard_lab:other"] = {"nutrition": 2}
        path.write_text(json.dumps(item), encoding="utf-8")
        report, body, _ = self.exported()
        self.assertEqual(report["callback"]["guards"], [{"op": "source_valid"}])
        self.assertIn("if (sourceValid)", body)
        self.assertNotIn("hasTag.test", body)
        self.assertNotIn("saturation_modifier", report["selection"]["original_components"]["minecraft:food"])
        other, = report["selection"]["co_bindings"]
        self.assertEqual((other["component"], other["parameters"]), ("orchard_lab:other", {"nutrition": 2}))
        self.assertEqual({row["code"] for row in report["unresolved"]}, {
            "registration-and-reachability", "other-item-bindings", "unproven-source-saturation"})

    def test_local_duplicate_requires_exact_path_and_registration_line(self):
        # The second definition is not on the entry graph. Its action differs.
        script = "import './unproved.js';\n" + (self.input / SCRIPT).read_text().replace("20 * 7", "17")
        (self.input / "scripts/alternate.js").write_text(script, encoding="utf-8")
        self.rejected(f"multiple locally proven callbacks for {COMPONENT}; use --source PACK_RELATIVE_PATH:LINE")
        self.rejected(f"expected exactly one locally proven callback for {COMPONENT}",
                      "--source", "scripts/alternate.js:3")
        report, body, _ = self.exported("--source", "scripts/alternate.js:4")
        self.assertEqual(report["source"]["path"], "scripts/alternate.js")
        edge, = report["source"]["side_effect_imports"]
        self.assertEqual((edge["specifier"], edge["span"]["line"]), ("./unproved.js", 1))
        self.assertIn('new Effect("minecraft:slowness", 17, 0, true)', body)

    def test_opaque_local_source_requires_explicit_selection(self):
        path = self.input / "scripts/missing.js"
        path.write_text("throw Error('do not execute this');\n", encoding="utf-8")
        self.rejected("local callback uniqueness is unproved; use --source PACK_RELATIVE_PATH:LINE")
        report, body, _ = self.exported("--source", f"{SCRIPT}:3")
        self.assertEqual(report["source"]["selection"], "explicit-source")
        self.assertIn('new Effect("minecraft:slowness", 140, 0, true)', body)
        self.assertIn("unproven-module-statement", {row["code"] for row in report["diagnostics"]})

    def test_refuses_unsafe_selection_bad_binding_unproved_body_and_existing_output(self):
        self.rejected("unsafe path: '../wafer.js'", "--source", "../wafer.js:3")
        self.rejected("expected --source PACK_RELATIVE_PATH:LINE", "--source", "scripts/wafer.js:0")
        existing = self.root / "existing"
        existing.mkdir()
        (existing / "keep").write_text("untouched", encoding="utf-8")
        self.rejected("entity generation requires a new output directory", output=existing)
        self.rejected("input and output must not overlap", output=self.input / "callback")
        path = self.input / DEFINITION
        old = path.read_text()
        doc = json.loads(old)
        doc["minecraft:item"]["components"][COMPONENT] = {"value": 1}
        path.write_text(json.dumps(doc), encoding="utf-8")
        self.rejected(f"{DEFINITION}: the selected component must have empty binding parameters")
        path.write_text(old, encoding="utf-8")
        script = self.input / SCRIPT
        script.write_text(script.read_text().replace("20 * 7", "event.duration"), encoding="utf-8")
        self.rejected(f"expected exactly one locally proven callback for {COMPONENT}")
