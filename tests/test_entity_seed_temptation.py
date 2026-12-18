"""Bounded item lists from the documented Bedrock chicken temptation goal."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from bedrock_port import behavior_native, entity_goals
from tests.test_behavior_native import COMPONENTS, ENTITY_ID, GEOMETRY_ID, TEXTURE, _entity, trail_fixture

GOAL = "minecraft:behavior.tempt"
SEEDS = ["wheat_seeds", "beetroot_seeds", "melon_seeds", "pumpkin_seeds", "pitcher_pod", "torchflower_seeds"]


class SeedTemptationTests(unittest.TestCase):
    def test_generate_exact_vanilla_seed_list(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            inp = trail_fixture(root / "input")
            components = deepcopy(COMPONENTS)
            components[GOAL]["items"] = ["minecraft:" + SEEDS[0], *SEEDS[1:]]
            _entity(inp, components)
            report = behavior_native.generate_mob(inp, root / "out", ENTITY_ID, GEOMETRY_ID, TEXTURE)
            goal = next(g for g in report["goals"]["values"]["goals"] if g["kind"] == "tempt")
            self.assertEqual(goal["items"], sorted("minecraft:" + key for key in SEEDS))
            source = next((root / "out").rglob("PreviewMod.java")).read_text()
            predicate = " || ".join("item.is(Items." + key.upper() + ")" for key in sorted(SEEDS))
            self.assertIn("item -> " + predicate + ", false)", source)

    def test_singleton_compatibility_and_reject_invalid_lists(self):
        def normalize(items):
            return entity_goals.analyze_goals({GOAL: {"priority": 3, "items": items}})
        for key in ("wheat", *SEEDS):
            goal = normalize(["minecraft:" + key])["values"]["goals"][0]
            self.assertEqual(goal["item"], "minecraft:" + key)
            self.assertNotIn("items", goal)
        for bad in ([], None, "carrot", [["wheat_seeds"]], ["#minecraft:seeds"], ["mod:wheat_seeds"],
                    ["wheat", "minecraft:wheat"], ["wheat_seeds", "apple"], [dict(item="wheat_seeds")]):
            with self.subTest(bad=bad):
                self.assertIn(GOAL, normalize(bad)["rejected"])
