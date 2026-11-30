"""Original directed-UV plane and dual-clock clip for native Java previews."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tests.test_entity_native import CLIP_ID, GEOMETRY_ID, TEXTURE, _json, fixture


def extension_fixture(root):
    fixture(root)
    _json(root, "models/entity/finch.geo.json", {
        "format_version": "1.21.0", "minecraft:geometry": [{
            "description": {"identifier": GEOMETRY_ID, "texture_width": 32, "texture_height": 32},
            "bones": [{"name": "body", "pivot": [0, 8, 0], "rotation": [0, 0, 30], "cubes": [
                {"origin": [0, 8, 0], "size": [5.5, 4, 0], "pivot": [1, 8, 0], "rotation": [0, 20, 0],
                 "uv": {"north": {"uv": [12, 16], "uv_size": [-8, -6]},
                        "south": {"uv": [16, 0], "uv_size": [8, 6]},
                        "west": {"uv": [2, 3], "uv_size": [0, 4]}}},
                {"origin": [0, 0, 0], "size": [3, 4, 0], "uv": [0, 0]},
            ]}],
        }],
    })
    _json(root, "animations/finch.animation.json", {
        "format_version": "1.10.0", "animations": {CLIP_ID: {
            "loop": True, "animation_length": 1, "bones": {"body": {
                "position": {"0": {"pre": [-1, -1, -1], "post": ["math.sin(query.anim_time * 180) * 2", 0, 0]},
                             "1": {"pre": ["4 - math.cos(query.life_time * 180)", 0, 0]}},
                "rotation": [0, 0, "math.cos(q.life_time * 180) * 10"],
            }},
        }},
    })
    return root


class NativeExtensionTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name)
        self.input = extension_fixture(root / "input")
        self.output = root / "preview"

    def run_generator(self):
        return subprocess.run([sys.executable, "-B", "-m", "bedrock_port", "generate-entity",
                               str(self.input), str(self.output), "--geometry", GEOMETRY_ID,
                               "--texture", TEXTURE, "--clip", CLIP_ID],
                              capture_output=True, text=True, encoding="utf-8")

    def test_generated_project_has_directed_plane_and_clock_data(self):
        result = self.run_generator()
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        report = json.loads(result.stdout)
        self.assertEqual(report, {
            "status": "generated", "entity_id": "bedrock_port_generated:preview", "client_validation": "not_run",
            "whole_addon": "not_converted",
            "geometry": {"id": GEOMETRY_ID, "pack": ".", "source": "models/entity/finch.geo.json"},
            "clip": {"id": CLIP_ID, "pack": ".", "source": "animations/finch.animation.json"},
            "texture": {"pack": ".", "source": TEXTURE},
        })
        data = json.loads((self.output / "src/generated/main/resources/assets/bedrock_port_generated/entity/preview.json")
                          .read_text(encoding="utf-8"))
        plane, box = data["model"]["bones"][0]["cubes"]
        self.assertEqual(plane, {"origin": [-4.5, -4, 0], "size": [5.5, 4, 0], "pivot": [-1, 0, 0],
                                 "rotation": [0, -20, 0], "inflate": 0, "uv_mode": "faces",
                                 "faces": {"north": [12, 16, 4, 10], "south": [16, 0, 24, 6],
                                           "east": [2, 3, 2, 7]}})
        self.assertEqual((box["size"], box["uv"], box["mirror"]), ([3, 4, 0], [0, 0], False))
        position = data["clip"]["bones"]["body"]["position"]["keyframes"]
        self.assertEqual(position[0]["post"][0], {"op": "sin", "clock": "anim_time", "frequency": 180,
                                                  "phase": 0, "amplitude": 2, "offset": 0})
        self.assertEqual(position[1]["pre"][0], {"op": "cos", "clock": "life_time", "frequency": 180,
                                                 "phase": 0, "amplitude": -1, "offset": 4})

    def test_rejects_an_unsupported_expression_before_writing_project(self):
        _json(self.input, "animations/finch.animation.json", {"animations": {CLIP_ID: {
            "bones": {"body": {"position": [0, "math.sin(query.ground_speed)", 0]}}
        }}})
        result = self.run_generator()
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertEqual(result.stderr,
                         f"error: .:animations/finch.animation.json: {CLIP_ID}.bones.body.position[1]: "
                         "MoLang expressions are unsupported\n")
        self.assertFalse(self.output.exists())
