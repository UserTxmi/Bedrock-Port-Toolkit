"""End-to-end controls for resolved vanilla shaped-crafting ingredients."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tests import test_convert as ordinary
from tests.fixtures import _bytes, _pack


NS = "pattern_lab"
DYE = "minecraft:black_dye"
CHIP = f"{NS}:chip"
TILE = f"{NS}:tile"
RECIPES = f"{ordinary.RESOURCES}/data/{NS}/recipe"


class ShapedVanillaIngredientTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.addon = self.root / "addon"
        self.out = self.root / "out"
        self.behavior, self.resources = _pack(NS, "Pattern Lab", 861, extra=False)

    def recipe(self, kind, name, **body):
        identifier = f"{NS}:{name}"
        self.behavior[f"recipes/{name}.json"] = {
            "format_version": "1.26.0",
            f"minecraft:recipe_{kind}": {"description": {"identifier": identifier},
                                        "tags": ["furnace" if kind == "furnace" else "crafting_table"], **body},
        }
        return identifier

    def convert(self):
        for prefix, files in (("BP", self.behavior), ("RP", self.resources)):
            for relative, value in files.items():
                path = self.addon / prefix / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(_bytes(value))
        proc = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", "convert", self.addon, self.out],
                              capture_output=True, text=True)
        self.assertEqual((proc.returncode, proc.stderr), (0, ""))
        return json.loads(proc.stdout)

    def read_recipe(self, name):
        return (self.out / RECIPES / f"{name}.json").read_bytes()

    def test_patterns_and_ids_keep_existing_shaped_and_shapeless_output(self):
        ordered = {"D": {"item": DYE}, "C": {"item": CHIP}}
        small = self.recipe("shaped", "checker", pattern=["CC", "DD"], key=ordered,
                            result={"item": TILE, "count": 2}, unlock=[{"item": DYE}])
        broad = self.recipe("shaped", "column", pattern=["DCD", " C ", " C "],
                            key=ordered, result={"item": TILE, "count": 3})
        control = self.recipe("shapeless", "blend", ingredients=[{"item": CHIP}, {"item": DYE}],
                              result={"item": TILE, "count": 2})
        report = self.convert()
        self.assertEqual(report["counts"], {"planned": 6, "emitted": 6, "unsupported": 0})
        self.assertEqual({row["id"] for row in report["emitted"]}, {CHIP, TILE, f"{NS}:tile_recipe", small, broad, control})
        for name, pattern, count in (("checker", ["CC", "DD"], 2), ("column", ["DCD", " C ", " C "], 3)):
            self.assertEqual(json.loads(self.read_recipe(name)), {
                "type": "minecraft:crafting_shaped", "pattern": pattern, "key": {"C": CHIP, "D": DYE},
                "result": {"id": TILE, "count": count},
            })
        self.assertEqual(json.loads(self.read_recipe("tile_recipe")), {
            "type": "minecraft:crafting_shaped", "pattern": ["CC", "CC"], "key": {"C": CHIP},
            "result": {"id": TILE, "count": 1},
        })
        self.assertEqual(json.loads(self.read_recipe("blend")), {
            "type": "minecraft:crafting_shapeless", "ingredients": [CHIP, DYE],
            "result": {"id": TILE, "count": 2},
        })
        advancement = self.out / f"{ordinary.RESOURCES}/data/{NS}/advancement/recipes/checker.json"
        data = json.loads(advancement.read_bytes())
        self.assertEqual(data["rewards"]["recipes"], [small])
        self.assertEqual(data["criteria"]["has_item"]["conditions"]["items"], [{"items": [DYE]}])
        before = ordinary.snapshot(self.out)
        self.assertEqual(self.convert(), report)
        self.assertEqual(ordinary.snapshot(self.out), before)

    def test_alternatives_unavailable_items_and_unproven_results_stay_rejected(self):
        default = {"item": TILE, "count": 2}
        reasons = {}
        for suffix, fields, result, reason in (
                ("ink", {"item": "minecraft:ink_sac"}, default, "unresolved recipe item: minecraft:ink_sac"),
                ("legacy", {"item": "minecraft:dye", "data": 16}, default, "unsupported ingredient fields: data"),
                ("unqualified", {"item": "black_dye"}, default, "invalid recipe item identifier"),
                ("tag", {"tag": "minecraft:dyes"}, default, "unsupported ingredient fields: tag"),
                ("air", {"item": "minecraft:air"}, default, "unresolved recipe item: minecraft:air"),
                ("barrier", {"item": "minecraft:barrier"}, default, "unresolved recipe item: minecraft:barrier"),
                ("spoof", {"item": "other:black_dye"}, default, "unresolved recipe item: other:black_dye"),
                ("vanilla_result", {"item": DYE}, {"item": DYE}, f"unresolved recipe item: {DYE}"),
                ("missing_result", {"item": DYE}, {"item": f"{NS}:missing"}, f"unresolved recipe item: {NS}:missing"),
                ("count", {"item": DYE}, {"item": TILE, "count": 65},
                 "recipe count must be an integer from 1 to the result stack limit")):
            identifier = self.recipe("shaped", suffix, pattern=["CD"], key={"C": {"item": CHIP}, "D": fields},
                                     result=result)
            reasons[identifier] = reason
        reasons[self.recipe("shaped", "metadata", pattern=["D"], key={"D": {"item": DYE}}, result=default,
                            group="no new metadata")] = "unsupported recipe fields: group"
        for name, pattern in (("asymmetric", ["CD", "DC"]), ("mirror", ["DC", "CD"]),
                              ("asymmetric_empty", ["CD", " C"])):
            reasons[self.recipe("shaped", name, pattern=pattern,
                                key={"C": {"item": CHIP}, "D": {"item": DYE}}, result=default)] = (
                "shaped recipes with vanilla ingredients require horizontal symmetry")
        for value in (True, False):
            reasons[self.recipe("shaped", f"symmetry_{value}".lower(), pattern=["DD"],
                                key={"D": {"item": DYE}}, result=default, assume_symmetry=value)] = (
                "unsupported recipe fields: assume_symmetry")
        reasons[self.recipe("furnace", "furnace", input=DYE, output=TILE)] = f"unresolved item: {DYE}"
        report = self.convert()
        rows = {row["id"]: row for row in report["inventory"]["entries"]}
        self.assertEqual({row["id"] for row in report["emitted"]}, {CHIP, TILE, f"{NS}:tile_recipe"})
        for identifier, reason in reasons.items():
            with self.subTest(identifier):
                self.assertEqual(rows[identifier]["reason"], reason)
                self.assertEqual(rows[identifier]["status"], "unsupported")
                self.assertFalse((self.out / RECIPES / f"{identifier.split(':', 1)[1]}.json").exists())

    def test_symmetry_is_checked_by_resolved_items_and_only_for_new_subset(self):
        count = {"item": TILE, "count": 2}
        # Different pattern symbols can name the exact same resolved item.
        same_items = self.recipe("shaped", "exact_equivalence", pattern=["DE", "CC"],
                                 key={"D": {"item": DYE}, "E": {"item": DYE}, "C": {"item": CHIP}}, result=count)
        custom = self.recipe("shaped", "existing_asymmetric", pattern=["CT", "T "],
                             key={"C": {"item": CHIP}, "T": {"item": TILE}}, result=count)
        report = self.convert()
        self.assertTrue({same_items, custom}.issubset({row["id"] for row in report["emitted"]}))
        self.assertEqual(json.loads(self.read_recipe("exact_equivalence"))["key"], {"C": CHIP, "D": DYE, "E": DYE})
        self.assertEqual(json.loads(self.read_recipe("existing_asymmetric"))["pattern"], ["CT", "T "])

    def test_valid_ingredient_does_not_bypass_a_script_blocker(self):
        self.recipe("shaped", "scripted", pattern=["D"], key={"D": {"item": DYE}}, result={"item": TILE})
        self.behavior["manifest.json"]["modules"].append({
            "type": "script", "uuid": "06295feb-a973-4fdf-875f-0aa6e53efa32", "version": [1, 0, 0],
            "entry": "scripts/main.js", "language": "javascript",
        })
        self.behavior["manifest.json"]["dependencies"].append({"module_name": "@minecraft/server", "version": "2.0.0"})
        self.behavior["scripts/main.js"] = "// Authored blocker: not executed.\n"
        report = self.convert()
        row, = [r for r in report["inventory"]["entries"] if r["id"] == f"{NS}:scripted"]
        self.assertIn("unsupported manifest module: script", row["reason"])
        self.assertFalse((self.out / RECIPES / "scripted.json").exists())
