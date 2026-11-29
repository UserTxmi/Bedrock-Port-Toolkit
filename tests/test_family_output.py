import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from bedrock_port.block_rules import BlockPlan, verified_native_shape
from bedrock_port.equipment import EquipmentPlan
from bedrock_port.generator import convert_addon
from bedrock_port.planner import Plan
from bedrock_port.reader import InputError


MAIN = "src/generated/main"
RES = f"{MAIN}/resources"
GAME = "src/generated/gametest"
MOD = "bedrock_port_gametest"
INSTANCES = f"{GAME}/resources/data/{MOD}/test_instance"
LEDGER = ".bedrock-port-generated.json"


def entry(kind, name, **fields):
    defaults = {"kind": kind, "id": f"workshop:{name}", "reason": None,
                "data": {"names": {"en_US": name}, "stack_size": 64}, "texture_bytes": b"icon"}
    defaults.update(fields)
    return SimpleNamespace(**defaults)


class FamilyOutputTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.source, self.output = self.root / "addon", self.root / "fabric"
        self.source.mkdir()

    def convert(self, *entries):
        class SyntheticPlan(Plan):
            def report(self):
                return {"entries": [{"type": item.kind, "id": item.id} for item in self.entries]}
        return convert_addon(SyntheticPlan((), entries, {}), self.source, self.output)

    def read(self, path):
        return (self.output / path).read_bytes()

    def snapshot(self):
        return {p.relative_to(self.output).as_posix(): p.read_bytes()
                for p in self.output.rglob("*") if p.is_file()}

    def assert_instance(self, path):
        self.assertEqual(json.loads(self.read(f"{INSTANCES}/{path}.json"))["function"], f"{MOD}:{path}")
        self.assertIn(f'register("{path}", test ->', self.game_java)

    @property
    def game_java(self):
        return self.read(f"{GAME}/java/bedrockport/gametest/GeneratedGameTests.java").decode()

    @property
    def main_java(self):
        return self.read(f"{MAIN}/java/bedrockport/generated/GeneratedMod.java").decode()

    def test_pillar_textures_follow_roles_and_axis_is_checked(self):
        pillar = entry("block", "column", block_plan=BlockPlan("workshop:column", "pillar",
            ("../atlas-side", "./atlas-end"), light=7), textures={"./atlas-end": b"cap", "../atlas-side": b"bark"})
        self.convert(pillar)
        assets = f"{RES}/assets/workshop"
        self.assertEqual(self.read(f"{assets}/textures/block/column.png"), b"bark")
        self.assertEqual(self.read(f"{assets}/textures/block/pillar_end/column.png"), b"cap")
        self.assertEqual(json.loads(self.read(f"{assets}/models/block/column.json"))["textures"], {
            "side": "workshop:block/column", "end": "workshop:block/pillar_end/column"})
        variants = json.loads(self.read(f"{assets}/blockstates/column.json"))["variants"]
        self.assertEqual({axis: variant["model"] for axis, variant in variants.items()}, {
            "axis=x": "workshop:bedrock_port_pillar_horizontal/column", "axis=y": "workshop:block/column",
            "axis=z": "workshop:bedrock_port_pillar_horizontal/column"})
        self.assertIn('new net.minecraft.world.level.block.RotatedPillarBlock('
                      'BlockBehaviour.Properties.of().setId(blockKey).lightLevel(state -> 7)', self.main_java)
        self.assert_instance("block_pillar/workshop/column")
        for fragment in ('checkPillar(test, "workshop:column", 7', "Direction.Axis.values()",
                         "setValue(RotatedPillarBlock.AXIS, axis)", "getValue(RotatedPillarBlock.AXIS)"):
            self.assertIn(fragment, self.game_java)

    def test_equipment_keeps_native_damage_durability_and_slot(self):
        blade = entry("item", "blade", equipment=EquipmentPlan("planned", "workshop:blade", 1, 37, 6, handheld=True))
        hat = entry("item", "hat", equipment=EquipmentPlan("planned", "workshop:hat", 1, 12, slot="HEAD"))
        self.convert(blade, hat)
        model = json.loads(self.read(f"{RES}/assets/workshop/models/item/blade.json"))
        self.assertEqual(model, {"parent": "minecraft:item/handheld", "textures": {"layer0": "workshop:item/blade"}})
        self.assertIn("new Item.Properties().setId(key).durability(37)", self.main_java)
        self.assertIn("new AttributeModifier(Item.BASE_ATTACK_DAMAGE_ID, 6", self.main_java)
        self.assertIn(".durability(12).equippable(EquipmentSlot.HEAD)", self.main_java)
        self.assert_instance("item_equipment/workshop/blade")
        self.assert_instance("item_equipment/workshop/hat")
        for fragment in ('checkEquipment(test, "workshop:blade", 1, 37, 6, null)',
                         'checkEquipment(test, "workshop:hat", 1, 12, null, EquipmentSlot.HEAD)',
                         "getMaxDamage()", "stack.forEachModifier(", "Attributes.ATTACK_DAMAGE",
                         "EquipmentSlot.OFFHAND", "stack.get(DataComponents.EQUIPPABLE)", "equippable.slot()"):
            self.assertIn(fragment, self.game_java)

    def test_advanced_recipe_checks_use_native_inputs_and_results(self):
        shapeless = {"type": "minecraft:crafting_shapeless", "ingredients": ["workshop:chip", "minecraft:clay_ball"],
                     "result": {"id": "workshop:glaze", "count": 2}}
        furnace = {"type": "minecraft:smelting", "ingredient": "workshop:glaze",
                   "result": {"id": "workshop:fired", "count": 1}, "cookingtime": 200, "experience": 0.0}
        self.convert(entry("recipe_shapeless", "glaze", recipe_json=shapeless),
                     entry("recipe_furnace", "fire", recipe_json=furnace))
        for name, kind, recipe in (("glaze", "recipe_shapeless", shapeless), ("fire", "recipe_furnace", furnace)):
            self.assertEqual(json.loads(self.read(f"{RES}/data/workshop/recipe/{name}.json")), recipe)
            self.assert_instance(f"{kind}/workshop/{name}")
        self.assertGreater(json.loads(self.read(f"{INSTANCES}/recipe_furnace/workshop/fire.json"))["max_ticks"], 200)
        for fragment in ('checkRecipe(test, "workshop:glaze", 2, 1, "workshop:glaze", 2, '
                         '"minecraft:clay_ball", "workshop:chip")', 'checkSmelting(test, "workshop:fire", '
                         '"workshop:glaze", "workshop:fired", 1)', "getRecipeFor(RecipeType.SMELTING",
                         "Blocks.FURNACE", "test.succeedWhen(", "furnace.getItem(2)"):
            self.assertIn(fragment, self.game_java)

    def test_custom_drops_are_compared_without_self_drop_fallback(self):
        drop = {"type": "minecraft:item", "name": "workshop:chip",
                "modifier": {"type": "minecraft:set_count", "count": 3}}
        fixed = {"type": "minecraft:block", "pools": [{"rolls": 2, "entries": [drop]}]}
        random = {"type": "minecraft:block", "pools": [{"rolls": {"type": "minecraft:uniform", "min": 0, "max": 2},
                                                       "entries": [drop]}]}
        self.convert(entry("block", "fixed", loot_json=fixed), entry("block", "random", loot_json=random),
                     entry("block", "plain"))
        self.assertEqual(json.loads(self.read(f"{RES}/data/workshop/loot_table/blocks/fixed.json")), fixed)
        self.assertEqual(json.loads(self.read(f"{RES}/data/workshop/loot_table/blocks/random.json")), random)
        self.assert_instance("block/workshop/fixed")
        self.assertIn('checkBlock(test, "workshop:fixed", Map.ofEntries(Map.entry("workshop:chip", 6L)))', self.game_java)
        self.assertIn('checkBlock(test, "workshop:random", null)', self.game_java)
        self.assertIn('checkBlock(test, "workshop:plain")', self.game_java)
        self.assertIn("Block.getDrops(", self.game_java)
        self.assertIn("test.assertValueEqual(actual, expected", self.game_java)

    def test_shape_registration_is_dependency_ordered_and_wall_tag_is_exact(self):
        base = entry("block", "z_base")
        stairs = entry("block", "a_stairs", block_plan=verified_native_shape(
            "workshop:a_stairs", "stairs", "s", base_block=base.id), textures={"s": b"stairs"})
        slab = entry("block", "slab", block_plan=verified_native_shape("workshop:slab", "slab", "s"),
                     textures={"s": b"slab"})
        walls = [entry("block", name, block_plan=verified_native_shape(f"workshop:{name}", "wall", "w"),
                       textures={"w": b"wall"}) for name in ("z_wall", "a_wall")]
        content = (stairs, base, *walls, slab)
        self.convert(*content)
        before = self.snapshot()
        self.convert(*reversed(content))
        self.assertEqual(self.snapshot(), before)
        self.assertLess(self.main_java.index('registerBlock("workshop", "z_base");'),
                        self.main_java.index('registerBlock("workshop", "a_stairs", blockKey ->'))
        self.assertLess(self.main_java.index("factory.apply(blockKey)"), self.main_java.index("new BlockItem("))
        self.assertEqual(json.loads(self.read(f"{RES}/data/minecraft/tags/block/walls.json")), {
            "replace": False, "values": ["workshop:a_wall", "workshop:z_wall"]})
        for path in ("block_stairs/workshop/a_stairs", "block_slab/workshop/slab", "block_wall/workshop/a_wall"):
            self.assert_instance(path)
        self.assertEqual(set(json.loads(self.read(LEDGER))["files"]), set(before) - {LEDGER})
        self.convert(base)
        self.assertNotIn(f"{RES}/data/minecraft/tags/block/walls.json", self.snapshot())

    def test_incomplete_or_unsafe_family_plans_do_not_write(self):
        self.convert(entry("item", "plain"))
        before = self.snapshot()
        invalid = (
            (entry("item", "bad", equipment=EquipmentPlan("manual")), "invalid equipment plan: workshop:bad"),
            (entry("block", "bad", block_plan=BlockPlan("workshop:bad", "pillar", ("missing",)), textures={}),
             "missing block texture: workshop:bad"),
            (entry("recipe_furnace", "bad"), "missing or invalid recipe payload: workshop:bad"),
            (entry("block", "bad", block_plan=verified_native_shape("workshop:bad", "stairs", "s",
                 base_block="other:missing"), textures={"s": b"stairs"}), "unresolved stair base: other:missing"),
            (entry("unsupported_kind", "bad"), "unsupported planned kind: unsupported_kind"),
            (entry("item", "bad", id='workshop:bad\"'), 'invalid generated identifier: \'workshop:bad"\''),
        )
        for item, message in invalid:
            with self.subTest(message=message):
                with self.assertRaises(InputError) as error:
                    self.convert(item)
                self.assertEqual(str(error.exception), message)
                self.assertEqual(self.snapshot(), before)

    def test_ledger_rejects_paths_outside_new_reserved_shapes(self):
        self.convert(entry("item", "plain"))
        ledger = self.output / LEDGER
        original = json.loads(ledger.read_bytes())["files"]
        for outside in (f"{RES}/data/minecraft/tags/block/slabs.json",
                        f"{RES}/assets/workshop/textures/block/other/plain.png",
                        f"{RES}/assets/workshop/models/bedrock_port_pillar_horizontal/nested/plain.json",
                        f"{INSTANCES}/recipe_furnace/workshop/nested/plain.json",
                        f"{INSTANCES}/recipe_furnace/minecraft/plain.json"):
            with self.subTest(outside=outside):
                ledger.write_text(json.dumps({"files": {**original, outside: "0" * 64}}), encoding="utf-8")
                before = self.snapshot()
                with self.assertRaisesRegex(InputError, "^invalid generated ownership manifest$"):
                    self.convert(entry("item", "plain"))
                self.assertEqual(self.snapshot(), before)
