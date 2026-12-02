"""CLI coverage for standalone entity data, using original resource fixtures."""
from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tests.fixtures import _bytes, _pack, _uuid, _zip


def geometry(identifier, **cube_fields):
    return {"description": {"identifier": identifier, "texture_width": 16, "texture_height": 16},
            "bones": [{"name": "root", "pivot": [1, 2, 3], "cubes": [
                {"origin": [1, 2, 3], "size": [1, 2, 3], "uv": [0, 0], **cube_fields}]}]}


def models(*entries):
    return {"format_version": "1.12.0", "minecraft:geometry": list(entries)}


def synthetic_plate():
    return {"format_version": "1.26.0", "minecraft:geometry": [{
        "description": {"identifier": "geometry.synthetic_plate", "texture_width": 32, "texture_height": 32},
        "bones": [{"name": "plate", "pivot": [0, 0, 0], "cubes": [
            {"origin": [-3, 1, -2], "size": [6, 2, 4], "uv": [0, 0]}]}],
    }]}


class ExportFixture(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.source = self.root / "pack"
        self.output = self.root / "export"
        self.behavior, self.resources = _pack("lab", "Lab", 100, extra=False)

    def directory(self):
        for name, content in self.resources.items():
            path = self.source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(_bytes(content))

    def archive(self, **other_packs):
        members = {}
        for name, pack in {"Art": self.resources, "Logic": self.behavior, **other_packs}.items():
            nested = io.BytesIO()
            _zip(pack, nested)
            members[f"{name}.mcpack"] = nested.getvalue()
        self.source = self.root / "original.mcaddon"
        _zip(members, self.source)

    def snapshot(self, path):
        if path.is_file():
            return path.read_bytes()
        return {file.relative_to(path).as_posix(): file.read_bytes()
                for file in path.rglob("*") if file.is_file()}

    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-B", "-m", "bedrock_port", *map(str, args)],
                              capture_output=True, text=True, encoding="utf-8")

    def cli(self, command, *args, output=None, error=None):
        output = self.output if output is None else output
        before = self.snapshot(self.source)
        old_output = output.exists(), self.snapshot(output)
        result = self.run_cli(command, self.source, output, *args)
        self.assertEqual(self.snapshot(self.source), before)
        if error is not None:
            self.assertEqual((result.returncode, result.stdout, result.stderr), (1, "", f"error: {error}\n"))
            self.assertEqual((output.exists(), self.snapshot(output)), old_output)
            return
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(result.stdout, json.dumps(report, indent=2, sort_keys=True) + "\n")
        return report


class EntityExportTests(ExportFixture):
    def test_issue_19_exports_unchanged_geometry_and_reports_gui_omission(self):
        path = "models/blocks/plate.json"
        identifier = "geometry.synthetic_plate"
        doc = self.resources[path] = synthetic_plate()
        self.directory()
        row = {"id": identifier, "entry": "minecraft:geometry[0]", "source": path,
               "pack_uuid": _uuid(102), "source_sha256": sha256(_bytes(doc)).hexdigest(),
               "output": f"{identifier}.json"}
        expected = {"mode": "models_only", "status": "partial", "whole_addon": "not_converted",
                    "parity": "not_verified", "selected": [row], "rejected": [],
                    "requested": [identifier], "unmatched": []}
        self.assertEqual(self.cli("export-models", "--id", identifier), expected)
        control = self.snapshot(self.output)
        self.assertEqual(set(control), {row["output"]})
        cube, = json.loads(control[row["output"]])["data"]["bones"][0]["cubes"]
        self.assertEqual(cube, {"origin": [-3, -3, -2], "size": [6, 2, 4], "uv": [0, 0],
                                "pivot": [0, 0, 0], "rotation": [0, 0, 0], "inflate": 0, "mirror": False})

        doc["minecraft:geometry"][0]["item_display_transforms"] = {
            "gui": {"fit_to_frame": False, "translation": [0, 0.25, 0]}}
        self.directory()
        transformed = self.root / "transformed"
        limits = [{"entry": "minecraft:geometry[0].item_display_transforms.gui",
                   "reason": "GUI item display transforms are not translated"}]
        expected["selected"] = [dict(row, source_sha256=sha256(_bytes(doc)).hexdigest(), limitations=limits)]
        actual = self.cli("export-models", "--id", identifier, output=transformed)
        self.assertEqual(actual, expected, f"#19 report: {actual}")
        self.assertEqual(self.snapshot(transformed), control)
        self.assertEqual(json.loads((transformed / row["output"]).read_bytes()), json.loads(control[row["output"]]))

    def test_native_preview_still_rejects_item_display_transforms(self):
        path = "models/blocks/plate.json"
        doc = self.resources[path] = synthetic_plate()
        doc["minecraft:geometry"][0]["item_display_transforms"] = {
            "gui": {"fit_to_frame": False, "translation": [0, 0.25, 0]}}
        self.directory()
        self.cli("generate-entity", "--geometry", "geometry.synthetic_plate", "--texture", "textures/art/tile.png",
                 error=f".:{path}: minecraft:geometry[0]: unsupported field 'item_display_transforms'")

    def test_malformed_or_nonisolatable_item_display_transforms_are_rejected(self):
        path = "models/blocks/plate.json"
        doc = self.resources[path] = synthetic_plate()
        for transforms, detail in (
            ({"gui": {"translation": "invalid"}}, ".gui.translation: expected an array of length 3"),
            ({"gui": {"fit_to_frame": 0}}, ".gui.fit_to_frame: expected a boolean"),
            ({"gui": {}, "ground": {}}, ": unsupported field 'ground'"),
        ):
            with self.subTest(transforms=transforms):
                doc["minecraft:geometry"][0]["item_display_transforms"] = transforms
                self.directory()
                self.assertEqual(self.cli("export-models", "--id", "geometry.synthetic_plate"), {
                    "mode": "models_only", "status": "no_artifacts", "whole_addon": "not_converted",
                    "parity": "not_verified", "selected": [], "requested": ["geometry.synthetic_plate"],
                    "unmatched": [], "rejected": [
                        {"id": "geometry.synthetic_plate", "entry": "minecraft:geometry[0]", "source": path,
                         "pack_uuid": _uuid(102), "source_sha256": sha256(_bytes(doc)).hexdigest(),
                         "reason": f"minecraft:geometry[0].item_display_transforms{detail}"}],
                })
                self.assertFalse(self.output.exists())

    def test_model_selection_keeps_rejections_and_provenance(self):
        path = "models/entity/mixed.geo.json"
        doc = models(geometry("geometry.good"), geometry("geometry.other"),
                     geometry("geometry.bad", uv={"north": {}}), geometry("geometry../escape"))
        self.resources[path] = doc
        self.resources["models/legacy.json"] = {"format_version": "1.8.0", "geometry.legacy": {}}
        self.behavior["models/fake.json"] = models(geometry("geometry.good"))
        self.archive()
        report = self.cli("export-models", "--id", "geometry.good")
        self.assertEqual((report["mode"], report["status"], report["whole_addon"], report["parity"]),
                         ("models_only", "partial", "not_converted", "not_verified"))
        self.assertEqual(report["requested"], ["geometry.good"])
        self.assertEqual(report["unmatched"], [])
        self.assertEqual(report["selected"], [{"id": "geometry.good", "entry": "minecraft:geometry[0]",
                                               "source": f"Art.mcpack!{path}", "pack_uuid": _uuid(102),
                                               "source_sha256": sha256(_bytes(doc)).hexdigest(),
                                               "output": "geometry.good.json"}])
        self.assertEqual([(row["id"], row["reason"]) for row in report["rejected"]], [
            ("geometry.bad", "minecraft:geometry[0].bones[0].cubes[0].uv: expected an array of length 2"),
            ("geometry../escape", "unsafe export identifier"),
            ("geometry.legacy", "legacy geometry is unsupported"),
        ])
        files = self.snapshot(self.output)
        self.assertEqual(set(files), {"geometry.good.json"})
        asset = json.loads(files["geometry.good.json"])
        self.assertEqual(asset["id"], "geometry.good")
        self.assertEqual(asset["units"], {"axes": "Java model space", "length": "model pixels (16 per block)",
                                          "rotation": "degrees (X then Y then Z)", "visible_bounds": "blocks"})
        bone, = asset["data"]["bones"]
        self.assertEqual((bone["pivot"], bone["cubes"][0]["origin"]), ([-1, -2, 3], [-1, -2, 0]))

    def test_model_export_preserves_source_material_labels_on_normalized_faces(self):
        path = "models/lantern.geo.json"
        doc = models(geometry("geometry.lantern", uv={
            "west": {"uv": [4, 8], "uv_size": [-2, 3], "material_instance": "Shade"},
            "east": {"uv": [6, 8], "uv_size": [2, 3], "material_instance": "Glass"},
            "up": {"uv": [1, 2], "uv_size": [0, 1]},
        }))
        doc["format_version"] = "1.21.0"
        self.resources[path] = doc
        self.directory()
        row = {"id": "geometry.lantern", "entry": "minecraft:geometry[0]", "source": path,
               "pack_uuid": _uuid(102), "source_sha256": sha256(_bytes(doc)).hexdigest()}
        self.assertEqual(self.cli("export-models", "--id", "geometry.lantern"), {
            "mode": "models_only", "status": "partial", "whole_addon": "not_converted", "parity": "not_verified",
            "selected": [dict(row, output="geometry.lantern.json")], "rejected": [],
            "requested": ["geometry.lantern"], "unmatched": [],
        })
        files = self.snapshot(self.output)
        self.assertEqual(set(files), {"geometry.lantern.json"})
        cube, = json.loads(files["geometry.lantern.json"])["data"]["bones"][0]["cubes"]
        self.assertEqual(cube, {"size": [1, 2, 3], "origin": [-1, -2, 0], "pivot": [0, 0, 0],
                                "rotation": [0, 0, 0], "inflate": 0, "uv_mode": "faces",
                                "faces": {"east": [4, 8, 2, 11], "west": [6, 8, 8, 11], "up": [1, 2, 1, 3]},
                                "source_material_instances": {"east": "Shade", "west": "Glass"}})

    def test_model_export_rejects_invalid_source_material_labels_without_artifacts(self):
        path = "models/bad.geo.json"
        for value in (None, {}, "", " \t"):
            with self.subTest(value=value):
                doc = self.resources[path] = models(geometry("geometry.bad_label", uv={
                    "north": {"uv": [0, 0], "uv_size": [1, 2], "material_instance": value},
                }))
                self.directory()
                self.assertEqual(self.cli("export-models"), {
                    "mode": "models_only", "status": "no_artifacts", "whole_addon": "not_converted",
                    "parity": "not_verified", "selected": [], "requested": [], "unmatched": [],
                    "rejected": [{"id": "geometry.bad_label", "entry": "minecraft:geometry[0]", "source": path,
                                  "pack_uuid": _uuid(102), "source_sha256": sha256(_bytes(doc)).hexdigest(),
                                  "reason": "minecraft:geometry[0].bones[0].cubes[0].uv.north.material_instance: "
                                            "expected a nonempty string"}],
                })
                self.assertFalse(self.output.exists())

    def test_native_preview_still_rejects_source_material_labels(self):
        path = "models/lantern.geo.json"
        self.resources[path] = models(geometry("geometry.lantern", uv={
            "north": {"uv": [0, 0], "uv_size": [1, 2], "material_instance": "Glass"},
        }))
        self.directory()
        self.cli("generate-entity", "--geometry", "geometry.lantern", "--texture", "textures/art/tile.png",
                 error=f".:{path}: minecraft:geometry[0].bones[0].cubes[0].uv.north: "
                       "unsupported field 'material_instance'")

    def test_ambiguous_models_are_rejected_even_when_selecting_one(self):
        self.resources["models/a.json"] = models(geometry("geometry.in_file"), geometry("geometry.in_file"),
                                                  geometry("geometry.Clash"))
        _, other = _pack("other", "Other", 200, extra=False)
        other["models/b.json"] = models(geometry("geometry.clash", uv={}))
        self.archive(Other=other)
        report = self.cli("export-models", "--id", "geometry.Clash", "--id", "geometry.absent")
        self.assertEqual((report["status"], report["selected"], self.output.exists()), ("no_artifacts", [], False))
        self.assertEqual(report["unmatched"], ["geometry.absent"])
        self.assertEqual([(row["id"], row["reason"]) for row in report["rejected"]], [
            (name, "conflicting export identifier") for name in
            ("geometry.in_file", "geometry.in_file", "geometry.Clash", "geometry.clash")])

    def test_animations_export_numeric_clips_without_claiming_controllers(self):
        clip = {"animation_length": 2, "bones": {"root": {"position": {"0": [0, 2, 0], "2": [4, 6, 0]}}}}
        self.resources["animations/mixed.json"] = {"format_version": "1.8.0", "animations": {
            "animation.move": clip, "animation.expr": {"bones": {"root": {"rotation": "query.foo"}}},
            "CON.prn": {}, "animation.other": {}}, "animation_controllers": {"controller.animation.inline": {}}}
        self.resources["animation_controllers/state.json"] = {"animation_controllers": {"controller.animation.test": {}}}
        self.resources["animations/broken.json"] = '{"animations":{"animation.dup":{},"animation.dup":{}}}'
        self.directory()
        report = self.cli("export-animations", "--id", "animation.move", "--sample", 1, "--sample", 3)
        self.assertEqual((report["mode"], report["status"], report["whole_addon"], report["parity"]),
                         ("animations_only", "partial", "not_converted", "not_verified"))
        self.assertEqual([row["id"] for row in report["selected"]], ["animation.move"])
        self.assertEqual([(row["id"], row["reason"]) for row in report["rejected"]], [
            ("controller.animation.test", "controller playback is unsupported"),
            (None, "invalid JSON: duplicate JSON key: animation.dup"),
            ("controller.animation.inline", "controller playback is unsupported"),
            ("CON.prn", "unsafe export identifier"),
            ("animation.expr", "animation.expr.bones.root.rotation: MoLang expressions are unsupported"),
        ])
        files = self.snapshot(self.output)
        self.assertEqual(set(files), {"animation.move.json"})
        asset = json.loads(files["animation.move.json"])
        self.assertEqual(asset["units"], {"axes": "Bedrock local space", "position": "model pixels (16 per block)",
                                          "rotation": "degrees", "scale": "multiplier", "time": "seconds"})
        expected_data = {"duration_seconds": 2.0, "loop": False, "bones": {"root": {"position": {
            "interpolation": "linear", "keyframes": [
                {"time_seconds": 0.0, "pre": [0.0, 2.0, 0.0], "post": [0.0, 2.0, 0.0]},
                {"time_seconds": 2.0, "pre": [4.0, 6.0, 0.0], "post": [4.0, 6.0, 0.0]},
            ]}}}}
        self.assertEqual(asset["data"], expected_data)
        self.assertEqual(asset["samples"], [
            {"time_seconds": 1, "pose": {"root": {"position": [2, 4, 0], "rotation": [0, 0, 0], "scale": [1, 1, 1]}}},
            {"time_seconds": 3, "pose": {"root": {"position": [0, 0, 0], "rotation": [0, 0, 0], "scale": [1, 1, 1]}}},
        ])
        other_output = self.root / "without-samples"
        report = self.cli("export-animations", output=other_output)
        self.assertEqual([row["id"] for row in report["selected"]], ["animation.move", "animation.other"])
        del asset["samples"]
        self.assertEqual(json.loads((other_output / "animation.move.json").read_bytes()), asset)

    def test_limits_reject_requests_without_creating_artifacts(self):
        self.resources["animations/clip.json"] = {"animations": {"animation.good": {}}}
        self.directory()
        for value in ("inf", "nan", "before"):
            with self.subTest(value=value):
                self.cli("export-animations", "--sample", value, error="--sample requires finite seconds")
        self.cli("export-animations", *(["--sample", "0"] * 33), error="at most 32 --sample values are allowed")
        self.cli("export-animations", "--id", "../clip", error="unsafe --id: '../clip'")

    def test_artifact_byte_limit_is_checked_before_any_writes(self):
        # Stay below the input member limit but exceed it after adding a sampled pose.
        long_name = "x" * 4_300_000
        self.resources["animations/clips.json"] = {"animations": {
            "animation.first": {}, "animation.huge": {"bones": {name + long_name: {} for name in "ab"}}}}
        self.directory()
        self.cli("export-animations", "--sample", "0", error="entity export exceeds 16 MiB of JSON artifacts")

    def test_candidate_limit_is_checked_before_any_writes(self):
        self.resources["animations/clips.json"] = {"animations": {f"animation.x{i}": {} for i in range(4097)}}
        self.directory()
        self.cli("export-animations", error="entity export exceeds 4096 candidate entries")

    def test_export_obeys_new_directory_policy(self):
        self.resources["models/model.json"] = models(geometry("geometry.good"))
        self.directory()
        self.cli("export-models", output=self.source / "export", error="input and output must not overlap")
        self.cli("export-models", output=self.root, error="input and output must not overlap")
        self.output.mkdir()
        (self.output / "keep.txt").write_text("unchanged", encoding="utf-8")
        self.cli("export-models", error="structure export requires a new output directory")
        project = self.root / "fabric"
        normal = self.run_cli("convert", self.source, project)
        self.assertEqual((normal.returncode, normal.stderr), (0, ""), normal.stderr)
        before = self.snapshot(project)
        self.cli("export-models", output=project / "nested", error="structure export must not be inside a generated project")
        self.assertEqual(self.snapshot(project), before)
        repeated = self.run_cli("convert", self.source, project)
        self.assertEqual((repeated.returncode, repeated.stdout, repeated.stderr), (0, normal.stdout, ""))
        self.assertEqual(self.snapshot(project), before)

    def test_native_preview_cli_passes_geometry_texture_and_optional_clip(self):
        from tests.test_entity_native import CLIP_ID, GEOMETRY_ID, TEXTURE, fixture

        fixture(self.source)
        for clip in (None, CLIP_ID):
            with self.subTest(clip=clip):
                output = self.root / ("static" if clip is None else "animated")
                args = [] if clip is None else ["--clip", clip]
                report = self.cli("generate-entity", "--geometry", GEOMETRY_ID, "--texture", TEXTURE,
                                  *args, output=output)
                self.assertEqual((report["status"], report["geometry"]["id"], report["texture"]["source"],
                                  report["clip"] and report["clip"]["id"], report["client_validation"]),
                                 ("generated", GEOMETRY_ID, TEXTURE, clip, "not_run"))
                preview = output / "src/generated/main/resources/assets/bedrock_port_generated/entity/preview.json"
                self.assertEqual(json.loads(preview.read_bytes())["clip"] is None, clip is None)

    def test_help_distinguishes_exports_and_native_preview(self):
        for command, phrases in {
            "export-models": ("new output directory", "model pixels", "--id", "16 MiB",
                              "1.12.0, 1.16.0, 1.21.0 and 1.26.0", "single-axis planes",
                              "box or explicit per-face UVs", "source-only material instance labels",
                              "not resolved textures or Java material slots", "GUI item display transforms are not translated"),
            "export-animations": ("Bedrock local", "--sample", "seconds", "32", "1.8.0, 1.10.0 or unversioned",
                                  "constant or linear keyframed tracks", "math.sin", "math.cos", "query.anim_time",
                                  "query.life_time", "entity age defaults to the same time clamped at zero",
                                  "without clip wrapping or clamping", "controller playback are not exported"),
            "generate-entity": ("preview", "--geometry", "--texture", "--clip"),
        }.items():
            with self.subTest(command=command):
                result = self.run_cli(command, "--help")
                self.assertEqual((result.returncode, result.stderr), (0, ""), result.stderr)
                for phrase in phrases:
                    self.assertIn(phrase, " ".join(result.stdout.split()))
