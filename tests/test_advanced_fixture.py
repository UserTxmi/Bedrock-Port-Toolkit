import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from uuid import UUID

from bedrock_port.block_rules import plan_block, render_resources
from bedrock_port.equipment import plan_equipment
from bedrock_port.reader import read_addon, read_json
from bedrock_port.recipe_loot import convert_block_loot, convert_recipe
from tests.fixtures import build as build_baseline


class AdvancedFixtureTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)

    def cli(self, *args):
        return subprocess.run([sys.executable, "-B", "-m", "tests.advanced_fixture", *map(str, args)],
                              text=True, encoding="utf-8", capture_output=True)

    def build_fixture(self, parent):
        result = self.cli(parent)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
        self.assertEqual(sorted(path.name for path in parent.iterdir()), ["enamel-works"])
        return parent / "enamel-works"

    def test_cli_builds_reproducible_independent_packs(self):
        def snapshot(path):
            return {file.relative_to(path): file.read_bytes() for file in path.rglob("*") if file.is_file()}

        baseline = self.root / "baseline"
        base_inputs = build_baseline(baseline)
        before = snapshot(baseline)
        invalid = self.cli(baseline, "extra")
        self.assertEqual((invalid.returncode, invalid.stdout, invalid.stderr),
                         (1, "", "usage: python -m tests.advanced_fixture DIRECTORY\n"))
        self.assertEqual(snapshot(baseline), before)

        first = self.build_fixture(self.root / "first")
        second = self.build_fixture(self.root / "second")
        self.assertEqual(snapshot(first), snapshot(second))
        self.assertEqual(snapshot(baseline), before)
        bp, rp = sorted(read_addon(first), key=lambda pack: pack.kind)
        self.assertEqual((bp.kind, rp.kind), ("data", "resources"))
        self.assertEqual((bp.dependencies, rp.dependencies), (((rp.uuid, rp.version),), ()))
        self.assertEqual((bp.issues, rp.issues), ((), ()))

        def uuids(packs):
            return [UUID(entry["uuid"]) for pack in packs
                    for manifest in [read_json(pack.files["manifest.json"])]
                    for entry in [manifest["header"], *manifest["modules"]]]

        ids = uuids((bp, rp))
        self.assertEqual(len(set(ids)), 4)
        self.assertFalse(set(ids) & {id_ for path in base_inputs for id_ in uuids(read_addon(path))})

    def test_definitions_link_assets_and_cover_the_runtime_cases(self):
        bp, rp = sorted(read_addon(self.build_fixture(self.root / "fixture")), key=lambda pack: pack.kind)
        definitions = {}
        for path, data in bp.files.items():
            if path == "manifest.json" or path.startswith("loot_tables/"):
                continue
            doc = read_json(data)
            kind, = doc.keys() - {"format_version"}
            identifier = doc[kind]["description"]["identifier"]
            self.assertNotIn(identifier, definitions)
            definitions[identifier] = (kind, doc)
        self.assertEqual({id_: kind for id_, (kind, _) in definitions.items()}, {
            "enamelworks:chip": "minecraft:item", "enamelworks:stylus": "minecraft:item",
            "enamelworks:visor": "minecraft:item", "enamelworks:tile": "minecraft:block",
            "enamelworks:spindle": "minecraft:block", "enamelworks:step_sample": "minecraft:block",
            "enamelworks:tile_recipe": "minecraft:recipe_shaped",
            "enamelworks:press_tile": "minecraft:recipe_shapeless",
            "enamelworks:fire_tile": "minecraft:recipe_furnace",
            "enamelworks:display_marker": "minecraft:entity",
        })
        item_atlas = read_json(rp.files["textures/item_texture.json"])["texture_data"]
        block_atlas = read_json(rp.files["textures/terrain_texture.json"])["texture_data"]
        for kind, doc in definitions.values():
            components = doc[kind].get("components", {})
            if kind == "minecraft:item":
                icon = components["minecraft:icon"]["textures"]["default"]
                self.assertIn(icon, item_atlas)
            if kind == "minecraft:block":
                for material in components["minecraft:material_instances"].values():
                    self.assertIn(material["texture"], block_atlas)
        for atlas in (item_atlas, block_atlas):
            for entry in atlas.values():
                self.assertTrue(rp.files[entry["textures"] + ".png"].startswith(b"\x89PNG\r\n\x1a\n"))

        def doc(name):
            return definitions["enamelworks:" + name][1]

        spindle = plan_block(doc("spindle"))
        self.assertEqual((spindle.status, spindle.family, spindle.texture_keys),
                         ("planned", "pillar", ("tile_surface", "spindle_end")))
        self.assertNotEqual(rp.files[block_atlas["tile_surface"]["textures"] + ".png"],
                            rp.files[block_atlas["spindle_end"]["textures"] + ".png"])
        textures = {key: "enamelworks:block/" + key for key in spindle.texture_keys}
        states = render_resources(spindle, textures)["assets/enamelworks/blockstates/spindle.json"]
        self.assertEqual(set(states["variants"]), {"axis=x", "axis=y", "axis=z"})
        stairs = plan_block(doc("step_sample"))
        self.assertEqual((stairs.status, stairs.reason),
                         ("manual", "stair traits do not establish native corner, geometry, collision or waterlogging behavior"))
        weapon = plan_equipment(doc("stylus")["minecraft:item"])
        armor = plan_equipment(doc("visor")["minecraft:item"])
        self.assertEqual((weapon.status, weapon.stack_size, weapon.durability, weapon.damage_bonus, weapon.handheld),
                         ("planned", 1, 83, 5, True))
        self.assertEqual((armor.status, armor.stack_size, armor.slot), ("planned", 1, "HEAD"))

        items = {id_: (id_, 64) for id_ in ("enamelworks:chip", "enamelworks:tile")}
        self.assertEqual(convert_recipe(doc("press_tile"), items.get), ("enamelworks:press_tile", {
            "type": "minecraft:crafting_shapeless", "ingredients": ["enamelworks:chip"] * 2,
            "result": {"id": "enamelworks:tile", "count": 2},
        }))
        self.assertEqual(convert_recipe(doc("fire_tile"), items.get), ("enamelworks:fire_tile", {
            "type": "minecraft:smelting", "ingredient": "enamelworks:chip", "cookingtime": 200,
            "experience": 0.0, "result": {"id": "enamelworks:tile", "count": 1},
        }))
        reference = doc("tile")["minecraft:block"]["components"]["minecraft:loot"]
        self.assertEqual(convert_block_loot(reference, lambda path: read_json(bp.files[path]), items.get), {
            "type": "minecraft:block", "pools": [{"rolls": 1, "entries": [{
                "type": "minecraft:item", "name": "enamelworks:chip",
                "functions": [{"function": "minecraft:set_count", "count": 3}],
            }]}],
        })
