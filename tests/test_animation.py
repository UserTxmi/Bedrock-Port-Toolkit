"""Independent Bedrock-local pose oracles using original animation data."""

import copy
from hashlib import sha256
import json
import math
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from bedrock_port.animation import parse_animations, sample_pose
from tests.test_entity_native import GEOMETRY_ID, TEXTURE, fixture


CLIP_ID = "animation.probe.fold"
VERSION_ERROR = 'format_version: expected "1.8.0" or "1.10.0"'
ID_ERROR = "clip ID must be a nonempty animation.* identifier"


def document(**clip):
    return {"format_version": "1.8.0", "animations": {CLIP_ID: clip}}


def pose(position=(0, 0, 0), rotation=(0, 0, 0), scale=(1, 1, 1)):
    return {"position": list(position), "rotation": list(rotation), "scale": list(scale)}


class AnimationTests(unittest.TestCase):
    def test_rejects_explicit_invalid_format_versions_and_clip_ids(self):
        cases = [({"format_version": version, "animations": {CLIP_ID: {}}}, VERSION_ERROR)
                 for version in ({}, "198.0.0", [1, 8, 0], 1, True, None)]
        cases += [({"format_version": "1.8.0", "animations": {identifier: {}}}, ID_ERROR)
                  for identifier in ("probe.fold", "animation.", "animation. ", "animation.probe..fold", 1)]
        for source, expected in cases:
            with self.subTest(source=source):
                before = copy.deepcopy(source)
                with self.assertRaises(ValueError) as error:
                    parse_animations(source)
                self.assertEqual(str(error.exception), expected)
                self.assertEqual(source, before)

    def test_cli_rejects_bad_animation_headers_and_ids_without_artifacts(self):
        cases = (({}, CLIP_ID, VERSION_ERROR), ("198.0.0", CLIP_ID, VERSION_ERROR),
                 ("1.8.0", "probe.fold", ID_ERROR))
        with TemporaryDirectory() as scratch:
            root = Path(scratch).resolve()
            source = fixture(root / "pack")
            relative = "animations/finch.animation.json"
            controller = "animation_controllers/finch.json"
            controller_row = {"source": controller, "pack_uuid": "8eb93973-c138-4ee2-b104-53164c0c6001",
                              "source_sha256": sha256((source / controller).read_bytes()).hexdigest(),
                              "entry": "animation_controllers.controller.animation.unused",
                              "id": "controller.animation.unused", "reason": "controller playback is unsupported"}

            def snapshot():
                return {file.relative_to(source): file.read_bytes()
                        for file in source.rglob("*") if file.is_file()}

            def run(command, output, *args):
                result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", command,
                                         str(source), str(output), *args], capture_output=True,
                                        text=True, encoding="utf-8")
                self.assertFalse(output.exists())
                self.assertEqual(snapshot(), before)
                return result.returncode, result.stdout, result.stderr

            for index, (version, identifier, reason) in enumerate(cases):
                with self.subTest(command="export-animations", version=version, identifier=identifier):
                    raw = json.dumps({"format_version": version, "animations": {identifier: {}}}).encode("utf-8")
                    (source / relative).write_bytes(raw)
                    before = snapshot()
                    exported = run("export-animations", root / f"export-{index}", "--id", identifier)
                    report = {"mode": "animations_only", "status": "no_artifacts", "whole_addon": "not_converted",
                              "parity": "not_verified", "selected": [], "requested": [identifier], "unmatched": [],
                              "rejected": [controller_row, {"source": relative, "pack_uuid": controller_row["pack_uuid"],
                                           "source_sha256": sha256(raw).hexdigest(), "entry": f"animations.{identifier}",
                                           "id": identifier, "reason": reason}]}
                    self.assertEqual(exported, (0, json.dumps(report, indent=2, sort_keys=True) + "\n", ""))
                with self.subTest(command="generate-entity", version=version, identifier=identifier):
                    generated = run("generate-entity", root / f"generated-{index}", "--geometry", GEOMETRY_ID,
                                    "--texture", TEXTURE, "--clip", identifier)
                    context = f".:{relative}: " if reason == VERSION_ERROR else ""
                    self.assertEqual(generated, (1, "", f"error: {context}{reason}\n"))

    def test_constants_defaults_and_exact_bone_names_survive_json_roundtrip(self):
        source = document(bones={"Main.Left": {"position": [2, -3, 4], "scale": 0.5},
                                 "main.left": {"rotation": [-10, 20, -30]}, "empty": {}})
        before = copy.deepcopy(source)
        clips = parse_animations(source)
        self.assertEqual(clips, {CLIP_ID: {"duration_seconds": 0, "loop": False, "bones": {
            "Main.Left": {"position": {"vector": [2, -3, 4]}, "scale": {"vector": [0.5, 0.5, 0.5]}},
            "main.left": {"rotation": {"vector": [-10, 20, -30]}}, "empty": {},
        }}})
        clip = json.loads(json.dumps(clips, allow_nan=False))[CLIP_ID]
        expected = {"Main.Left": pose((2, -3, 4), scale=(0.5, 0.5, 0.5)),
                    "main.left": pose(rotation=(-10, 20, -30)), "empty": pose()}
        for time in (-10, 0, 10):
            self.assertEqual(sample_pose(clip, time), expected)
        sample_pose(clip, 0)["Main.Left"]["position"][0] = 100
        self.assertEqual(sample_pose(clip, 0), expected)
        self.assertEqual(source, before)

    def test_timestamp_order_duration_and_linear_boundary_oracles(self):
        source = document(bones={"wing": {
            "position": {"2": [10, 4, -6], "0.5": [2, -4, 6]},
            "rotation": {"2": [8, 20, 180], "0": [0, -20, -180]},
            "scale": {"0": 1, "2": [3, 5, 7]},
        }})
        clip = parse_animations(source)[CLIP_ID]
        self.assertEqual(clip["duration_seconds"], 2)
        self.assertEqual(clip["bones"]["wing"]["position"], {
            "interpolation": "linear", "keyframes": [
                {"time_seconds": 0.5, "pre": [2, -4, 6], "post": [2, -4, 6]},
                {"time_seconds": 2, "pre": [10, 4, -6], "post": [10, 4, -6]},
            ],
        })
        for time, expected in (
            (-1, pose((2, -4, 6), (0, -20, -180))),
            (0.5, pose((2, -4, 6), (2, -10, -90), (1.5, 2, 2.5))),
            (1.25, pose((6, 0, 0), (5, 5, 45), (2.25, 3.5, 4.75))),
            (2, pose((10, 4, -6), (8, 20, 180), (3, 5, 7))),
            (2.25, pose()),
        ):
            with self.subTest(time=time):
                self.assertEqual(sample_pose(clip, time), {"wing": expected})

    def test_linear_pre_post_discontinuities(self):
        source = document(animation_length=4, loop="hold_on_last_frame", bones={"wing": {"position": {
            "1": {"pre": [-2, 0, 4], "post": [2, 8, 4]},
            "2": {"pre": [10, 4, -4], "post": [20, 0, -2], "lerp_mode": "linear"},
            "3": {"post": [24, 6, 6]},
        }}})
        clip = parse_animations(source)[CLIP_ID]
        for time, expected in ((0, (-2, 0, 4)), (1, (2, 8, 4)), (1.5, (6, 6, 0)), (2, (20, 0, -2)),
                               (2.5, (22, 3, 2)), (3, (24, 6, 6)), (4, (24, 6, 6)), (8, (24, 6, 6))):
            with self.subTest(time=time):
                self.assertEqual(sample_pose(clip, time), {"wing": pose(expected)})

    def test_repeat_wraps_at_clip_end_and_waits_through_tail(self):
        source = document(animation_length=4, loop=True, bones={"wing": {"position": {
            "0": [0, 0, 0], "2": [8, -4, 6],
        }}})
        clip = parse_animations(source)[CLIP_ID]
        for time, expected in ((-1, (0, 0, 0)), (1, (4, -2, 3)), (2, (8, -4, 6)), (3, (8, -4, 6)),
                               (4, (0, 0, 0)), (9, (4, -2, 3))):
            with self.subTest(time=time):
                self.assertEqual(sample_pose(clip, time), {"wing": pose(expected)})
        timeless = parse_animations(document(loop=True, bones={"wing": {"scale": 2}}))[CLIP_ID]
        self.assertEqual(sample_pose(timeless, 100), {"wing": pose(scale=(2, 2, 2))})

    def test_controller_and_molang_diagnostics_never_return_partial_clips(self):
        mixed = document(bones={"wing": {"rotation": [0, 1, 2]}})
        mixed["animation_controllers"] = {"controller.animation.probe": {"states": {}}}
        examples = [
            (mixed, "animation_controllers: controller playback is unsupported"),
            ({"animation_controllers": {"controller.animation.probe": {"states": {}}}},
             "animation_controllers: controller playback is unsupported"),
            (document(bones={"wing": {"position": [1, "query.anim_time", 3]}}),
             f"{CLIP_ID}.bones.wing.position[1]: MoLang expressions are unsupported"),
            (document(bones={"wing": {"scale": {"0": {"post": "2"}}}}),
             f"{CLIP_ID}.bones.wing.scale[0].post: MoLang expressions are unsupported"),
            (document(loop="query.is_alive", bones={}), f"{CLIP_ID}.loop: MoLang expressions are unsupported"),
            (document(anim_time_update="query.life_time", bones={}),
             f"{CLIP_ID}.anim_time_update: custom timing, blending and events are unsupported"),
            (document(blend_weight="query.ground_speed", bones={}),
             f"{CLIP_ID}.blend_weight: custom timing, blending and events are unsupported"),
            (document(sound_effects={"0": {"effect": "chime"}}, bones={}),
             f"{CLIP_ID}.sound_effects: custom timing, blending and events are unsupported"),
        ]
        for source, expected in examples:
            with self.subTest(expected=expected):
                before = copy.deepcopy(source)
                with self.assertRaises(ValueError) as error:
                    parse_animations(source)
                self.assertEqual(str(error.exception), expected)
                self.assertEqual(source, before)

    def test_rejects_unsupported_and_malformed_channels_and_timing(self):
        root = f"{CLIP_ID}.bones.wing.position"
        for track, path, reason in (
            ({"0": {"post": [0, 0, 0], "lerp_mode": "catmullrom"}}, f"{root}[0].lerp_mode", "only linear interpolation is supported"),
            ({"0": [0, 0, 0], "0.0": [1, 2, 3]}, root, "duplicate numeric keyframe timestamp"),
            ({"NaN": [0, 0, 0]}, f"{root}[NaN]", "invalid keyframe timestamp"),
            ({"0_1": [0, 0, 0]}, f"{root}[0_1]", "invalid keyframe timestamp"),
            ({"1e400": [0, 0, 0]}, f"{root}[1e400]", "invalid keyframe timestamp"),
            ({"-1": [0, 0, 0]}, f"{root}[-1]", "invalid keyframe timestamp"),
            ({"3": [0, 0, 0]}, f"{root}[3]", "keyframe exceeds animation_length"),
            ({"0": {"lerp_mode": "linear"}}, f"{root}[0]", "keyframe requires pre or post"),
            ({}, root, "expected a nonempty timestamp channel"),
            ([0, True, 0], f"{root}[1]", "expected a finite number within float32 range"),
            ([0, math.inf, 0], f"{root}[1]", "expected a finite number within float32 range"),
            ([0, 1e40, 0], f"{root}[1]", "expected a finite number within float32 range"),
            ([0, 0], root, "expected a numeric three-component vector"),
        ):
            with self.subTest(track=track):
                source = document(animation_length=2, bones={"wing": {"position": track}})
                before = copy.deepcopy(source)
                with self.assertRaises(ValueError) as error:
                    parse_animations(source)
                self.assertEqual(str(error.exception), f"{path}: {reason}")
                self.assertEqual(source, before)
        for source, expected in (
            (document(animation_length=-1, bones={}), f"{CLIP_ID}.animation_length: expected nonnegative seconds"),
            (document(loop=1, bones={}), f'{CLIP_ID}.loop: expected false, true, or "hold_on_last_frame"'),
            (document(bones={"wing": {"color": [0, 0, 0]}}), f"{CLIP_ID}.bones.wing.color: unsupported transform channel"),
        ):
            with self.subTest(source=source):
                with self.assertRaises(ValueError) as error:
                    parse_animations(source)
                self.assertEqual(str(error.exception), expected)

    def test_sampler_rejects_nonfinite_and_nonnumeric_time(self):
        clip = parse_animations(document(bones={"wing": {"scale": 2}}))[CLIP_ID]
        before = copy.deepcopy(clip)
        for time in (math.nan, math.inf, -math.inf, True, "1", 10**400):
            with self.subTest(time=time):
                with self.assertRaisesRegex(ValueError, r"^time_seconds: expected finite seconds$"):
                    sample_pose(clip, time)
                self.assertEqual(clip, before)
