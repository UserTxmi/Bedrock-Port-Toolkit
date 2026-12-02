"""Public conversion and ownership expectations for the issue #20 reproduction."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

from tests.fixtures import _bytes, _pack
from tests import recipe_metadata_probe, test_convert as conversion
from tests.test_convert import JAVA, RESOURCES, snapshot


NS = "placer_probe"
ITEM = f"{NS}:chip"
ITEM_FILE = "items/minerals/chip.json"
BLOCK_FILE = "blocks/tile.json"
MODEL = f"{RESOURCES}/assets/{NS}/items/chip.json"
ADVANCEMENT = f"{RESOURCES}/data/{NS}/advancement/recipes/unlock.json"
RECIPE = f"{RESOURCES}/data/{NS}/recipe/unlock.json"


def fixture(*, pair=True):
    bp, rp = _pack(NS, "Same-ID Placer", 900, extra=False)
    item = bp[ITEM_FILE]["minecraft:item"]
    if pair:
        bp[BLOCK_FILE]["minecraft:block"]["description"]["identifier"] = ITEM
        item["components"]["minecraft:block_placer"] = {"block": ITEM}
    item["components"]["minecraft:max_stack_size"] = 16
    bp["recipes/tile.json"] = {"format_version": "1.21.0", "minecraft:recipe_shapeless": {
        "description": {"identifier": f"{NS}:unlock"}, "tags": ["crafting_table"],
        "ingredients": [{"item": "minecraft:black_dye"}], "result": {"item": "minecraft:red_dye"},
        "unlock": [{"item": ITEM}],
    }}
    return bp, rp


def write_pack(root, pack):
    for relative, value in pack.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(_bytes(value))


class SameIdPlacerTests(unittest.TestCase):
    cli = conversion.ConvertTests.cli
    convert = conversion.ConvertTests.convert
    reject = conversion.ConvertTests.reject

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.input = self.root / "source"
        self.output = self.root / "project"

    def write(self, bp, rp):
        write_pack(self.input / "BP", bp)
        write_pack(self.input / "RP", rp)

    def resource(self, path):
        return json.loads((self.output / path).read_bytes())

    def counts(self, report, emitted, unsupported):
        self.assertEqual(report["counts"], {"planned": emitted, "emitted": emitted, "unsupported": unsupported})

    def test_same_pack_pair_keeps_the_unlock_and_distinct_models(self):
        bp, rp = fixture()
        self.write(bp, rp)
        report = self.convert(self.input, self.output)
        self.counts(report, 3, 0)
        self.assertEqual(report["emitted"], [{"type": "block", "id": ITEM}, {"type": "item", "id": ITEM},
                                              {"type": "recipe_shapeless", "id": f"{NS}:unlock"}])
        self.assertEqual(self.resource(ADVANCEMENT), {
            "parent": "minecraft:recipes/root", "criteria": {"has_item": {
                "trigger": "minecraft:inventory_changed", "conditions": {"items": [{"items": [ITEM]}]}}},
            "requirements": [["has_item"]], "rewards": {"recipes": [f"{NS}:unlock"]},
        })
        self.assertEqual(self.resource(RECIPE), {"type": "minecraft:crafting_shapeless",
                         "ingredients": ["minecraft:black_dye"], "result": {"id": "minecraft:red_dye", "count": 1}})
        self.assertEqual(self.resource(MODEL), {"model": {"type": "minecraft:model", "model": f"{NS}:item/chip"}})
        assets = f"{RESOURCES}/assets/{NS}"
        self.assertEqual(self.resource(f"{assets}/models/item/chip.json"), {"parent": "minecraft:item/generated",
                         "textures": {"layer0": f"{NS}:item/chip"}})
        self.assertEqual(self.resource(f"{assets}/blockstates/chip.json"), {"variants": {"": {"model": f"{NS}:block/chip"}}})
        for kind, source in (("item", "chip"), ("block", "tile")):
            self.assertEqual((self.output / f"{assets}/textures/{kind}/chip.png").read_bytes(),
                             rp[f"textures/art/{source}.png"])
        java = (self.output / JAVA).read_text(encoding="utf-8")
        self.assertEqual(java.count(f'registerBlock("{NS}", "chip", 16);'), 1)
        self.assertNotIn(f'registerItem("{NS}", "chip"', java)
        first = snapshot(self.output)
        self.assertEqual(self.convert(self.input, self.output), report)
        self.assertEqual(snapshot(self.output), first)

    def test_standalone_item_and_ordinary_block_keep_existing_behavior(self):
        bp, rp = fixture(pair=False)
        self.write(bp, rp)
        self.counts(self.convert(self.input, self.output), 3, 0)
        java = (self.output / JAVA).read_text(encoding="utf-8")
        self.assertIn(f'registerItem("{NS}", "chip", 16);', java)
        self.assertIn(f'registerBlock("{NS}", "tile");', java)
        self.assertEqual(self.resource(f"{RESOURCES}/assets/{NS}/items/tile.json"),
                         {"model": {"type": "minecraft:model", "model": f"{NS}:block/tile"}})
        self.assertEqual(self.resource(ADVANCEMENT)["criteria"]["has_item"]["conditions"],
                         {"items": [{"items": [ITEM]}]})

    def test_unrelated_duplicates_and_cross_pack_pairs_remain_closed(self):
        for case in ("no_placer", "different_target", "third_declaration", "cross_pack"):
            with self.subTest(case=case):
                self.input = self.root / case / "source"
                self.output = self.root / case / "project"
                bp, rp = fixture()
                components = bp[ITEM_FILE]["minecraft:item"]["components"]
                duplicates = 2
                if case == "no_placer":
                    components.pop("minecraft:block_placer")
                elif case == "different_target":
                    components["minecraft:block_placer"]["block"] = f"{NS}:tile"
                elif case == "third_declaration":
                    bp["items/duplicate.json"] = copy.deepcopy(bp[ITEM_FILE])
                    duplicates = 3
                else:
                    other, _ = _pack(NS, "Other Behavior", 910, extra=False)
                    manifest = other["manifest.json"]
                    manifest["dependencies"] = bp["manifest.json"]["dependencies"][:]
                    bp["manifest.json"]["dependencies"].append({"uuid": manifest["header"]["uuid"], "version": [1, 0, 0]})
                    write_pack(self.input / "Other", {"manifest.json": manifest, BLOCK_FILE: bp.pop(BLOCK_FILE)})
                self.write(bp, rp)
                report = self.convert(self.input, self.output)
                self.counts(report, 0, duplicates + 1)
                reason = {"cross_pack": "block and item must belong to the same behavior pack",
                          "third_declaration": "ambiguous declarations"}.get(case)
                unlock = (f"unsupported same-ID block placer: {ITEM}: {reason}" if reason
                          else f"unresolved unlock item: {ITEM}")
                self.assertCountEqual([row["reason"] for row in report["inventory"]["entries"]],
                                      [f"duplicate identifier: {ITEM}"] * duplicates + [unlock])
                self.assertFalse((self.output / MODEL).exists())
                self.assertFalse((self.output / ADVANCEMENT).exists())
                self.assertFalse((self.output / RECIPE).exists())

    def test_unsupported_variants_are_not_reported_as_missing(self):
        for case, reason in (("restricted", "expected only a block target"),
                             ("multilayer", "unsupported icon textures: secondary"),
                             ("geometry", "only full-block geometry is supported"),
                             ("format", "unsupported definition format_version"),
                             ("loot", "unresolved loot table: loot_tables/missing.json"),
                             ("missing_block", "no same-ID block declaration")):
            with self.subTest(case=case):
                self.input = self.root / case / "source"
                self.output = self.root / case / "project"
                bp, rp = fixture()
                components = bp[ITEM_FILE]["minecraft:item"]["components"]
                block = bp[BLOCK_FILE]["minecraft:block"]["components"]
                if case == "restricted":
                    components["minecraft:block_placer"]["use_on"] = ["minecraft:stone"]
                elif case == "multilayer":
                    components["minecraft:icon"]["textures"]["secondary"] = "chip_icon"
                elif case == "geometry":
                    block["minecraft:geometry"] = "geometry.custom"
                elif case == "format":
                    bp[ITEM_FILE]["format_version"] = "bad"
                elif case == "loot":
                    block["minecraft:loot"] = "loot_tables/missing.json"
                else:
                    bp.pop(BLOCK_FILE)
                self.write(bp, rp)
                report = self.convert(self.input, self.output)
                self.counts(report, 0, len(bp) - 1)
                expected = f"unsupported same-ID block placer: {ITEM}: {reason}"
                self.assertEqual({row["reason"] for row in report["inventory"]["entries"]}, {expected})
                for path in (MODEL, ADVANCEMENT, RECIPE):
                    self.assertFalse((self.output / path).exists())

    def test_generated_item_model_must_not_overwrite_unowned_or_edited_files(self):
        bp, rp = fixture()
        self.write(bp, rp)
        path = self.output / MODEL
        path.parent.mkdir(parents=True)
        path.write_bytes(b"unowned sentinel")
        before = snapshot(self.output)
        self.reject(self.input, self.output, f"unowned output file: {MODEL!r}")
        self.assertEqual(snapshot(self.output), before)
        self.output = self.root / "owned"
        path = self.output / MODEL
        self.counts(self.convert(self.input, self.output), 3, 0)
        path.write_bytes(b"edited sentinel")
        before = snapshot(self.output)
        self.reject(self.input, self.output, f"generated file changed: {MODEL!r}")
        self.assertEqual(snapshot(self.output), before)


if __name__ == "__main__":
    recipe_metadata_probe.main(placer=True)
