"""Narrow compatibility and emitted behavior for a plain item's forced foil."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from tests import test_convert, test_same_id_placer
from tests.fixtures import _bytes, _pack, _uuid, build


class ItemGlintTests(unittest.TestCase):
    cli = test_convert.ConvertTests.cli
    convert = test_convert.ConvertTests.convert

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def write_pack(self, root, pack):
        for name, data in pack.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(_bytes(data))

    def test_pixel_kiln_glint_leaves_the_matching_control_and_recipe_semantics_intact(self):
        _, source = build(self.root)
        target = self.root / "fabric"
        report = self.convert(source, target)
        self.assertEqual(report["counts"], {"emitted": 5, "planned": 5, "unsupported": 2})
        entries = {entry["id"]: entry for entry in report["inventory"]["entries"]}
        self.assertIs(entries["pixelkiln:bright"]["data"]["glint"], True)
        self.assertNotIn("glint", entries["pixelkiln:chip"]["data"])

        java = (target / test_convert.JAVA).read_text(encoding="utf-8")
        self.assertIn('registerGlintItem("pixelkiln", "bright", 64);', java)
        self.assertIn('registerItem("pixelkiln", "chip", 64);', java)
        self.assertEqual(java.count(".component(DataComponents.ENCHANTMENT_GLINT_OVERRIDE, true)"), 1)
        self.assertNotIn("DataComponents.ENCHANTMENTS", java)
        gametest = (target / test_convert.GAMETEST_JAVA).read_text(encoding="utf-8")
        self.assertIn('checkGlintItem(test, "pixelkiln:bright", 64, true)', gametest)
        self.assertIn('checkGlintItem(test, "pixelkiln:chip", 64, false)', gametest)
        self.assertIn("assertGlint(test, id, result, true)", gametest)
        self.assertIn("stack.hasFoil()", gametest)
        self.assertIn("!stack.isEnchanted()", gametest)

        resources = target / test_convert.RESOURCES
        textures = resources / "assets/pixelkiln/textures/item"
        self.assertEqual((textures / "bright.png").read_bytes(), (textures / "chip.png").read_bytes())
        recipe = resources / "data/pixelkiln/recipe/bright_recipe.json"
        self.assertEqual(json.loads(recipe.read_bytes()), {
            "type": "minecraft:crafting_shapeless", "ingredients": ["pixelkiln:chip"],
            "result": {"id": "pixelkiln:bright", "count": 1},
        })

    def test_only_literal_true_in_the_documented_simple_item_scope_plans_glint(self):
        bp, rp = _pack("probe", "Glint Probe", 200, extra=False)
        chip = bp["items/minerals/chip.json"]
        cases = (
            ("supported_min", "1.20.30", {"minecraft:glint": True}, None),
            ("supported_new", "1.26.0", {"minecraft:glint": True, "minecraft:max_stack_size": 16}, None),
            ("early", "1.20.29", {"minecraft:glint": True}, "unsupported components: minecraft:glint"),
            ("malformed_version", "1.20", {"minecraft:glint": True}, "unsupported definition format_version"),
            ("false", "1.26.0", {"minecraft:glint": False}, "unsupported components: minecraft:glint"),
            ("object", "1.26.0", {"minecraft:glint": {"value": True}}, "unsupported components: minecraft:glint"),
            ("number", "1.26.0", {"minecraft:glint": 1}, "unsupported components: minecraft:glint"),
            ("string", "1.26.0", {"minecraft:glint": "true"}, "unsupported components: minecraft:glint"),
            ("null", "1.26.0", {"minecraft:glint": None}, "unsupported components: minecraft:glint"),
            ("legacy", "1.26.0", {"minecraft:foil": True}, "unsupported components: minecraft:foil"),
            ("unknown", "1.26.0", {"minecraft:glint": True, "tag:custom": {}},
             "unsupported components: minecraft:glint, tag:custom"),
            ("equipment", "1.26.0", {"minecraft:glint": True, "minecraft:damage": 2},
             "minecraft:glint: no equipment conversion rule for this component"),
        )
        for name, version, components, _ in cases:
            definition = deepcopy(chip)
            definition["format_version"] = version
            definition["minecraft:item"]["description"] = {"identifier": f"probe:{name}"}
            definition["minecraft:item"]["components"].update(components)
            bp[f"items/{name}.json"] = definition
        source = self.root / "input"
        self.write_pack(source / "BP", bp)
        self.write_pack(source / "RP", rp)
        output = self.root / "output"
        report = self.convert(source, output)
        entries = {entry["id"]: entry for entry in report["inventory"]["entries"]}
        for name, _, _, reason in cases:
            with self.subTest(name=name):
                entry = entries[f"probe:{name}"]
                if reason is None:
                    self.assertEqual(entry["compatibility"], "automatic")
                    self.assertIs(entry["data"]["glint"], True)
                else:
                    self.assertEqual(entry["status"], "unsupported")
                    self.assertEqual(entry["reason"], reason)
                    self.assertNotIn("data", entry)
        self.assertNotIn("glint", entries["probe:chip"]["data"])
        java = (output / test_convert.JAVA).read_text(encoding="utf-8")
        self.assertIn('registerGlintItem("probe", "supported_new", 16);', java)

    def test_glint_does_not_open_the_same_id_placer_pair(self):
        bp, rp = test_same_id_placer.fixture()
        bp[test_same_id_placer.ITEM_FILE]["minecraft:item"]["components"]["minecraft:glint"] = True
        source = self.root / "input"
        self.write_pack(source / "BP", bp)
        self.write_pack(source / "RP", rp)
        target = self.root / "output"
        report = self.convert(source, target)
        entries = {entry["type"]: entry for entry in report["inventory"]["entries"]
                   if entry["id"] == test_same_id_placer.ITEM}
        self.assertEqual(set(entries), {"item", "block"})
        for entry in entries.values():
            self.assertEqual(entry["status"], "unsupported")
            self.assertIn("unsupported components: minecraft:glint", entry["reason"])
        self.assertFalse(report["emitted"])
        self.assertNotIn("ENCHANTMENT_GLINT_OVERRIDE", (target / test_convert.JAVA).read_text(encoding="utf-8"))

    def test_supported_glint_is_individually_eligible_but_stays_out_of_script_blocked_output(self):
        bp, rp = _pack("probe", "Glint Probe", 200, extra=True)
        rp["manifest.json"]["modules"].append({
            "type": "script", "uuid": _uuid(300), "version": [1, 0, 0], "entry": "scripts/main.js",
        })
        rp["scripts/main.js"] = b"export {};\n"
        source = self.root / "input"
        self.write_pack(source / "BP", bp)
        self.write_pack(source / "RP", rp)
        target = self.root / "output"
        report = self.convert(source, target)
        entries = {entry["id"]: entry for entry in report["inventory"]["entries"]}
        for identifier in ("probe:bright", "probe:bright_recipe"):
            entry = entries[identifier]
            self.assertEqual(entry["status"], "unsupported")
            self.assertEqual(entry["compatibility"], "unsupported")
            self.assertEqual(entry["reason"], "unsupported manifest module: script")
            self.assertEqual(entry["individual_eligibility"], {"basis": "declarative_only", "status": "eligible"})
        self.assertEqual(report["emitted"], [])
        self.assertNotIn("ENCHANTMENT_GLINT_OVERRIDE", (target / test_convert.JAVA).read_text(encoding="utf-8"))
