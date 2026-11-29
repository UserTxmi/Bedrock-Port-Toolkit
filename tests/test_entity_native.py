"""Original Atlas Finch fixture and native entity generator tests."""
import json
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile
import zlib

from bedrock_port import entity_native
from bedrock_port.reader import InputError

GEOMETRY_ID = "geometry.atlas_finch"
TEXTURE = "textures/entity/atlas_finch.png"
CLIP_ID = "animation.atlas_finch.hover"
GEOMETRY = {"format_version": "1.12.0", "minecraft:geometry": [{
    "description": {"identifier": GEOMETRY_ID, "texture_width": 32, "texture_height": 32},
    "bones": [
        {"name": "wing", "parent": "body", "pivot": [3, 9, 0], "rotation": [0, 0, 10],
         "cubes": [{"origin": [3, 8, -2], "size": [5, 2, 4], "uv": [0, 12], "mirror": True,
                    "pivot": [3, 9, 0], "rotation": [0, 15, 0], "inflate": 0.25}]},
        {"name": "body", "pivot": [0, 8, 0],
         "cubes": [{"origin": [-3, 2, -3], "size": [6, 9, 6], "uv": [0, 0]}]},
    ],
}]}
ANIMATIONS = {"format_version": "1.8.0", "animations": {CLIP_ID: {
    "loop": True, "animation_length": 2, "bones": {
        "wing": {"rotation": {"0": [0, 0, -30], "1": {"pre": [20, 30, 30], "post": [30, 20, 40]},
                              "2": [0, 0, -30]}, "scale": [1, 0.8, 1]},
        "body": {"position": {"0": [0, 0, 0], "1": [2, 4, 1], "2": [0, 0, 0]}},
    },
}}}


def _png():
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data)))
    rows = b"".join(b"\0" + b"".join(
        bytes((20, 170, 230) if (x // 4 + y // 4) % 2 else (250, 110, 28))
        for x in range(32)) for y in range(32))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 32, 32, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def _json(root, name, data):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def fixture(root):
    _json(root, "manifest.json", {"format_version": 2, "header": {"name": "Atlas Finch",
          "uuid": "8eb93973-c138-4ee2-b104-53164c0c6001", "version": [1, 0, 0]},
          "modules": [{"type": "resources"}]})
    _json(root, "models/entity/finch.geo.json", GEOMETRY)
    _json(root, "animations/finch.animation.json", ANIMATIONS)
    _json(root, "animation_controllers/finch.json", {"animation_controllers": {"controller.animation.unused": {}}})
    _json(root, "scripts/unused.json", {"unrelated": True})
    texture = root / TEXTURE
    texture.parent.mkdir(parents=True)
    texture.write_bytes(_png())
    texture.with_name("unrelated.png").write_bytes(b"do not copy")
    return root


class NativeEntityTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        fence = Path(scratch.name)
        self.input = fixture(fence / "input")
        self.output = fence / "project"
        self.resources = self.output / "src/generated/main/resources"

    def run_generator(self, clip=CLIP_ID, texture=TEXTURE, output=None):
        return entity_native.generate(self.input, self.output if output is None else output,
                                      GEOMETRY_ID, texture, clip)

    def reject(self, message, **kwargs):
        with self.assertRaisesRegex(InputError, message):
            self.run_generator(**kwargs)
        self.assertFalse(self.output.exists())

    def test_project_contains_only_selected_render_data(self):
        report = self.run_generator()
        self.assertEqual(json.loads(json.dumps(report)), report)
        self.assertEqual(report["status"], "generated")
        self.assertEqual(report["entity_id"], "bedrock_port_generated:preview")
        self.assertEqual(report["geometry"]["id"], GEOMETRY_ID)
        self.assertEqual(report["clip"]["id"], CLIP_ID)
        self.assertEqual(report["texture"]["source"], TEXTURE)
        self.assertEqual(report["client_validation"], "not_run")
        self.assertEqual(report["whole_addon"], "not_converted")
        self.assertEqual({p.relative_to(self.resources).as_posix() for p in self.resources.rglob("*") if p.is_file()}, {
            "fabric.mod.json", "assets/bedrock_port_generated/textures/entity/preview.png",
            "assets/bedrock_port_generated/entity/preview.json",
        })
        self.assertEqual((self.resources / "assets/bedrock_port_generated/textures/entity/preview.png").read_bytes(), _png())
        metadata = json.loads((self.resources / "fabric.mod.json").read_text(encoding="utf-8"))
        self.assertEqual(metadata["entrypoints"], {"main": ["bedrockport.entitypreview.PreviewMod"],
                                                  "client": ["bedrockport.entitypreview.PreviewClient"]})
        data = json.loads((self.resources / "assets/bedrock_port_generated/entity/preview.json").read_text(encoding="utf-8"))
        root, wing = data["model"]["bones"]
        self.assertEqual((root["name"], wing["parent"], wing["pivot"]), ("body", "body", [-3, -1, 0]))
        self.assertEqual(wing["cubes"][0]["rotation"], [0, -15, 0])
        self.assertEqual(data["clip"]["bones"]["wing"]["rotation"]["keyframes"][1],
                         {"time_seconds": 1, "pre": [20, 30, 30], "post": [30, 20, 40]})

    def test_optional_clip_leaves_static_pose_and_does_not_read_other_clips(self):
        (self.input / "animations/finch.animation.json").write_text("not JSON", encoding="utf-8")
        report = self.run_generator(clip=None)
        self.assertIsNone(report["clip"])
        data = json.loads((self.resources / "assets/bedrock_port_generated/entity/preview.json").read_text(encoding="utf-8"))
        self.assertIsNone(data["clip"])

    def test_missing_and_duplicate_matches(self):
        self.reject("clip .* not found", clip="animation.unrelated")
        self.reject("texture .* not found", texture="textures/entity/other.png")
        _json(self.input, "animations/duplicate.json", ANIMATIONS)
        self.reject("duplicate clip")
        alternate = json.loads(json.dumps(GEOMETRY))
        alternate["minecraft:geometry"][0]["description"]["identifier"] = GEOMETRY_ID.upper()
        _json(self.input, "models/entity/duplicate.geo.json", alternate)
        self.reject("duplicate geometry")

    def test_duplicate_texture_across_resource_manifest_roots(self):
        other = self.input / "other"
        manifest = json.loads((self.input / "manifest.json").read_bytes())
        manifest["header"]["uuid"] = "8eb93973-c138-4ee2-b104-53164c0c6002"
        _json(other, "manifest.json", manifest)
        texture = other / TEXTURE
        texture.parent.mkdir(parents=True)
        texture.write_bytes(_png())
        self.reject("duplicate texture")

    def test_accepts_archived_resource_root_and_selects_only_requested_entries(self):
        model = {**GEOMETRY, "minecraft:geometry": [*GEOMETRY["minecraft:geometry"], {
            "description": {"identifier": "geometry.unrelated"}, "unsupported": "not selected",
        }]}
        _json(self.input, "models/entity/finch.geo.json", model)
        _json(self.input, "animations/finch.animation.json", {**ANIMATIONS, "animations": {
            **ANIMATIONS["animations"], "animation.unrelated": {"unsupported": "not selected"},
        }})
        archive_path = self.input.with_suffix(".mcpack")
        with ZipFile(archive_path, "w") as archive:
            for path in self.input.rglob("*"):
                if path.is_file():
                    archive.write(path, path.relative_to(self.input))
        self.input = archive_path
        self.assertEqual(self.run_generator()["clip"]["id"], CLIP_ID)

    def test_reject_unsupported_selected_model_and_clip(self):
        self.reject("controller playback is unsupported", clip="controller.animation.unused")
        _json(self.input, "animations/finch.animation.json", {"animations": {CLIP_ID: {"bones": {"unmatched": {}}}}})
        self.reject("unknown model bone 'unmatched'")
        _json(self.input, "animations/finch.animation.json", {"animations": {CLIP_ID: {
            "bones": {"wing": {"rotation": [0, "query.age", 0]}}}}})
        self.reject("MoLang expressions are unsupported")
        model = json.loads(json.dumps(GEOMETRY))
        model["minecraft:geometry"][0]["bones"][0]["cubes"][0]["uv"] = {"north": {"uv": [0, 0]}}
        _json(self.input, "models/entity/finch.geo.json", model)
        self.reject("expected an array", clip=None)

    def test_output_must_be_new_and_outside_input(self):
        self.output.mkdir()
        with self.assertRaisesRegex(InputError, "requires a new output directory"):
            self.run_generator()
        self.assertEqual(list(self.output.iterdir()), [])
        with self.assertRaisesRegex(InputError, "input and output must not overlap"):
            self.run_generator(output=self.input / "project")
        self.assertFalse((self.input / "project").exists())
        with self.assertRaisesRegex(InputError, "unsafe output path"):
            self.run_generator(output=self.output / ".." / "project")
        with self.assertRaisesRegex(InputError, "unsafe path"):
            self.run_generator(output=self.output / "NUL")
        marker = self.output / ".bedrock-port-generated.json"
        marker.write_bytes(b"untouched")
        with self.assertRaisesRegex(InputError, "must not be inside a generated project"):
            self.run_generator(output=self.output / "nested")
        self.assertEqual(list(self.output.iterdir()), [marker])
        self.assertEqual(marker.read_bytes(), b"untouched")

    def test_preview_rejects_project_and_export_writes_at_or_below_it(self):
        self.run_generator()

        def snapshot(root):
            return {p.relative_to(root).as_posix(): p.read_bytes() if p.is_file() else None
                    for p in root.rglob("*")}

        before = snapshot(self.output)
        original_input = snapshot(self.input)
        refusal = (1, "", "error: output must not target an entity preview project or its subdirectories\n")
        for command, args in (
            ("export-models", ("--id", GEOMETRY_ID)),
            ("export-animations", ("--id", CLIP_ID)),
            ("export-structures", ()),
            ("generate-entity", ("--geometry", GEOMETRY_ID, "--texture", TEXTURE)),
            ("convert", ()),
        ):
            with self.subTest(command=command, destination="nested"):
                destination = self.resources / command
                result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", command,
                                         str(self.input), str(destination), *args],
                                        capture_output=True, text=True, encoding="utf-8")
                self.assertEqual((result.returncode, result.stdout, result.stderr), refusal)
                self.assertFalse(destination.exists())
                self.assertTrue(self.output.is_dir())
                self.assertEqual(snapshot(self.output), before)
                self.assertEqual(snapshot(self.input), original_input)

        result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", "convert",
                                 str(self.input), str(self.output)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual((result.returncode, result.stdout, result.stderr), refusal)
        self.assertTrue(self.output.is_dir())
        self.assertEqual(snapshot(self.output), before)
        self.assertEqual(snapshot(self.input), original_input)

    def test_texture_must_be_safe_valid_and_match_atlas(self):
        self.reject("unsafe path", texture="textures/../atlas_finch.png")
        self.reject("texture path must", texture="models/entity/finch.geo.json")
        self.reject("invalid or unsupported static PNG", texture="textures/entity/unrelated.png")
        model = json.loads(json.dumps(GEOMETRY))
        model["minecraft:geometry"][0]["description"]["texture_width"] = 64
        _json(self.input, "models/entity/finch.geo.json", model)
        self.reject("texture dimensions .* do not match")
