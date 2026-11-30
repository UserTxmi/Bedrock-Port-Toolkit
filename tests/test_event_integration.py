"""Public CLI coverage for conditional postspawn profiles, not native events."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tests.test_behavior_native import ENTITY_ID, trail_fixture


SOURCE = "behavior/entities/finch.json"
BP = "d34616df-3ae7-4a27-9d97-314de67563ab"
SPAWN = "minecraft:entity_spawned"
NATIVE_BLOCKER = f"{SPAWN}: native spawn initialization, external dispatch, and reload equivalence are not proven"
BASE = {kind: f"trail_lab/finch.{kind}.json" for kind in ("physics", "goals")}
POSTSPAWN = {kind: f"trail_lab/.postspawn/finch.{kind}.json" for kind in BASE}


class EventIntegrationTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.input = trail_fixture(Path(scratch.name) / "input")
        self.output = self.input.with_name("profiles")
        self.project = self.input.with_name("project")
        self.document = json.loads((self.input / SOURCE).read_bytes())
        self.entity = self.document["minecraft:entity"]
        self.components = self.entity["components"]

    def run_cli(self, command, output, *args):
        return subprocess.run([sys.executable, "-B", "-m", "bedrock_port", command,
                               str(self.input), str(output), *args], capture_output=True, text=True, check=False)

    def snapshot(self):
        return {p.relative_to(self.input): p.read_bytes() for p in self.input.rglob("*") if p.is_file()}

    def write_spawn(self, groups, **actions):
        self.entity["component_groups"] = groups
        self.entity["events"] = {SPAWN: {"add": {"component_groups": list(groups)}, **actions}}
        (self.input / SOURCE).write_text(json.dumps(self.document), encoding="utf-8")

    def provenance(self):
        return {"id": ENTITY_ID, "source": SOURCE, "pack_uuid": BP,
                "source_sha256": sha256((self.input / SOURCE).read_bytes()).hexdigest()}

    def assert_export(self, selected, files):
        before = self.snapshot()
        result = self.run_cli("export-behaviors", self.output, "--id", ENTITY_ID)
        expected = {"mode": "behaviors_only", "status": "partial", "whole_addon": "not_converted",
                    "runtime": "not_generated", "parity": "not_verified", "selected": [selected],
                    "rejected": [], "requested": [ENTITY_ID], "unmatched": []}
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (0, json.dumps(expected, indent=2, sort_keys=True) + "\n", ""))
        self.assertEqual({p.relative_to(self.output).as_posix() for p in self.output.rglob("*") if p.is_file()},
                         set(files))
        self.assertEqual(self.snapshot(), before)

    def assert_native_rejection(self, *blockers):
        before = self.snapshot()
        result = self.run_cli("generate-mob", self.project, "--entity", ENTITY_ID)
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (1, "", f"error: {ENTITY_ID}: {'; '.join(blockers)}\n"))
        self.assertFalse(self.project.exists())
        self.assertEqual(self.snapshot(), before)

    def read_profile(self, path):
        return json.loads((self.output / path).read_bytes())

    def test_valid_spawn_exports_both_effective_profiles_but_never_generates_a_mob(self):
        groups = {"trail_lab:stroll": {"minecraft:behavior.random_stroll": self.components.pop("minecraft:behavior.random_stroll")},
                  "trail_lab:vitals": {"minecraft:health": self.components.pop("minecraft:health")}}
        self.write_spawn(groups)
        lifecycle = {"spawn_event": SPAWN, "active_groups": sorted(groups), "transitions": []}
        postspawn = lifecycle | {"blockers": [NATIVE_BLOCKER]}
        provenance = self.provenance()
        self.assert_native_rejection(NATIVE_BLOCKER)
        self.assert_export(provenance | {"outputs": BASE, "blockers": [NATIVE_BLOCKER],
                                         "postspawn": postspawn | {"outputs": POSTSPAWN}},
                           [*BASE.values(), *POSTSPAWN.values()])
        for kind in BASE:
            with self.subTest(kind=kind):
                base = self.read_profile(BASE[kind])
                effective = self.read_profile(POSTSPAWN[kind])
                self.assertEqual({k: effective[k] for k in provenance}, provenance)
                self.assertEqual((effective["profile"], effective["state"], effective["runtime"]),
                                 (kind, "postspawn", "not_generated"))
                self.assertEqual({k: effective[k] for k in postspawn}, postspawn)
                self.assertNotIn("state", base)
        self.assertNotIn("health", self.read_profile(BASE["physics"])["values"])
        self.assertEqual(self.read_profile(POSTSPAWN["physics"])["values"]["health"], {"current": 16, "max": 20})
        self.assertNotIn("random_stroll", [g["kind"] for g in self.read_profile(BASE["goals"])["values"]["goals"]])
        self.assertIn("random_stroll", [g["kind"] for g in self.read_profile(POSTSPAWN["goals"])["values"]["goals"]])

    def test_rejected_graphs_and_unsupported_effective_components_keep_only_base(self):
        for name, group, actions, blockers in (
            ("shadow", {"minecraft:health": self.components["minecraft:health"]}, {},
             ["duplicate component minecraft:health: components and component_groups.trail_lab:variant"]),
            ("ordered", {"minecraft:health": self.components["minecraft:health"]}, {"sequence": []},
             [f"{SPAWN}: unsupported spawn action: sequence"]),
            ("opaque", {"minecraft:interact": {}}, {},
             [NATIVE_BLOCKER, "minecraft:interact: direct player interaction has no supported conversion"]),
        ):
            with self.subTest(name=name):
                self.output = self.input.with_name(name)
                self.write_spawn({"trail_lab:variant": group}, **actions)
                self.assert_native_rejection(*blockers)
                self.assert_export(self.provenance() | {"outputs": BASE, "blockers": blockers}, BASE.values())
                self.assertEqual(self.read_profile(BASE["physics"])["values"]["health"], {"current": 16, "max": 20})

    def test_no_events_preserves_default_base_only_export_and_native_generation(self):
        self.assert_export(self.provenance() | {"outputs": BASE, "blockers": []}, BASE.values())
        before = self.snapshot()
        result = self.run_cli("generate-mob", self.project, "--entity", ENTITY_ID)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        report = json.loads(result.stdout)
        self.assertEqual((report["status"], report["animation_policy"], report["client_validation"]),
                         ("generated", "static", "not_run"))
        self.assertTrue((self.project / "build.gradle").is_file())
        self.assertEqual(self.snapshot(), before)
