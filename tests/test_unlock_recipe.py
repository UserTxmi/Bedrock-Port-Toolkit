import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tests.advanced_fixture import build
from tests.fixtures import _bytes, _pack


class UnlockRecipeTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.source = build(self.root)
        self.output = self.root / "fabric"
        self.resources = self.output / "src/generated/main/resources/data/enamelworks"

    def write_recipe(self, name, kind="shapeless", **body):
        path = self.source / "Logic/recipes" / f"{name}.json"
        path.write_text(json.dumps({"format_version": "1.26.0", f"minecraft:recipe_{kind}": {
            "description": {"identifier": f"enamelworks:{name}"}, **body,
        }}), encoding="utf-8")

    def shapeless(self, name, ingredient="minecraft:black_dye", **fields):
        body = {"tags": ["crafting_table"], "ingredients": [{"item": "enamelworks:chip"}, {"item": ingredient}],
                "result": {"item": "enamelworks:tile"}, "unlock": [{"item": "enamelworks:chip"}]}
        self.write_recipe(name, **(body | fields))

    def cli(self, command, *args):
        result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", command,
                                 str(self.source), *map(str, args)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        report = json.loads(result.stdout)
        self.assertEqual(result.stdout, json.dumps(report, indent=2, sort_keys=True) + "\n")
        return report

    def recipe_resources(self, name):
        return (self.resources / f"recipe/{name}.json", self.resources / f"advancement/recipes/{name}.json")

    def verify_conversion(self):
        snapshot = self.snapshot(self.source)
        inspect = self.cli("inspect")
        convert = self.cli("convert", self.output)
        self.assertEqual(inspect, convert["inventory"])
        self.assertEqual(snapshot, self.snapshot(self.source))
        return ({row["id"].split(":")[1]: row for row in inspect["entries"]},
                {row["id"].split(":")[1]: row for row in convert["emitted"]}, convert["counts"])

    def snapshot(self, root):
        return {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}

    def shaped(self, name, **fields):
        self.write_recipe(name, kind="shaped", tags=["crafting_table"], pattern=["AA"],
                          key={"A": {"item": "enamelworks:chip"}},
                          result={"item": "enamelworks:tile"}, **fields)

    def assert_unlock(self, name, items):
        _, advancement = self.recipe_resources(name)
        self.assertEqual(json.loads(advancement.read_bytes()), {
            "parent": "minecraft:recipes/root",
            "criteria": {"has_item": {"trigger": "minecraft:inventory_changed",
                         "conditions": {"items": [{"items": items}]}}},
            "requirements": [["has_item"]], "rewards": {"recipes": [f"enamelworks:{name}"]},
        })

    def test_shaped_unlock_and_no_unlock_control(self):
        self.shaped("single", unlock=[{"item": "enamelworks:chip"}])
        self.shaped("alternatives", unlock=[{"item": "enamelworks:chip"}, {"item": "black_dye"}])
        self.shaped("control")
        entries, emitted, counts = self.verify_conversion()
        self.assertEqual(counts, {"emitted": 11, "planned": 11, "unsupported": 2})
        for name in ("single", "alternatives", "control"):
            self.assertEqual(entries[name]["compatibility"], "automatic")
            self.assertEqual(emitted[name], {"id": f"enamelworks:{name}", "type": "recipe_shaped"})
            recipe, _ = self.recipe_resources(name)
            self.assertEqual(json.loads(recipe.read_bytes()), {"type": "minecraft:crafting_shaped",
                             "pattern": ["AA"], "key": {"A": "enamelworks:chip"},
                             "result": {"id": "enamelworks:tile", "count": 1}})
        self.assert_unlock("single", ["enamelworks:chip"])
        self.assert_unlock("alternatives", ["enamelworks:chip", "minecraft:black_dye"])
        self.assertFalse(self.recipe_resources("control")[1].exists())

    def test_shapeless_unlock_preserves_crafting_and_emits_advancement(self):
        self.shapeless("vanilla_unlock", "black_dye", unlock=[{"item": "black_dye"}])
        entries, emitted, counts = self.verify_conversion()
        self.assertEqual(counts, {"emitted": 9, "planned": 9, "unsupported": 2})
        self.assertEqual(entries["vanilla_unlock"]["compatibility"], "automatic")
        self.assertEqual(emitted["vanilla_unlock"], {"id": "enamelworks:vanilla_unlock", "type": "recipe_shapeless"})
        recipe, _ = self.recipe_resources("vanilla_unlock")
        self.assertEqual(json.loads(recipe.read_bytes()), {"type": "minecraft:crafting_shapeless",
                         "ingredients": ["enamelworks:chip", "minecraft:black_dye"],
                         "result": {"id": "enamelworks:tile", "count": 1}})
        self.assert_unlock("vanilla_unlock", ["minecraft:black_dye"])
        self.assertEqual(self.verify_conversion()[2], counts)

    def test_manual_advancement_collision_is_atomic(self):
        self.shaped("control")
        self.verify_conversion()
        manual = self.output / "src/main/resources/data/enamelworks/Advancement/Recipes/control.json"
        manual.parent.mkdir(parents=True)
        manual.write_text("{}", encoding="utf-8")
        before = self.snapshot(self.output)
        self.shaped("control", unlock=[{"item": "enamelworks:chip"}])
        source = self.snapshot(self.source)
        result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", "convert",
                                 str(self.source), str(self.output)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual((result.returncode, result.stdout, result.stderr), (
            1, "", "error: conflicting generated resource: 'src/main/resources/data/enamelworks/Advancement/Recipes/control.json'\n"))
        self.assertEqual(self.snapshot(self.output), before)
        self.assertEqual(self.snapshot(self.source), source)

    def test_unknown_vanilla_and_oversized_result_do_not_emit(self):
        self.shapeless("stack", result={"item": "minecraft:black_dye", "count": 64})
        _, emitted, before_counts = self.verify_conversion()
        self.assertIn("stack", emitted)
        before_output = self.snapshot(self.output)
        self.shapeless("unknown", "minecraft:unregistered_test_item")
        self.shapeless("oversized", result={"item": "minecraft:black_dye", "count": 65})
        entries, emitted, counts = self.verify_conversion()
        self.assertEqual(counts, before_counts | {"unsupported": before_counts["unsupported"] + 2})
        self.assertEqual(json.loads(self.recipe_resources("stack")[0].read_bytes())["result"],
                         {"id": "minecraft:black_dye", "count": 64})
        self.assertEqual(self.snapshot(self.output), before_output)
        for name, reason in [("unknown", "unresolved item: minecraft:unregistered_test_item"),
                             ("oversized", "result count must be an integer from 1 to the target stack limit")]:
            row = entries[name]
            self.assertEqual((row["status"], row["compatibility"], row["reason"]), ("unsupported", "unsupported", reason))
            self.assertNotIn(name, emitted)

    def test_invalid_unlock_never_emits(self):
        self.verify_conversion()
        before = self.snapshot(self.output)
        cases = {
            "unmapped_unlock": ([{"item": "minecraft:unregistered_test_item"}],
                                "unresolved unlock item: minecraft:unregistered_test_item"),
            "malformed_unlock": ([{"item": []}], "invalid unlock item identifier"),
            "context_unlock": ({"context": "AlwaysUnlocked"}, "expected a nonempty unlock array"),
            "extra_unlock": ([{"item": "enamelworks:chip", "data": 0}], "expected a simple item unlock condition"),
            "empty_unlock": ([], "expected a nonempty unlock array"),
            "mixed_unlock": ([{"item": "enamelworks:chip"}, {"context": "PlayerInWater"}],
                             "expected a simple item unlock condition"),
            "tag_unlock": ([{"tag": "minecraft:planks"}], "expected a simple item unlock condition"),
        }
        for name, (unlock, _) in cases.items():
            self.shapeless(name, unlock=unlock)
            self.shaped(f"shaped_{name}", unlock=unlock)
        entries, emitted, counts = self.verify_conversion()
        self.assertEqual(counts, {"emitted": 8, "planned": 8, "unsupported": 2 + 2 * len(cases)})
        for name, (_, reason) in cases.items():
            for identifier in (name, f"shaped_{name}"):
                row = entries[identifier]
                self.assertEqual((row["status"], row["compatibility"], row["reason"]),
                                 ("unsupported", "unsupported", reason))
                self.assertNotIn(identifier, emitted)
        self.assertEqual(self.snapshot(self.output), before)

    def test_unlock_items_require_a_visible_dependency(self):
        bp, rp = _pack("foreign", "Foreign", 790, extra=False)
        token = bp["items/minerals/chip.json"]["minecraft:item"]
        token["description"] = {"identifier": "foreign:token"}
        token["components"]["minecraft:icon"]["textures"]["default"] = "foreign_token"
        atlas = rp["textures/item_texture.json"]["texture_data"]
        atlas["foreign_token"] = atlas.pop("chip_icon")
        for folder, files, relatives in (
            ("ForeignBP", bp, ("items/minerals/chip.json",)),
            ("ForeignRP", rp, ("textures/item_texture.json", "textures/art/chip.png")),
        ):
            for relative in ("manifest.json", *relatives):
                path = self.source / folder / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(_bytes(files[relative]))
        _, baseline_emitted, baseline_counts = self.verify_conversion()
        self.assertEqual(baseline_emitted["token"]["id"], "foreign:token")
        before = self.snapshot(self.output)
        self.shaped("hidden", unlock=[{"item": "enamelworks:chip"}, {"item": "foreign:token"}])
        entries, emitted, counts = self.verify_conversion()
        self.assertEqual(entries["hidden"]["reason"], "unresolved unlock item: foreign:token")
        self.assertNotIn("hidden", emitted)
        self.assertEqual(counts, baseline_counts | {"unsupported": baseline_counts["unsupported"] + 1})
        self.assertEqual(self.snapshot(self.output), before)
        manifest = self.source / "Logic/manifest.json"
        linked = json.loads(manifest.read_bytes())
        linked["dependencies"].append({"uuid": bp["manifest.json"]["header"]["uuid"], "version": [1, 0, 0]})
        manifest.write_bytes(_bytes(linked))
        _, emitted, counts = self.verify_conversion()
        self.assertIn("hidden", emitted)
        self.assertEqual(counts, baseline_counts | {"planned": baseline_counts["planned"] + 1,
                                                    "emitted": baseline_counts["emitted"] + 1})
        self.assert_unlock("hidden", ["enamelworks:chip", "foreign:token"])

    def test_smelting_is_unchanged(self):
        self.verify_conversion()
        before = self.snapshot(self.output)
        self.write_recipe("vanilla_furnace", kind="furnace", tags=["furnace"],
                          input="minecraft:black_dye", output="enamelworks:tile")
        entries, emitted, counts = self.verify_conversion()
        self.assertEqual(counts, {"emitted": 8, "planned": 8, "unsupported": 3})
        self.assertEqual(entries["vanilla_furnace"]["reason"], "unresolved item: minecraft:black_dye")
        self.assertNotIn("vanilla_furnace", emitted)
        self.assertEqual(self.snapshot(self.output), before)
