import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tests.advanced_fixture import build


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

    def test_valid_unlock_emits_crafting_but_reports_manual_recipe_book_work(self):
        self.shapeless("custom_unlock")
        self.shapeless("vanilla_unlock", "black_dye", unlock=[{"item": "black_dye"}])
        entries, emitted, counts = self.verify_conversion()
        self.assertEqual(counts, {"emitted": 10, "planned": 10, "unsupported": 2})
        limitation = ["Java crafting is emitted, but Bedrock unlock conditions are not preserved; "
                      "recipe-book unlock requires manual implementation."]
        for name in ("custom_unlock", "vanilla_unlock"):
            row = entries[name]
            self.assertEqual((row["status"], row["compatibility"], row["limitations"]),
                             ("planned", "manual", limitation))
            self.assertEqual(emitted[name], {"id": f"enamelworks:{name}", "type": "recipe_shapeless",
                                             "limitations": limitation})
            recipe, advancement = self.recipe_resources(name)
            self.assertEqual(json.loads(recipe.read_bytes()), {"type": "minecraft:crafting_shapeless",
                             "ingredients": ["enamelworks:chip", "minecraft:black_dye"],
                             "result": {"id": "enamelworks:tile", "count": 1}})
            self.assertFalse(advancement.exists())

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
            "context_unlock": ([{"context": "AlwaysUnlocked"}], "expected one simple item unlock condition"),
            "extra_unlock": ([{"item": "enamelworks:chip", "data": 0}], "expected one simple item unlock condition"),
            "empty_unlock": ([], "expected one simple item unlock condition"),
            "multiple_unlocks": ([{"item": "enamelworks:chip"}, {"item": "minecraft:black_dye"}],
                                 "expected one simple item unlock condition"),
        }
        for name, (unlock, _) in cases.items():
            self.shapeless(name, unlock=unlock)
        entries, emitted, counts = self.verify_conversion()
        self.assertEqual(counts, {"emitted": 8, "planned": 8, "unsupported": 2 + len(cases)})
        for name, (_, reason) in cases.items():
            row = entries[name]
            self.assertEqual((row["status"], row["compatibility"], row["reason"]), ("unsupported", "unsupported", reason))
            self.assertNotIn(name, emitted)
        self.assertEqual(self.snapshot(self.output), before)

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
