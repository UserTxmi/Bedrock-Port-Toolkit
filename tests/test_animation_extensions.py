"""Hand-calculated pose oracles; no private add-on data."""

import copy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from bedrock_port.animation import parse_animations, sample_pose
from tests.test_animation import CLIP_ID, document, pose
from tests.test_entity_native import GEOMETRY_ID, TEXTURE, fixture


class AnimationExtensionTests(unittest.TestCase):
    def test_1_10_0_numeric_subset_keeps_the_1_8_0_track_contract(self):
        source = document(loop=True, animation_length=4, bones={"arm": {
            "position": {"1": {"pre": [2, 4, 6], "post": [6, 8, 10]}, "2": [10, 12, 14]},
            "rotation": [-15, 30, -60], "scale": 1.5,
        }})
        baseline = parse_animations(source)
        source["format_version"] = "1.10.0"
        before = copy.deepcopy(source)
        result = parse_animations(source)
        self.assertEqual(result, baseline)
        self.assertEqual(source, before)
        for time, position in ((0, (2, 4, 6)), (1, (6, 8, 10)), (1.5, (8, 10, 12)),
                               (3, (10, 12, 14)), (4, (2, 4, 6))):
            self.assertEqual(sample_pose(result[CLIP_ID], time), {
                "arm": pose(position, (-15, 30, -60), (1.5, 1.5, 1.5)),
            })

    def test_cli_consumers_preserve_numeric_payload_and_accept_bounded_waves(self):
        with TemporaryDirectory() as scratch:
            root = Path(scratch)
            pack = fixture(root / "pack")
            header = pack / "animations/finch.animation.json"
            source = document(animation_length=2, bones={"wing": {"position": {"0": [0, 0, 0], "2": [8, 4, -2]}}})
            source["format_version"] = "1.10.0"

            def snapshot():
                return {path.relative_to(pack): path.read_bytes() for path in pack.rglob("*") if path.is_file()}

            def run(command, dest, *args):
                before = snapshot()
                result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", command,
                                         str(pack), str(dest), *args], text=True, capture_output=True, encoding="utf-8")
                self.assertEqual(snapshot(), before)
                return result

            header.write_text(json.dumps(source), encoding="utf-8")
            exported = root / "exported"
            result = run("export-animations", exported, "--sample", "0.5")
            self.assertEqual((result.returncode, result.stderr), (0, ""))
            self.assertEqual([row["id"] for row in json.loads(result.stdout)["selected"]], [CLIP_ID])
            artifact = json.loads((exported / f"{CLIP_ID}.json").read_bytes())
            self.assertEqual(artifact["samples"], [{"time_seconds": 0.5, "pose": {"wing": pose((2, 1, -0.5))}}])
            generated = root / "generated"
            args = ("--geometry", GEOMETRY_ID, "--texture", TEXTURE, "--clip", CLIP_ID)
            result = run("generate-entity", generated, *args)
            self.assertEqual((result.returncode, result.stderr), (0, ""))
            self.assertEqual(json.loads(result.stdout)["client_validation"], "not_run")
            payload = generated / "src/generated/main/resources/assets/bedrock_port_generated/entity/preview.json"
            self.assertEqual(json.loads(payload.read_bytes())["clip"], artifact["data"])

            clip = source["animations"][CLIP_ID]
            clip["loop"] = True
            clip["bones"]["wing"]["position"] = ["1 - math.sin(q.anim_time * 45 * 2) * 2", 4, -5]
            header.write_text(json.dumps(source), encoding="utf-8")
            wave_export = root / "wave-export"
            result = run("export-animations", wave_export, "--sample", "0", "--sample", "1",
                         "--sample", "2", "--sample", "3")
            self.assertEqual((result.returncode, result.stderr), (0, ""))
            report = json.loads(result.stdout)
            filename = f"{CLIP_ID}.json"
            provenance = {"source": "animations/finch.animation.json", "source_sha256": sha256(header.read_bytes()).hexdigest(),
                          "pack_uuid": "8eb93973-c138-4ee2-b104-53164c0c6001",
                          "entry": f"animations.{CLIP_ID}", "id": CLIP_ID}
            self.assertEqual((report["status"], report["selected"], report["unmatched"]),
                             ("partial", [dict(provenance, output=filename)], []))
            self.assertNotIn(CLIP_ID, [row["id"] for row in report["rejected"]])
            self.assertEqual({path.name for path in wave_export.iterdir()}, {filename})
            expected_clip = {"duration_seconds": 2, "loop": True, "bones": {"wing": {"position": {"vector": [
                {"op": "sin", "clock": "anim_time", "frequency": 90, "phase": 0, "amplitude": -2, "offset": 1},
                4, -5,
            ]}}}}
            self.assertEqual(json.loads((wave_export / filename).read_bytes()), {
                "id": CLIP_ID, "units": artifact["units"], "data": expected_clip,
                "samples": [{"time_seconds": time, "pose": {"wing": pose((x, 4, -5))}}
                            for time, x in ((0, 1), (1, -1), (2, 1), (3, -1))],
            })
            wave_preview = root / "wave-preview"
            result = run("generate-entity", wave_preview, *args)
            self.assertEqual((result.returncode, result.stderr), (0, ""))
            self.assertEqual(json.loads(result.stdout)["client_validation"], "not_run")
            self.assertEqual(json.loads((wave_preview / payload.relative_to(generated)).read_bytes())["clip"], expected_clip)

            # A valid wave in another component must not let an unsupported entity query through.
            clip["bones"]["wing"]["position"][1] = "math.sin(q.body_y_rotation * 90)"
            header.write_text(json.dumps(source), encoding="utf-8")
            provenance["source_sha256"] = sha256(header.read_bytes()).hexdigest()
            reason = f"{CLIP_ID}.bones.wing.position[1]: MoLang expressions are unsupported"
            rejected_export = root / "rejected-export"
            result = run("export-animations", rejected_export, "--id", CLIP_ID, "--sample", "1")
            self.assertEqual((result.returncode, result.stderr), (0, ""))
            report = json.loads(result.stdout)
            self.assertEqual((report["status"], report["selected"], report["requested"], report["unmatched"]),
                             ("no_artifacts", [], [CLIP_ID], []))
            self.assertEqual([row for row in report["rejected"] if row["id"] == CLIP_ID],
                             [dict(provenance, reason=reason)])
            self.assertFalse(rejected_export.exists())
            rejected_preview = root / "rejected-preview"
            result = run("generate-entity", rejected_preview, *args)
            self.assertEqual((result.returncode, result.stdout, result.stderr),
                             (1, "", f"error: .:animations/finch.animation.json: {reason}\n"))
            self.assertFalse(rejected_preview.exists())

    def test_version_does_not_relax_clip_validation(self):
        cases = (
            ({"override_previous_animation": True}, ".override_previous_animation: custom timing, blending and events are unsupported"),
            ({"bones": {"arm": {"relative_to": {"rotation": "entity"}}}}, ".bones.arm.relative_to: unsupported transform channel"),
            ({"bones": {"arm": {"position": [0, "query.target_x_rotation", 0]}}}, ".bones.arm.position[1]: MoLang expressions are unsupported"),
        )
        for fields, error in cases:
            with self.subTest(error=error):
                source = document(**fields)
                source["format_version"] = "1.10.0"
                self.assert_rejected(source, CLIP_ID + error)

    def test_trig_normalizes_to_data_and_uses_wrapped_animation_seconds(self):
        source = document(animation_length=2, loop=True, bones={"arm": {
            "position": ["1 - Math.Sin(Q.Anim_Time * 45 * 2 + 0) * 2", 4, 5],
            "rotation": [0, "-math.cos(query.anim_time * 90 - 90)", 0],
            "scale": [1, "1 + math.sin(query.anim_time * 90) * 0.5", 1],
        }})
        before = copy.deepcopy(source)
        clip = json.loads(json.dumps(parse_animations(source, allow_time_expressions=True), allow_nan=False))[CLIP_ID]
        self.assertEqual(source, before)
        bone = clip["bones"]["arm"]
        self.assertEqual(bone["position"], {"vector": [
            {"op": "sin", "clock": "anim_time", "frequency": 90, "phase": 0, "amplitude": -2, "offset": 1}, 4, 5,
        ]})
        self.assertEqual(bone["rotation"], {"vector": [0,
            {"op": "cos", "clock": "anim_time", "frequency": 90, "phase": -90, "amplitude": -1, "offset": 0}, 0,
        ]})
        for time, x, y, stretch in ((-2, 1, 0, 1), (1, -1, -1, 1.5), (2, 1, 0, 1), (3, -1, -1, 1.5)):
            with self.subTest(time=time):
                result = sample_pose(clip, time)["arm"]
                expected = pose((x, 4, 5), (0, y, 0), (1, stretch, 1))
                for channel, values in expected.items():
                    for actual, value in zip(result[channel], values, strict=True):
                        self.assertAlmostEqual(actual, value, places=12)
        self.assert_rejected(source, f"{CLIP_ID}.bones.arm.position[0]: MoLang expressions are unsupported")

    def test_linear_expression_endpoints_use_current_explicit_age_not_key_time(self):
        source = document(loop=True, animation_length=4, bones={"arm": {"position": {
            "1": {"pre": ["2 + math.cos(query.life_time * 90)", 0, 0],
                  "post": ["4 + math.sin(query.life_time * 90) * 2", 0, 0]},
            "3": {"pre": ["10 + math.cos(q.life_time * 90) * 3", 0, 0], "post": [20, 0, 0]},
        }}})
        clip = parse_animations(source, allow_time_expressions=True)[CLIP_ID]
        for time, age, x in ((0, 4, 3), (1, 1, 6), (2, 1, 8), (2, 2, 5.5), (3, 1, 20), (6, 1, 8)):
            with self.subTest(time=time, age=age):
                self.assertEqual(sample_pose(clip, time, life_time_seconds=age), {"arm": pose((x, 0, 0))})
        for age in (None, -1, True, float('inf'), float('nan')):
            with self.subTest(age=age), self.assertRaisesRegex(ValueError, r"^life_time_seconds: expected finite nonnegative seconds$"):
                sample_pose(clip, 2, life_time_seconds=age)

    def test_scalar_scale_is_broadcast_but_other_scalar_expressions_are_not(self):
        value = "0.75 + math.cos(q.life_time * 90) * 0.25"
        source = document(loop=True, bones={"arm": {"scale": value}})
        clip = parse_animations(source, allow_time_expressions=True)[CLIP_ID]
        self.assertEqual(clip["duration_seconds"], 0)
        self.assertEqual(sample_pose(clip, 10, life_time_seconds=2), {"arm": pose(scale=(0.5, 0.5, 0.5))})
        with self.assertRaisesRegex(ValueError, r"^life_time_seconds: expression angle exceeds finite range$"):
            sample_pose(clip, 10, life_time_seconds=1e308)
        for channel in ("position", "rotation"):
            self.assert_rejected(document(bones={"arm": {channel: value}}),
                                 f"{CLIP_ID}.bones.arm.{channel}: MoLang expressions are unsupported",
                                 allow_time_expressions=True)

    def test_held_and_finished_clips_keep_animation_clock_and_neutral_rules(self):
        source = document(loop="hold_on_last_frame", animation_length=1, bones={"arm": {
            "position": ["math.sin(query.anim_time * 90) * 2", 0, 0],
            "rotation": ["math.cos(query.life_time * 90) * 4", 0, 0],
        }})
        clip = parse_animations(source, allow_time_expressions=True)[CLIP_ID]
        self.assertEqual(sample_pose(clip, 5, life_time_seconds=2), {"arm": pose((2, 0, 0), (-4, 0, 0))})
        source["animations"][CLIP_ID]["loop"] = False
        clip = parse_animations(source, allow_time_expressions=True)[CLIP_ID]
        self.assertEqual(sample_pose(clip, 2), {"arm": pose()})

    def test_rejects_outside_the_bounded_expression_grammar(self):
        for value in (
            "query.anim_time", "this", "v.age", "2", "return math.sin(q.anim_time * 3);",
            "math.cos(query.body_y_rotation * 4)", "math.sqrt(query.anim_time)",
            "math.sin(query.anim_time * 4) + math.sin(query.anim_time * 8)",
            "math.sin(query.anim_time * 4 * 2 * 3)", "math.sin(query.anim_time * 1e999)",
            "3e38 + math.sin(query.anim_time) * 3e38", "math.sin(" + ' ' * 200 + "query.anim_time)",
        ):
            with self.subTest(value=value):
                self.assert_rejected(document(animation_length=1, bones={"arm": {"position": [0, value, 0]}}),
                                     f"{CLIP_ID}.bones.arm.position[1]: MoLang expressions are unsupported",
                                     allow_time_expressions=True)
        for key, error in (("loop", "MoLang expressions are unsupported"),
                           ("animation_length", "MoLang expressions are unsupported"),
                           ("anim_time_update", "custom timing, blending and events are unsupported")):
            self.assert_rejected(document(**{key: "math.sin(q.anim_time * 3)"}), f"{CLIP_ID}.{key}: {error}",
                                 allow_time_expressions=True)

    def test_zero_animation_clock_without_keyframes_is_not_assumed(self):
        for fields in ({}, {"animation_length": 0}):
            self.assert_rejected(document(**fields, bones={"arm": {"position": ["math.sin(q.anim_time * 90)", 0, 0]}}),
                                 f"{CLIP_ID}: anim_time expressions require a positive animation duration",
                                 allow_time_expressions=True)

    def assert_rejected(self, source, message, **options):
        before = copy.deepcopy(source)
        with self.assertRaises(ValueError) as error:
            parse_animations(source, **options)
        self.assertEqual(str(error.exception), message)
        self.assertEqual(source, before)
