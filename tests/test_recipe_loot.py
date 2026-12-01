from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from bedrock_port import recipe_loot
from bedrock_port.reader import InputError
from tests.fixtures import _pack, _uuid, _zip


class RedDyeRecipeTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.source = self.root / "input.mcpack"
        bp, _ = _pack("example", "Synthetic", 100, extra=False)
        self.manifest = bp["manifest.json"]
        del self.manifest["dependencies"]
        self.manifest["header"]["min_engine_version"] = [1, 21, 0]
        self.recipe_id = "example:group_probe"

    def write_pack(self, result, rejected=None, **metadata):
        recipe = {"format_version": "1.21.0", "minecraft:recipe_shapeless": {
            "description": {"identifier": self.recipe_id}, "tags": ["crafting_table"],
            "ingredients": [{"item": "minecraft:black_dye"}], "result": result, **metadata,
        }}
        files = {"manifest.json": self.manifest, "recipes/test.json": recipe}
        if rejected is not None:
            files["recipes/rejected.json"] = deepcopy(recipe)
            files["recipes/rejected.json"]["minecraft:recipe_shapeless"].update(
                description={"identifier": "example:rejected"}, **rejected)
        _zip(files, self.source)

    def convert(self, output, reason=None):
        uuid = _uuid(100)
        kept = {"id": self.recipe_id, "type": "recipe_shapeless"}
        rows = [{**kept, "source": "recipes/test.json", "pack_uuid": uuid,
                 "status": "planned", "compatibility": "automatic", "data": {}}]
        if reason is not None:
            rows.insert(0, {"id": "example:rejected", "type": "recipe_shapeless", "pack_uuid": uuid,
                            "source": "recipes/rejected.json", "status": "unsupported",
                            "compatibility": "unsupported", "reason": reason})
        expected = {
            "counts": {"planned": 1, "emitted": 1, "unsupported": int(reason is not None)}, "emitted": [kept],
            "inventory": {"entries": rows,
                          "compatibility_totals": {"automatic": 1, "manual": 0,
                                                   "unsupported": int(reason is not None)},
                          "packs": [{"uuid": uuid, "source": ".", "type": "data", "name": "Synthetic data",
                                     "dependencies": [], "issues": [], "version": [1, 0, 0]}]},
        }
        before = self.source.read_bytes()
        run = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", "convert", str(self.source), str(output)],
                             capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(self.source.read_bytes(), before)
        self.assertEqual((run.returncode, run.stderr), (0, ""))
        self.assertEqual(json.loads(run.stdout), expected)
        self.assertEqual(run.stdout, json.dumps(expected, indent=2, sort_keys=True) + "\n")

    def check_result(self, result, target, count):
        output = self.root / "output"
        self.write_pack(result)
        self.convert(output)
        recipe = output / "src/generated/main/resources/data/example/recipe/group_probe.json"
        self.assertEqual(json.loads(recipe.read_bytes()), {"type": "minecraft:crafting_shapeless",
                         "ingredients": ["minecraft:black_dye"], "result": {"id": target, "count": count}})

    def test_group_changes_only_the_java_group_field(self):
        result = {"item": "minecraft:red_dye"}
        self.check_result(result, "minecraft:red_dye", 1)
        control_output = self.root / "output"
        resources = "src/generated/main/resources/data"
        control = json.loads((control_output / resources / "example/recipe/group_probe.json").read_bytes())
        self.assertFalse((control_output / resources / "example/advancement").exists())
        for index, (namespace, group) in enumerate((
            ("example", "probe"), ("other", "probe"), ("example", "  other:Café  "), ("example", ""),
        )):
            with self.subTest(namespace=namespace, group=group):
                self.recipe_id = f"{namespace}:group_probe"
                output = self.root / f"variant-{index}"
                self.write_pack(result, group=group)
                self.convert(output)
                base = output / resources / namespace
                self.assertEqual(json.loads((base / "recipe/group_probe.json").read_bytes()),
                                 control | ({"group": group} if group else {}))
                self.assertFalse((base / "advancement").exists())

    def test_invalid_group_is_rejected_without_changing_output(self):
        output = self.root / "output"
        result = {"item": "minecraft:red_dye"}
        self.write_pack(result)
        self.convert(output)

        def snapshot():
            return {path.relative_to(output): path.read_bytes() for path in output.rglob("*") if path.is_file()}

        before = snapshot()
        for value in (None, True, [], {}, 12, "bad\ud800"):
            with self.subTest(value=value):
                self.write_pack(result, rejected={"group": value})
                self.convert(output, "recipe group must be a valid Unicode string")
                self.assertEqual(snapshot(), before)

    def test_modern_red_dye(self):
        self.check_result({"item": "minecraft:red_dye"}, "minecraft:red_dye", 1)

    def test_legacy_red_dye(self):
        self.check_result({"item": "minecraft:dye", "data": 1}, "minecraft:red_dye", 1)

    def test_red_dye_preserves_count(self):
        for n, result in enumerate(({"item": "minecraft:red_dye", "count": 2},
                                    {"item": "minecraft:dye", "data": 1, "count": 64})):
            with self.subTest(result=result):
                self.check_result(result, "minecraft:red_dye", (2, 64)[n])

    def test_black_dye_is_unchanged(self):
        self.check_result({"item": "minecraft:black_dye"}, "minecraft:black_dye", 1)

    def test_unrecognized_result_is_not_written(self):
        output = self.root / "output"
        black = {"item": "minecraft:black_dye"}
        self.write_pack(black)
        self.convert(output)

        def snapshot():
            return {p.relative_to(output): p.read_bytes() for p in output.rglob("*") if p.is_file()}

        before = snapshot()
        unsupported = "unsupported result fields: data"
        bounds = "result count must be an integer from 1 to the target stack limit"
        for changes, reason in (
            ({"result": {"item": "minecraft:dye"}}, "unresolved item: minecraft:dye"),
            *[({"result": {"item": "minecraft:dye", "data": value}}, unsupported)
              for value in (0, 2, 16, True, "1", 1.0, None)],
            ({"result": {"item": "dye", "data": 1}}, unsupported),
            ({"result": {"item": "example:dye", "data": 1}}, unsupported),
            ({"result": {"item": "minecraft:red_dye", "data": 1}}, unsupported),
            ({"result": {"item": "minecraft:black_dye", "data": 1}}, unsupported),
            ({"result": {"item": "minecraft:dye", "data": 1, "tag": "ignored"}},
             "unsupported result fields: data, tag"),
            ({"result": {"item": "minecraft:dye", "data": 1, "count": 65}}, bounds),
            ({"result": {"item": "minecraft:red_dye", "count": True}}, bounds),
            ({"ingredients": [{"item": "minecraft:dye", "data": 1}]}, "unsupported ingredient fields: data"),
        ):
            with self.subTest(changes=changes):
                self.write_pack(black, rejected=changes)
                self.convert(output, reason)
                self.assertEqual(snapshot(), before)


class RecipeLootTests(unittest.TestCase):
    def setUp(self):
        self.items = {
            "workshop:flake": ("workshop:flake", 64),
            "workshop:glaze": ("workshop:glaze", 16),
            "minecraft:netherbrick": ("minecraft:nether_brick", 64),
        }
        self.shapeless = {"format_version": "1.20.10", "minecraft:recipe_shapeless": {
            "description": {"identifier": "workshop:mix_glaze"}, "tags": ["crafting_table"],
            "ingredients": [{"item": "workshop:flake"}, "netherbrick", {"item": "workshop:flake"}],
            "result": {"item": "workshop:glaze", "count": 16},
        }}
        self.furnace = {"format_version": "1.20.10", "minecraft:recipe_furnace": {
            "description": {"identifier": "workshop:fire_glaze"}, "tags": ["furnace"],
            "input": "workshop:flake", "output": "workshop:glaze",
        }}
        self.path = "loot_tables/blocks/glaze.json"
        self.loot = {"pools": [
            {"rolls": {"min": 1, "max": 3}, "entries": [
                {"type": "item", "name": "workshop:glaze", "weight": 2,
                 "functions": [{"function": "set_count", "count": 16}]},
                {"type": "item", "name": "netherbrick"},
            ]},
            {"rolls": 2, "entries": [{"type": "item", "name": "workshop:flake"}]},
        ]}
        self.tables = {self.path: self.loot}

    def assert_recipe(self, source, expected):
        before = deepcopy(source)
        self.assertEqual(recipe_loot.convert_recipe(source, self.items.get), expected)
        self.assertEqual(recipe_loot.convert_recipe(source, self.items.get), expected)
        self.assertEqual(source, before)

    def assert_rejected(self, convert, source, reason):
        before = deepcopy(source)
        with self.assertRaises(InputError) as error:
            convert(source)
        self.assertEqual(str(error.exception), reason)
        self.assertEqual(source, before)

    def test_shapeless_preserves_repeated_ingredients_aliases_and_result_count(self):
        self.assert_recipe(self.shapeless, ("workshop:mix_glaze", {
            "type": "minecraft:crafting_shapeless",
            "ingredients": ["workshop:flake", "minecraft:nether_brick", "workshop:flake"],
            "result": {"id": "workshop:glaze", "count": 16},
        }))
        body = self.shapeless["minecraft:recipe_shapeless"]
        body.update(ingredients=["workshop:flake"] * 9, result="workshop:glaze")
        self.assert_recipe(self.shapeless, ("workshop:mix_glaze", {
            "type": "minecraft:crafting_shapeless", "ingredients": ["workshop:flake"] * 9,
            "result": {"id": "workshop:glaze", "count": 1},
        }))

    def test_furnace_maps_single_input_and_output_to_regular_smelting(self):
        self.assert_recipe(self.furnace, ("workshop:fire_glaze", {
            "type": "minecraft:smelting", "ingredient": "workshop:flake",
            "result": {"id": "workshop:glaze", "count": 1}, "cookingtime": 200, "experience": 0.0,
        }))

    def test_recipe_rejects_unsupported_shapes_and_unresolved_or_invalid_items(self):
        cases = (
            ("shapeless", {"ingredients": []}, "shapeless ingredients must contain 1 to 9 entries"),
            ("shapeless", {"ingredients": ["workshop:flake"] * 10},
             "shapeless ingredients must contain 1 to 9 entries"),
            ("shapeless", {"ingredients": [{"tag": "minecraft:logs"}]}, "unsupported ingredient fields: tag"),
            ("shapeless", {"ingredients": [{"item": "workshop:flake", "data": 0}]},
             "unsupported ingredient fields: data"),
            ("shapeless", {"ingredients": ["minecraft:stone:1"]}, "invalid ingredient item identifier"),
            ("shapeless", {"ingredients": ["workshop:missing"]}, "unresolved item: workshop:missing"),
            ("shapeless", {"result": ["workshop:glaze"]}, "result must be an object"),
            ("shapeless", {"result": {"item": "workshop:glaze", "count": 17}},
             "result count must be an integer from 1 to the target stack limit"),
            ("shapeless", {"result": {"item": "workshop:glaze", "count": True}},
             "result count must be an integer from 1 to the target stack limit"),
            ("shapeless", {"unlock": [{"item": "workshop:flake"}]}, "unsupported recipe fields: unlock"),
            ("furnace", {"tags": ["furnace", "smoker"]}, "expected only the furnace recipe tag"),
            ("furnace", {"output": {"item": "workshop:glaze", "count": 2}},
             "furnace output must be an item identifier"),
        )
        for kind, changes, reason in cases:
            with self.subTest(kind=kind, changes=changes):
                source = deepcopy(getattr(self, kind))
                source[f"minecraft:recipe_{kind}"].update(changes)
                self.assert_rejected(lambda doc: recipe_loot.convert_recipe(doc, self.items.get), source, reason)
        for resolved in (("bad id", 64), ("minecraft:air", 64), ("workshop:flake", True)):
            with self.subTest(resolved=resolved):
                self.items["workshop:flake"] = resolved
                self.assert_rejected(lambda doc: recipe_loot.convert_recipe(doc, self.items.get), self.shapeless,
                                     "invalid Java item resolution: workshop:flake")

    def test_recipe_rejects_ambiguous_envelope(self):
        self.shapeless.update(self.furnace)
        self.assert_rejected(lambda doc: recipe_loot.convert_recipe(doc, self.items.get), self.shapeless,
                             "expected one supported recipe definition")

    def test_referenced_loot_preserves_rolls_weights_counts_and_order(self):
        requested = []

        def resolve(path):
            requested.append(path)
            return self.tables.get(path)

        before = deepcopy(self.loot)
        expected = {"type": "minecraft:block", "pools": [
            {"rolls": {"type": "minecraft:uniform", "min": 1, "max": 3}, "entries": [
                {"type": "minecraft:item", "name": "workshop:glaze", "weight": 2,
                 "modifier": {"type": "minecraft:set_count", "count": 16}},
                {"type": "minecraft:item", "name": "minecraft:nether_brick"},
            ]},
            {"rolls": 2, "entries": [{"type": "minecraft:item", "name": "workshop:flake"}]},
        ]}
        result = recipe_loot.convert_block_loot(self.path, resolve, self.items.get)
        self.assertEqual(result, expected)
        result["pools"][0]["rolls"]["min"] = 2
        self.assertEqual(recipe_loot.convert_block_loot(self.path, resolve, self.items.get), expected)
        self.assertEqual(requested, [self.path, self.path])
        self.assertEqual(self.loot, before)

    def test_loot_rejects_unsupported_rules_at_their_location(self):
        cases = (
            (lambda doc: doc.update(conditions=[]), "unsupported loot table fields: conditions"),
            (lambda doc: doc["pools"][0].update(conditions=[]), "unsupported loot pool 1 fields: conditions"),
            (lambda doc: doc["pools"][0].update(rolls=True), "loot pool 1 rolls must be an integer from 0 to 16777216"),
            (lambda doc: doc["pools"][0].update(rolls={"min": 3, "max": 2}),
             "loot pool 1 rolls minimum exceeds maximum"),
            (lambda doc: doc["pools"][0].update(rolls={"min": 0, "max": 2**31 - 1}),
             "loot pool 1 rolls must be an integer from 0 to 16777216"),
            (lambda doc: doc["pools"][0]["entries"][0].update(type="loot_table"),
             "unsupported loot pool 1 entry 1 type: 'loot_table'"),
            (lambda doc: doc["pools"][0]["entries"][0].update(name="workshop:missing"),
             "unresolved item: workshop:missing"),
            (lambda doc: doc["pools"][0]["entries"][0].update(weight=2**31 - 1),
             "loot pool 1 total weight exceeds the Java integer limit"),
            (lambda doc: doc["pools"][0]["entries"][0].update(conditions=[]),
             "unsupported loot pool 1 entry 1 fields: conditions"),
            (lambda doc: doc["pools"][0]["entries"][0]["functions"][0].update(function="looting_enchant"),
             "unsupported loot pool 1 entry 1 function: 'looting_enchant'"),
            (lambda doc: doc["pools"][0]["entries"][0]["functions"][0].update(count=17),
             "loot pool 1 entry 1 count must be an integer from 1 to the target stack limit"),
        )
        for change, reason in cases:
            with self.subTest(reason=reason):
                source = deepcopy(self.loot)
                change(source)
                self.assert_rejected(
                    lambda doc: recipe_loot.convert_block_loot(self.path, lambda path: doc, self.items.get),
                    source, reason)

    def test_loot_rejects_unsafe_and_unresolved_references(self):
        seen = []

        def resolve(path):
            seen.append(path)
            return None

        for path, reason in (
            ("loot_tables/../glaze.json", "unsafe path: 'loot_tables/../glaze.json'"),
            ("other/glaze.json", "expected a loot_tables/*.json reference"),
            (self.path, "unresolved loot table: loot_tables/blocks/glaze.json"),
        ):
            with self.subTest(path=path):
                self.assert_rejected(lambda ref: recipe_loot.convert_block_loot(ref, resolve, self.items.get),
                                     path, reason)
        self.assertEqual(seen, [self.path])
