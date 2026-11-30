"""Public fixture and evidence contracts for native default animation playback."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tests.test_graph_probe import cli


MODULE = "tests.auto_mob_probe"
CLIENT = "rp/entity/hinge.entity.json"
ANIMATION = "rp/animations/age.animation.json"


class AutoMobProbeTests(unittest.TestCase):
    def test_build_and_generate_matched_pair_without_visual_flags(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            fixture = root / "fixture"
            self.assertEqual(cli(MODULE, "build", str(fixture)), (0, "", ""))

            def snapshot(pack):
                return {p.relative_to(pack).as_posix(): p.read_bytes() for p in pack.rglob("*") if p.is_file()}

            animated, static = (snapshot(fixture / mode) for mode in ("animated", "static"))
            self.assertEqual(animated.keys(), static.keys())
            self.assertEqual([path for path in animated if animated[path] != static[path]], [CLIENT])
            client = json.loads(animated[CLIENT])
            description = client["minecraft:client_entity"]["description"]
            self.assertEqual(description.pop("scripts"), {"animate": ["idle_age"]})
            self.assertEqual(client, json.loads(static[CLIENT]))
            self.assertEqual(description["animations"]["idle_age"], "animation.hinge_probe.age")
            animation = json.loads(animated[ANIMATION])["animations"]["animation.hinge_probe.age"]
            self.assertEqual(animation, {"animation_length": 1, "loop": True,
                "bones": {"stem": {"position": {"0": [0, 0, 0], "1": [8, -4, -2]}}}})
            for mode, policy, clip in (("animated", "entity_age", "animation.hinge_probe.age"),
                                      ("static", "static", None)):
                status, stdout, stderr = cli("bedrock_port", "generate-mob", str(fixture / mode),
                                              str(root / mode), "--entity", "behavior_probe:hinge")
                self.assertEqual((status, stderr), (0, ""))
                report = json.loads(stdout)
                self.assertEqual((report["animation_policy"], report["geometry"]["id"],
                                  report["clip"] and report["clip"]["id"]),
                                 (policy, "geometry.hinge_probe", clip))
            self.assertEqual(cli(MODULE, "build", str(fixture)),
                             (1, "", "auto mob probe: destination already exists\n"))
            self.assertEqual((snapshot(fixture / "animated"), snapshot(fixture / "static")), (animated, static))

    def test_check_requires_stationary_native_draws_in_both_cycles_and_static_control(self):
        animated = [dict(age=age, speed=0, walk=0, x=x, y=y, z=z) for age, x, y, z in (
            (5, -3, -7, -0.5), (15, -7, -5, -1.5), (30, -5, -6, -1))]
        static = [dict(age=age, speed=0, walk=0, x=-1, y=-8, z=0) for age in (6, 14, 31)]
        with TemporaryDirectory() as directory:
            pose, control = (Path(directory) / name for name in ("animated.json", "static.json"))
            for rows, controls, error in (
                (animated, static, None),
                (animated[:-1], static, "animated: expected three draw samples"),
                (animated, static[:-1], "static: expected three draw samples"),
                ([dict(animated[0], age=10), *animated[1:]], static, "animated: unexpected draw age"),
                ([dict(animated[0], speed=0.1), *animated[1:]], static, "animated: draw was not at rest"),
                ([dict(animated[0], walk=1), *animated[1:]], static, "animated: draw was not at rest"),
                (static, static, "animated: pose differs at age 6"),
                ([*animated[:2], dict(animated[2], x=-9, y=-4, z=-2)], static, "animated: pose differs at age 30"),
                (animated, animated, "static: pose differs at age 5"),
            ):
                with self.subTest(error=error):
                    pose.write_text(json.dumps(rows), encoding="utf-8")
                    control.write_text(json.dumps(controls), encoding="utf-8")
                    before = (pose.read_bytes(), control.read_bytes())
                    expected = ((1, "", f"auto mob probe: {error}\n") if error else
                                (0, "auto mob probe: three entity-age poses and three static controls verified\n", ""))
                    self.assertEqual(cli(MODULE, "check", str(pose), str(control)), expected)
                    self.assertEqual((pose.read_bytes(), control.read_bytes()), before)
                    self.assertEqual(set(Path(directory).iterdir()), {pose, control})
