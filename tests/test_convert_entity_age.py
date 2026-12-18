"""Ordinary conversion admits only a qualified unconditional entity-age ramp."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from tests.auto_mob_probe import build
from tests.callback_probe import _ASSETS as MOON_ASSETS
from tests.fixtures import build as build_plain
from tests.test_convert_consumption import build_star
from tests.test_convert import snapshot
from tests.test_convert_mob import (
    BP, CLIENT, ENTITY, INIT, MANIFEST, MOB_FILES, MODEL, PACK,
    PREVIEW_MARKER, SOURCE_TEXTURE, TEXTURE, apply_json,
)


CLIP = "animation.hinge_probe.age"
ANIMATION = "rp/animations/age.animation.json"
ENTRYPOINTS = {"main": ["bedrockport.generated.GeneratedMod"],
               "client": ["bedrockport.generated.singlemob.PreviewClient"]}


def change_binding(addon, change):
    apply_json(addon / CLIENT, lambda doc: change(doc["minecraft:client_entity"]["description"]))


def change_clip(addon, change):
    apply_json(addon / ANIMATION, lambda doc: change(doc["animations"][CLIP]))


class OrdinaryAgeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        build(self.root / "input")
        self.animated = self.root / "input/animated"
        self.static = self.root / "input/static"
        self.project = self.root / "converted"

    def invoke(self, *args):
        run = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", *map(str, args)], capture_output=True)
        self.assertEqual((run.returncode, run.stderr), (0, b""))
        return json.loads(run.stdout)

    def convert(self, addon=None, output=None):
        return self.invoke("convert", addon or self.animated, output or self.project)

    def model(self):
        return json.loads((self.project / MODEL).read_bytes())

    def test_real_conversion_selects_only_active_linked_clip_in_ordinary_host(self):
        active = self.convert()
        self.assertEqual(active["counts"], {"planned": 1, "emitted": 1, "unsupported": 4})
        row, = (r for r in active["inventory"]["entries"] if r["type"] == "entity")
        self.assertEqual((row["id"], row["compatibility"], row["data"]["profile"]),
                         (ENTITY, "manual", "summonable_entity_age_mob"))
        data = row["data"]
        self.assertEqual((data["animation_policy"], data["runtime_validation"]), ("entity_age", "not_run"))
        self.assertEqual(data["client_binding"]["animations"], {"idle_age": CLIP, "slide": "animation.hinge_probe.slide"})
        self.assertEqual(data["client_binding"]["animate"], ["idle_age"])
        self.assertIn("unconditional scripts.animate alias 'idle_age'", data["animation_selection"])
        self.assertEqual(data["clip"]["id"], CLIP)
        self.assertEqual(data["clip"]["pack_uuid"], data["client_binding"]["pack_uuid"])
        self.assertEqual(data["clip"]["source"], "animations/age.animation.json")
        self.assertEqual(data["clip"]["source_sha256"], sha256((self.animated / ANIMATION).read_bytes()).hexdigest())
        self.assertEqual(json.loads((self.project / MANIFEST).read_bytes())["entrypoints"], ENTRYPOINTS)
        self.assertEqual((self.project / INIT).read_text().count(
            "new bedrockport.generated.singlemob.PreviewMod().onInitialize();"), 1)
        self.assertFalse((self.project / PREVIEW_MARKER).exists())
        self.assertEqual((self.project / TEXTURE).read_bytes(), (self.animated / SOURCE_TEXTURE).read_bytes())
        project = self.root / "specialist"
        self.invoke("generate-mob", self.animated, project, "--entity", ENTITY)
        specialist_model, = project.rglob("entity/preview.json")
        self.assertEqual(specialist_model.read_bytes(), (self.project / MODEL).read_bytes())
        first = snapshot(self.project)
        self.assertEqual(self.convert(), active)
        self.assertEqual(snapshot(self.project), first)

        static = self.convert(self.static)
        row, = (r for r in static["inventory"]["entries"] if r["type"] == "entity")
        self.assertEqual(row["data"]["animation_policy"], "static")
        self.assertEqual(row["data"]["client_binding"]["animations"], data["client_binding"]["animations"])
        self.assertNotIn("clip", row["data"])
        self.assertIsNone(self.model()["clip"])
        # Apart from the model's clip and the tool's ownership ledger, the
        # generated project must be byte-identical, including both entrypoints.
        second = snapshot(self.project)
        self.assertEqual(first.keys(), second.keys())
        changed = {k for k, raw in first.items() if second[k] != raw}
        self.assertEqual({k for k in changed if not k.startswith(".")}, {MODEL})

    def test_different_numeric_delta_and_alias_is_not_fixture_specific(self):
        change_binding(self.animated, lambda b: b["scripts"].update(animate=["slide"]))
        report = self.convert()
        row, = (r for r in report["inventory"]["entries"] if r["type"] == "entity")
        self.assertEqual(row["data"]["clip"]["id"], "animation.hinge_probe.slide")
        self.assertEqual(row["data"]["animation_policy"], "entity_age")  # not walk progress
        route = self.model()["clip"]["bones"]["stem"]["position"]["keyframes"]
        self.assertEqual(route[1]["post"], [4, 2, 3])

    def test_pair_and_light_qualified_unchanged_when_animating_the_mob(self):
        bundle, _ = build_plain(self.root / "combined")
        build_star(bundle / "Star")
        shutil.copytree(MOON_ASSETS / "fixture", bundle / "Moon")
        apply_json(bundle / "Logic/blocks/tile.json", lambda d: d["minecraft:block"]["components"].update(
            {"minecraft:light_emission": 11}))
        shutil.copytree(self.static, bundle / "Hinge")
        baseline = self.convert(bundle)
        ids = {e["id"] for e in baseline["emitted"]}
        self.assertTrue({ENTITY, "mechanic_probe:star_cracker", "callback_probe:moon_biscuit"} <= ids)
        first = snapshot(self.project)
        shutil.copyfile(self.animated / CLIENT, bundle / "Hinge" / CLIENT)
        animated = self.convert(bundle)
        self.assertEqual(animated["counts"], baseline["counts"])
        self.assertEqual({e["id"] for e in animated["emitted"]}, ids)
        self.assertEqual([r for r in animated["inventory"]["entries"] if r["id"] != ENTITY],
                         [r for r in baseline["inventory"]["entries"] if r["id"] != ENTITY])
        second = snapshot(self.project)
        self.assertEqual(first.keys(), second.keys())
        self.assertEqual({k for k, raw in first.items() if not k.startswith(".") and second[k] != raw}, {MODEL})

    def test_unsupported_cases_remove_old_owned_animation_without_emitting_static(self):
        mount = lambda p: apply_json(p / BP, lambda d: d["minecraft:entity"]["components"].update(
            {"minecraft:rideable": {"seat_count": 1, "seats": {"position": [0, 0, 0]}}}))
        cases = (
            ("conditional", lambda p: change_binding(p, lambda b: b["scripts"].update(
                animate=[{"idle_age": "query.is_moving"}]))),
            ("multiple", lambda p: change_binding(p, lambda b: b["scripts"].update(
                animate=["idle_age", "slide"]))),
            ("unknown_alias", lambda p: change_binding(p, lambda b: b["scripts"].update(animate=["missing"]))),
            ("ambiguous_alias", lambda p: change_binding(p, lambda b: b["animations"].update(IDLE_AGE=CLIP))),
            ("controller", lambda p: change_binding(p, lambda b: b["animations"].update(
                idle_age="controller.animation.hinge"))),
            ("missing_clip", lambda p: (p / ANIMATION).unlink()),
            ("duplicate_clip", lambda p: shutil.copy(p / ANIMATION, p / "rp/animations/second.json")),
            ("mount", mount),
            ("missing_link", lambda p: apply_json(p / PACK, lambda d: d.pop("dependencies"))),
            ("duplicate_client", lambda p: shutil.copy(p / CLIENT, p / "rp/entity/copy.entity.json")),
            ("unknown_bone", lambda p: change_clip(p, lambda c: c["bones"].update(
                other=c["bones"].pop("stem")))),
            ("multiple_bones", lambda p: change_clip(p, lambda c: c["bones"].update(
                ground={"position": {"0": [0, 0, 0], "1": [1, 0, 0]}}))),
            ("rotation", lambda p: change_clip(p, lambda c: c["bones"]["stem"].update(rotation=[0, 45, 0]))),
            ("scale", lambda p: change_clip(p, lambda c: c["bones"]["stem"].update(scale=2))),
            ("not_looping", lambda p: change_clip(p, lambda c: c.update(loop=False))),
            ("long_duration", lambda p: change_clip(p, lambda c: c.update(animation_length=2))),
            ("jump", lambda p: change_clip(p, lambda c: c["bones"]["stem"]["position"].update(
                {"1": {"pre": [8, -4, -2], "post": [9, -4, -2]}}))),
            ("wrong_interpolation", lambda p: change_clip(p, lambda c: c["bones"]["stem"]["position"].update(
                {"1": {"post": [8, -4, -2], "lerp_mode": "catmullrom"}}))),
            ("expressions", lambda p: change_clip(p, lambda c: c["bones"]["stem"]["position"].update(
                {"1": ["math.sin(query.anim_time * 360) * 8", -4, -2]}))),
            ("timing", lambda p: change_clip(p, lambda c: c.update(anim_time_update="query.life_time"))),
            ("constant", lambda p: change_clip(p, lambda c: c["bones"]["stem"].update(position=[8, -4, -2]))),
            ("extra_key", lambda p: change_clip(p, lambda c: c["bones"]["stem"]["position"].update(
                {"0.5": [2, 3, 5]}))),
            ("rest_only", lambda p: change_clip(p, lambda c: c["bones"]["stem"]["position"].update(
                {"1": [0, 0, 0]}))),
            ("starts_displaced", lambda p: change_clip(p, lambda c: c["bones"]["stem"]["position"].update(
                {"0": [1, 0, 0]}))),
        )
        for name, mutate in cases:
            with self.subTest(name=name):
                self.assertEqual(self.convert()["counts"]["emitted"], 1)
                addon = self.root / name
                shutil.copytree(self.animated, addon)
                mutate(addon)
                report = self.convert(addon)
                self.assertEqual(report["emitted"], [])
                row, = (r for r in report["inventory"]["entries"] if r["type"] == "entity")
                self.assertTrue(row["reason"])
                self.assertEqual(row["status"], "unsupported")
                self.assertTrue(MOB_FILES.isdisjoint(snapshot(self.project)))
                self.assertNotIn("client", json.loads((self.project / MANIFEST).read_bytes())["entrypoints"])
                self.assertNotIn("singlemob.PreviewMod", (self.project / INIT).read_text())
