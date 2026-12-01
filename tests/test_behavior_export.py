"""Public CLI tests for independently exportable base behavior profiles."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from tests.test_entity_native import ANIMATIONS, CLIP_ID, GEOMETRY as TEST_GEOMETRY, _png


BP = "1929c4bd-4ba2-4527-a279-7edf241af211"
RP = "1929c4bd-4ba2-4527-a279-7edf241af212"
ENTITY = "fixture:hill_goat"
MEMBER = "entities/goat.json"
GEOMETRY = "geometry.atlas_finch"
TEXTURE = "textures/entity/hill_goat.png"


class BehaviorExportTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.source, self.output = self.root / "addon", self.root / "output"
        self.manifest = {"format_version": 2, "header": {"name": "Hill Goat", "uuid": BP, "version": [1, 0, 0]},
                         "modules": [{"type": "data"}]}
        self.entity = {"format_version": "1.21.0", "minecraft:entity": {
            "description": {"identifier": ENTITY, "is_spawnable": True, "is_summonable": True},
            "components": {"minecraft:health": {"value": 12, "max": 16}, "minecraft:movement": {"value": 0.25},
                           "minecraft:navigation.walk": {}, "minecraft:movement.basic": {},
                           "minecraft:jump.static": {}, "minecraft:behavior.random_stroll": {"priority": 4}},
        }}
        self.write("bp/manifest.json", self.manifest)
        self.write("bp/" + MEMBER, self.entity)

    def write(self, relative, data):
        path = self.source / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")

    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-B", "-m", "bedrock_port", *args],
                              capture_output=True, text=True, check=False)

    def export(self, *args, source=None):
        return self.run_cli("export-behaviors", str(source or self.source), str(self.output), *args)

    def generate(self, entity=ENTITY, geometry=GEOMETRY, extra=()):
        return self.run_cli("generate-mob", str(self.source), str(self.output), "--entity", entity,
                            "--geometry", geometry, "--texture", TEXTURE, *extra)

    def link(self):
        self.manifest["dependencies"] = [{"uuid": RP, "version": [1, 0, 0]}]
        self.write("bp/manifest.json", self.manifest)
        self.write("rp/manifest.json", {"format_version": 2,
                   "header": {"name": "Hill Goat look", "uuid": RP, "version": [1, 0, 0]},
                   "modules": [{"type": "resources"}]})
        self.client = {"format_version": "1.10.0", "minecraft:client_entity": {
            "description": {"identifier": ENTITY, "geometry": {"default": GEOMETRY},
                            "textures": {"default": TEXTURE.removesuffix(".png")},
                            "animations": {"moving": CLIP_ID}, "scripts": {"animate": ["moving"]}},
        }}
        self.write("rp/entity/goat.json", self.client)
        self.write("rp/models/goat.json", TEST_GEOMETRY)
        self.write("rp/animations/goat.json", ANIMATIONS)
        path = self.source / "rp" / TEXTURE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(_png())
        self.entity["minecraft:entity"]["components"]["minecraft:collision_box"] = {"width": 0.8, "height": 1.2}
        self.write("bp/" + MEMBER, self.entity)

    def snapshot(self):
        return {path.relative_to(self.source): path.read_bytes() if path.is_file() else None
                for path in self.source.rglob("*")}

    def reject(self, run, message):
        before = self.snapshot()
        result = run()
        self.assertEqual((result.returncode, result.stdout, result.stderr), (1, "", f"error: {message}\n"))
        self.assertFalse(self.output.exists())
        self.assertEqual(self.snapshot(), before)

    def assert_exported_with_blockers(self, *blockers):
        before = self.snapshot()
        result = self.export("--id", ENTITY)
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual((report["status"], report["runtime"], report["rejected"], report["unmatched"]),
                         ("partial", "not_generated", [], []))
        row, = report["selected"]
        self.assertEqual((row["id"], row["blockers"]), (ENTITY, list(blockers)))
        self.assertEqual(set(row["outputs"]), {"physics", "goals"})
        self.assertEqual({p.relative_to(self.output).as_posix() for p in self.output.rglob("*") if p.is_file()},
                         set(row["outputs"].values()))
        for profile in row["outputs"].values():
            self.assertEqual(json.loads((self.output / profile).read_bytes())["blockers"], list(blockers))
        self.assertEqual(self.snapshot(), before)

    def add_other_bp(self):
        manifest = self.manifest | {"header": self.manifest["header"] | {"uuid": "1929c4bd-4ba2-4527-a279-7edf241af213"}}
        manifest.pop("dependencies", None)
        self.write("other/manifest.json", manifest)

    def test_observation_and_retaliation_export_and_generate_with_priorities(self):
        self.link()
        self.entity["minecraft:entity"]["components"].update({
            "minecraft:behavior.hurt_by_target": {"priority": 4, "alert_same_type": False, "hurt_owner": False},
            "minecraft:behavior.look_at_player": {"priority": 5, "look_distance": 6.5, "probability": 1},
            "minecraft:behavior.random_look_around": {"priority": 6},
        })
        self.write("bp/" + MEMBER, self.entity)
        expected = [
            {"kind": "hurt_by_target", "selector": "target", "priority": 4},
            {"kind": "random_stroll", "selector": "goal", "priority": 4, "speed_multiplier": 1.0},
            {"kind": "look_at_player", "selector": "goal", "priority": 5, "look_distance": 6.5, "probability": 1.0},
            {"kind": "random_look_around", "selector": "goal", "priority": 6},
        ]
        self.assert_exported_with_blockers()
        exported = json.loads((self.output / "fixture/hill_goat.goals.json").read_bytes())
        self.assertEqual(exported["values"]["goals"], expected)
        self.assertEqual(exported["rejected"], {})
        self.output = self.root / "native"
        before = self.snapshot()
        run = self.generate()
        self.assertEqual((run.returncode, run.stderr), (0, ""), run.stderr)
        self.assertEqual(json.loads(run.stdout)["goals"]["values"]["goals"], expected)
        java = next(self.output.rglob("PreviewMod.java")).read_text(encoding="utf-8")
        for line in ("targetSelector.addGoal(4, new HurtByTargetGoal(this));",
                     "goalSelector.addGoal(5, new BoundedPlayerLookGoal(this, 0x1.a000000000000p+2, 0x1.0000000000000p+0F));",
                     "goalSelector.addGoal(6, new BoundedRandomLookGoal(this));"):
            self.assertIn(line, java)
        self.assertEqual(self.snapshot(), before)

    def test_observation_and_retaliation_reject_unmapped_options_before_generation(self):
        self.link()
        components = self.entity["minecraft:entity"]["components"]
        for goal, settings, reason in (
            ("hurt_by_target", {"alert_same_type": True}, "unsupported alert_same_type: expected false"),
            ("hurt_by_target", {"hurt_owner": True}, "unsupported hurt_owner: expected false"),
            ("hurt_by_target", {"entity_types": [{"filters": {}}]}, "unsupported component fields: entity_types"),
            ("look_at_player", {"angle_of_view_horizontal": 30}, "unsupported component fields: angle_of_view_horizontal"),
            ("look_at_player", {"look_distance": 17}, "look_distance must be a positive number no greater than 16 Java blocks"),
            ("look_at_player", {"probability": True}, "probability must be a Java float in [0, 1]"),
            ("random_look_around", {"look_time": [1, 9]}, "unsupported component fields: look_time"),
        ):
            with self.subTest(goal=goal, settings=settings):
                key = "minecraft:behavior." + goal
                components[key] = {"priority": 5} | settings
                self.write("bp/" + MEMBER, self.entity)
                try:
                    self.reject(self.generate, f"{ENTITY}: {key}: {reason}")
                finally:
                    del components[key]

    def test_reported_entity_formats_keep_existing_component_gates(self):
        self.link()
        for version in ("1.21.40", "1.21.70"):
            with self.subTest(version=version):
                self.output = self.root / version
                self.entity["format_version"] = version
                self.write("bp/" + MEMBER, self.entity)
                before = self.snapshot()
                run = self.generate()
                self.assertEqual((run.returncode, run.stderr), (0, ""), run.stderr)
                report = json.loads(run.stdout)
                self.assertEqual(report["entity_id"], ENTITY)
                self.assertEqual(self.snapshot(), before)
                self.output = self.root / (version + "-export")
                self.assert_exported_with_blockers()
                exported = json.loads((self.output / "fixture/hill_goat.goals.json").read_bytes())
                self.assertEqual(exported["values"], report["goals"]["values"])
                self.output = self.root / (version + "-blocked")
                components = self.entity["minecraft:entity"]["components"]
                components["minecraft:behavior.random_stroll"]["interval"] = 4
                components["minecraft:interact"] = {}
                self.write("bp/" + MEMBER, self.entity)
                reasons = ("minecraft:behavior.random_stroll: unsupported component fields: interval",
                           "minecraft:interact: direct player interaction has no supported conversion")
                self.reject(self.generate, f"{ENTITY}: {'; '.join(reasons)}")
                self.assert_exported_with_blockers(*reasons)
                del components["minecraft:behavior.random_stroll"]["interval"]
                del components["minecraft:interact"]

    def test_linked_rp_default_render_controller_override_blocks_native_only(self):
        self.link()
        path = "rp/render_controllers/override.json"
        self.write(path, {"format_version": "1.8.0", "render_controllers": {
            "controller.render.default": {"geometry": "Geometry.default", "part_visibility": [{"*": False}]},
        }})
        reason = f"linked resource pack redeclares controller.render.default: {path}"
        self.reject(self.generate, f"{ENTITY}: {reason}")
        self.assert_exported_with_blockers(reason)

    def test_malformed_controller_cannot_prove_default_binding_is_unmodified(self):
        self.link()
        path = "rp/render_controllers/ambiguous.json"
        self.write(path, {"format_version": "1.8.0", "render_controllers": ["controller.render.default"]})
        reason = f"cannot validate render controllers: {path}"
        self.reject(self.generate, f"{ENTITY}: {reason}")
        self.assert_exported_with_blockers(reason)

    def test_other_custom_entities_can_expand_target_family_in_base_or_groups(self):
        self.link()
        self.add_other_bp()
        path = "other/entities/candidate.json"
        components = self.entity["minecraft:entity"]["components"]
        for family, grouped in (("cow", False), ("player", True)):
            with self.subTest(family=family, grouped=grouped):
                self.output = self.root / family
                components["minecraft:behavior.nearest_attackable_target"] = {
                    "priority": 1, "must_see": True, "within_radius": 8,
                    "entity_types": [{"filters": {"test": "is_family", "subject": "other", "value": family}, "max_dist": 6}],
                }
                self.write("bp/" + MEMBER, self.entity)
                member = {"minecraft:type_family": {"family": [family]}}
                self.write(path, {"format_version": "1.21.0", "minecraft:entity": {
                    "description": {"identifier": "fixture:other"},
                    **({"component_groups": {"dynamic": member}, "events": {"fixture:join": {
                        "add": {"component_groups": ["dynamic"]}}}} if grouped else {"components": member}),
                }})
                reason = f"exact minecraft:{family} target would narrow family {family!r}: fixture:other in {path}"
                self.reject(self.generate, f"{ENTITY}: {reason}")
                self.assert_exported_with_blockers(reason)

    def test_spawn_rule_from_another_behavior_pack_blocks_native_only(self):
        self.link()
        self.add_other_bp()
        path = "other/spawn_rules/goat.json"
        self.write(path, {"format_version": "1.8.0", "minecraft:spawn_rules": {
            "description": {"identifier": ENTITY, "population_control": "animal"}, "conditions": [],
        }})
        reason = f"spawn rules are not converted: {path}"
        self.reject(self.generate, f"{ENTITY}: {reason}")
        self.assert_exported_with_blockers(reason)

    def test_hinge_with_vanilla_default_controller_still_generates(self):
        result = subprocess.run([sys.executable, "-B", "-m", "tests.behavior_probe", "build", str(self.source.with_name("hinge"))],
                                capture_output=True, text=True, check=False)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""), result.stderr)
        self.source = self.source.with_name("hinge")
        before = self.snapshot()
        result = self.run_cli("generate-mob", str(self.source), str(self.output), "--entity", "behavior_probe:hinge",
                              "--geometry", "geometry.hinge_probe", "--texture", "textures/entity/hinge.png",
                              "--clip", "animation.hinge_probe.slide")
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual((report["status"], report["entity_id"], report["animation_policy"], report["client_validation"]),
                         ("generated", "behavior_probe:hinge", "locomotion_loop", "not_run"))
        self.assertTrue((self.output / "build.gradle").is_file())
        self.assertEqual(self.snapshot(), before)

    def test_blocked_pack_exports_only_base_profiles_with_provenance(self):
        self.manifest["modules"].append({"type": "script", "entry": "scripts/main.js"})
        self.write("bp/manifest.json", self.manifest)
        self.write("bp/scripts/main.js", "not output")
        entity = self.entity["minecraft:entity"]
        entity["events"] = {"fixture:change": {"add": {"component_groups": ["fixture:variant"]}}}
        entity["component_groups"] = {"fixture:variant": {"minecraft:health": {"value": 99}}}
        entity["components"]["fixture:unknown"] = {"opaque": "not output"}
        self.write("bp/" + MEMBER, self.entity)
        archive_path = self.root / "original.mcaddon"
        with ZipFile(archive_path, "w") as archive:
            for path in sorted(self.source.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(self.source).as_posix())
        result = self.export("--id", ENTITY, source=archive_path)
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stderr)
        provenance = {"id": ENTITY, "source": "bp/" + MEMBER, "pack_uuid": BP,
                      "source_sha256": sha256((self.source / "bp" / MEMBER).read_bytes()).hexdigest()}
        blockers = ["unsupported manifest module: script", "script files are not converted",
                    "unsupported component: fixture:unknown", "unsupported entity event: fixture:change",
                    "component groups require minecraft:entity_spawned"]
        names = {"physics": "fixture/hill_goat.physics.json", "goals": "fixture/hill_goat.goals.json"}
        self.assertEqual(json.loads(result.stdout), {"mode": "behaviors_only", "status": "partial",
                         "whole_addon": "not_converted", "runtime": "not_generated", "parity": "not_verified",
                         "requested": [ENTITY], "unmatched": [], "rejected": [],
                         "selected": [provenance | {"outputs": names, "blockers": blockers}]})
        self.assertEqual({p.relative_to(self.output).as_posix() for p in self.output.rglob("*") if p.is_file()},
                         set(names.values()))
        physics = json.loads((self.output / names["physics"]).read_bytes())
        self.assertEqual(physics, provenance | {
            "profile": "physics", "runtime": "not_generated", "blockers": blockers,
            "values": {"health": {"current": 12, "max": 16}, "movement_speed": {"value": 0.25}},
            "accepted": ["minecraft:health", "minecraft:movement"], "rejected": {},
        })
        goals = json.loads((self.output / names["goals"]).read_bytes())
        self.assertEqual(goals, provenance | {"profile": "goals", "runtime": "not_generated", "blockers": blockers,
                         "values": {"navigation": "walk", "movement": "basic", "jump": "static",
                                    "goals": [{"kind": "random_stroll", "priority": 4, "selector": "goal",
                                               "speed_multiplier": 1.0}], "missing_dependencies": {}},
                         "accepted": ["minecraft:behavior.random_stroll", "minecraft:jump.static",
                                      "minecraft:movement.basic", "minecraft:navigation.walk"], "rejected": {}})

    def test_runnable_rejects_scripts_events_unknown_components_and_missing_link(self):
        self.manifest["modules"].append({"type": "script"})
        self.write("bp/manifest.json", self.manifest)
        self.reject(self.generate, f"{ENTITY}: unsupported manifest module: script")
        self.manifest["modules"].pop()
        self.write("bp/manifest.json", self.manifest)
        entity = self.entity["minecraft:entity"]
        entity["events"] = {"fixture:start": {}}
        self.write("bp/" + MEMBER, self.entity)
        self.reject(self.generate, f"{ENTITY}: unsupported entity event: fixture:start")
        entity.pop("events")
        entity["components"]["minecraft:breathable"] = {}
        self.write("bp/" + MEMBER, self.entity)
        self.reject(self.generate, f"{ENTITY}: unsupported component: minecraft:breathable")
        entity["components"].pop("minecraft:breathable")
        entity["description"]["runtime_identifier"] = "minecraft:goat"
        self.write("bp/" + MEMBER, self.entity)
        self.reject(self.generate, f"{ENTITY}: unsupported entity description fields: runtime_identifier")
        entity["description"].pop("runtime_identifier")
        self.entity["unknown"] = {}
        self.write("bp/" + MEMBER, self.entity)
        self.reject(self.generate, f"{ENTITY}: unsupported entity document fields: unknown")
        self.entity.pop("unknown")
        self.write("bp/" + MEMBER, self.entity)
        self.reject(self.generate, f"{ENTITY}: expected one exact resource-pack companion UUID dependency")

    def test_linked_resource_binding_is_required_before_generating(self):
        self.link()
        self.manifest["dependencies"][0]["version"] = [2, 0, 0]
        self.write("bp/manifest.json", self.manifest)
        self.reject(self.generate, f"{ENTITY}: unresolved pack dependency: {RP} @ 2.0.0")
        self.manifest["dependencies"][0]["version"] = [1, 0, 0]
        self.write("bp/manifest.json", self.manifest)
        self.reject(lambda: self.generate(geometry="geometry.other"),
                    f"{ENTITY}: geometry and texture must match the linked client entity")
        self.reject(lambda: self.generate(extra=("--clip", "animation.other")),
                    f"{ENTITY}: clip must match a linked client animation binding")
        description = self.client["minecraft:client_entity"]["description"]
        description["scripts"]["animate"] = [{"moving": "query.is_moving"}]
        self.write("rp/entity/goat.json", self.client)
        self.reject(lambda: self.generate(extra=("--clip", CLIP_ID)), f"{ENTITY}: unsupported client animation trigger")
        description["scripts"]["animate"] = ["moving"]
        self.write("rp/entity/goat.json", self.client)
        result = self.generate(extra=("--clip", CLIP_ID))
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual((report["status"], report["entity_id"], report["animation_policy"], report["client_validation"]),
                         ("generated", ENTITY, "locomotion_loop", "not_run"))
        self.assertEqual(report["clip"]["id"], CLIP_ID)
        self.assertTrue((self.output / "build.gradle").is_file())
        original = {path: path.read_bytes() for path in self.output.rglob("*") if path.is_file()}
        result = self.generate()
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (1, "", "error: entity generation requires a new output directory\n"))
        self.assertEqual({path: path.read_bytes() for path in self.output.rglob("*") if path.is_file()}, original)

    def test_export_rejects_bad_format_and_reports_unmatched_without_empty_output(self):
        self.entity["format_version"] = True
        self.write("bp/" + MEMBER, self.entity)
        result = self.export("--id", ENTITY)
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual((report["status"], report["selected"], report["unmatched"]), ("no_artifacts", [], []))
        self.assertEqual(report["rejected"], [{"id": ENTITY, "pack_uuid": BP, "source": "bp/" + MEMBER,
                         "source_sha256": sha256((self.source / "bp" / MEMBER).read_bytes()).hexdigest(),
                         "reason": "unsupported behavior entity format_version"}])
        result = self.export("--id", "fixture:missing")
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual((report["status"], report["selected"], report["rejected"], report["unmatched"]),
                         ("no_artifacts", [], [], ["fixture:missing"]))
        self.assertFalse(self.output.exists())

    def test_uuid_ambiguity_rejects_both_commands(self):
        self.write("other/manifest.json", self.manifest)
        self.reject(self.export, f"duplicate pack UUID: {BP}")
        self.reject(self.generate, f"duplicate pack UUID: {BP}")

    def test_duplicate_identifiers_are_not_resolved_by_file_order(self):
        self.write("bp/entities/second.json", self.entity)
        self.reject(self.generate, f"{ENTITY}: expected one exact behavior entity in the input")
        result = self.export("--id", ENTITY)
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual((report["status"], report["selected"], report["unmatched"]), ("no_artifacts", [], []))
        self.assertEqual([(row["source"], row["reason"]) for row in report["rejected"]], [
            ("bp/" + MEMBER, "conflicting behavior entity identifier"),
            ("bp/entities/second.json", "conflicting behavior entity identifier"),
        ])
        self.assertFalse(self.output.exists())

    def test_unsafe_selector_and_no_overwrite(self):
        self.reject(lambda: self.export("--id", "minecraft:goat"),
                    "--id must be a safe explicit custom entity identifier")
        self.reject(lambda: self.generate("fixture:../goat"),
                    "--entity must be a safe explicit custom entity identifier")
        self.output.mkdir()
        marker = self.output / "notes.txt"
        marker.write_bytes(b"existing")
        result = self.export()
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (1, "", "error: structure export requires a new output directory\n"))
        self.assertEqual(list(self.output.iterdir()), [marker])
        self.assertEqual(marker.read_bytes(), b"existing")

    def test_cli_help_separates_standalone_from_runnable_and_preserves_preview(self):
        top = self.run_cli("--help")
        standalone = self.run_cli("export-behaviors", "--help")
        native = self.run_cli("generate-mob", "--help")
        preview = self.run_cli("generate-entity", "--help")
        for result in (top, standalone, native, preview):
            self.assertEqual((result.returncode, result.stderr), (0, ""), result.stderr)
        for name in ("export-behaviors", "generate-mob", "generate-entity"):
            self.assertIn(name, top.stdout)
        self.assertIn("--id ID", standalone.stdout)
        self.assertRegex(standalone.stdout, r"not a Fabric\s+project")
        self.assertIn("conditional postspawn", standalone.stdout)
        self.assertIn("--entity ID", native.stdout)
        self.assertIn("--geometry ID", native.stdout)
        self.assertIn("--texture RP_RELATIVE_PATH", native.stdout)
        self.assertIn("--clip ID", native.stdout)
        self.assertRegex(preview.stdout, r"not a whole-\s*addon conversion")
