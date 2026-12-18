"""An explicitly activated authored position ramp can play once and hold."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from bedrock_port.animation import sample_pose
from tests.behavior_probe import build as build_linked_hinge
from tests.test_convert import snapshot
from tests.test_convert_mob import (
    CLIENT, ENTITY, INIT, MANIFEST, MOB_FILES, MODEL, SOURCE_TEXTURE, TEXTURE, apply_json,
)


SOURCE_RP = Path(__file__).with_name("entity_client_assets") / "rp"
AGE_CLIP = "animations/hinge.animation.json"
CLIP_ID = "animation.hinge_probe.slide"


def hold_pack(root):
    build_linked_hinge(root)
    # The behavior fixture switches the authored preview to locomotion looping.
    # Restore the exact original, natively qualified visual asset without edits.
    shutil.copyfile(SOURCE_RP / AGE_CLIP, root / "rp" / AGE_CLIP)
    apply_json(root / CLIENT, lambda doc: doc["minecraft:client_entity"]["description"].update(
        scripts={"animate": ["slide"]}))


def change_clip(root, mutate):
    apply_json(root / "rp" / AGE_CLIP, lambda doc: mutate(doc["animations"][CLIP_ID]))


class OrdinaryAgeHoldTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.input = self.root / "input"
        self.output = self.root / "converted"
        hold_pack(self.input)

    def invoke(self, *args):
        run = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", *map(str, args)], capture_output=True)
        self.assertEqual((run.returncode, run.stderr), (0, b""))
        return json.loads(run.stdout)

    def convert(self):
        report = self.invoke("convert", self.input, self.output)
        entity, = [row for row in report["inventory"]["entries"] if row["type"] == "entity"]
        return report, entity

    def model(self):
        return json.loads((self.output / MODEL).read_bytes())

    def test_ordinary_host_uses_the_exact_explicitly_linked_authored_hold(self):
        report, row = self.convert()
        self.assertEqual(report["counts"], {"planned": 1, "emitted": 1, "unsupported": 3})
        self.assertEqual([entry["id"] for entry in report["emitted"]], [ENTITY])
        self.assertEqual(row["compatibility"], "manual")
        data = row["data"]
        self.assertEqual((data["profile"], data["animation_policy"], data["animation_completion"]),
                         ("summonable_entity_age_hold_mob", "entity_age", "hold_on_last_frame"))
        self.assertEqual(data["runtime_validation"], "not_run")
        self.assertIn("holds its final pose", str(row["limitations"]))
        self.assertEqual(data["client_binding"]["animate"], ["slide"])
        self.assertEqual((data["clip"]["id"], data["clip"]["source"]), (CLIP_ID, AGE_CLIP))
        self.assertEqual(data["clip"]["source_sha256"], sha256((SOURCE_RP / AGE_CLIP).read_bytes()).hexdigest())
        self.assertEqual((self.output / TEXTURE).read_bytes(), (self.input / SOURCE_TEXTURE).read_bytes())
        manifest = json.loads((self.output / MANIFEST).read_bytes())
        self.assertEqual(manifest["entrypoints"], {"main": ["bedrockport.generated.GeneratedMod"],
                                                  "client": ["bedrockport.generated.singlemob.PreviewClient"]})
        self.assertEqual(manifest["depends"]["minecraft"], "26.3")
        self.assertEqual((self.output / INIT).read_text().count(
            "new bedrockport.generated.singlemob.PreviewMod().onInitialize();"), 1)
        specialist = self.root / "specialist"
        self.invoke("generate-entity", self.input / "rp", specialist, "--geometry", "geometry.hinge_probe",
                    "--texture", "textures/entity/hinge.png", "--clip", CLIP_ID)
        expected, = specialist.rglob("entity/preview.json")
        self.assertEqual(expected.read_bytes(), (self.output / MODEL).read_bytes())
        first = snapshot(self.output)
        self.assertEqual(self.convert()[0], report)
        self.assertEqual(snapshot(self.output), first)

    def test_hold_keeps_end_pose_after_tick_20_but_loop_wraps_and_false_is_not_admitted(self):
        self.convert()
        hold = self.model()["clip"]
        self.assertEqual(hold["loop"], "hold_on_last_frame")
        for tick, expected in ((0, [0, 0, 0]), (10, [2, 1, 1.5]), (20, [4, 2, 3]),
                               (25, [4, 2, 3]), (60, [4, 2, 3])):
            with self.subTest(tick=tick):
                self.assertEqual(sample_pose(hold, tick / 20)["stem"]["position"], expected)

        change_clip(self.input, lambda clip: clip.update(loop=True))
        _, row = self.convert()
        self.assertEqual(row["data"]["profile"], "summonable_entity_age_mob")
        self.assertNotIn("animation_completion", row["data"])
        loop = self.model()["clip"]
        self.assertIs(loop["loop"], True)
        self.assertEqual(sample_pose(loop, 25 / 20)["stem"]["position"], [1, 0.5, 0.75])

        change_clip(self.input, lambda clip: clip.update(loop=False))
        report, row = self.convert()
        self.assertEqual(report["emitted"], [])
        self.assertIn("loop true or hold_on_last_frame", row["reason"])
        self.assertTrue(MOB_FILES.isdisjoint(snapshot(self.output)))
        self.assertNotIn("client", json.loads((self.output / MANIFEST).read_bytes())["entrypoints"])

    def test_no_activation_does_not_invent_playback(self):
        apply_json(self.input / CLIENT, lambda doc: doc["minecraft:client_entity"]["description"].pop("scripts"))
        _, row = self.convert()
        self.assertEqual(row["data"]["client_binding"]["animations"], {"slide": CLIP_ID})
        self.assertEqual(row["data"]["animation_policy"], "static")
        self.assertIsNone(self.model()["clip"])

    def test_hold_does_not_widen_track_shape_or_resolve_conditional_activation(self):
        cases = (
            ("long", lambda root: change_clip(root, lambda clip: clip.update(animation_length=2))),
            ("rotation", lambda root: change_clip(root, lambda clip: clip["bones"]["stem"].update(rotation=[0, 45, 0]))),
            ("constant", lambda root: change_clip(root, lambda clip: clip["bones"]["stem"].update(position=[0, 1, 2]))),
            ("jump", lambda root: change_clip(root, lambda clip: clip["bones"]["stem"]["position"].update(
                {"1": {"pre": [4, 2, 3], "post": [5, 2, 3]}}))),
            ("timing", lambda root: change_clip(root, lambda clip: clip.update(anim_time_update="query.life_time"))),
            ("wave", lambda root: change_clip(root, lambda clip: clip["bones"]["stem"]["position"].update(
                {"1": ["math.sin(query.anim_time * 360) * 4", 2, 3]}))),
            ("conditional", lambda root: apply_json(root / CLIENT, lambda doc:
                doc["minecraft:client_entity"]["description"]["scripts"].update(
                    animate=[{"slide": "query.is_moving"}]))),
        )
        for name, mutate in cases:
            with self.subTest(name=name):
                baseline = self.root / f"saved-{name}"
                shutil.copytree(self.input, baseline)
                self.assertEqual(self.convert()[0]["counts"]["emitted"], 1)
                mutate(self.input)
                report, row = self.convert()
                self.assertEqual(report["emitted"], [])
                self.assertEqual(row["status"], "unsupported")
                self.assertTrue(row["reason"])
                self.assertTrue(MOB_FILES.isdisjoint(snapshot(self.output)))
                shutil.rmtree(self.input)
                baseline.rename(self.input)
