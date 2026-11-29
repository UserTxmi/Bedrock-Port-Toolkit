import copy
import unittest

from bedrock_port.equipment import (
    plan_equipment, render_equipment_item_model, render_equipment_registration,
)


def item(components, identifier="sample:reed"):
    return {"description": {"identifier": identifier}, "components": components}


class EquipmentTests(unittest.TestCase):
    def test_tool_capacity_and_explicit_handheld_model(self):
        body = item({"minecraft:icon": {"textures": {"default": "reed"}},
                     "minecraft:durability": {"max_durability": 137,
                                              "damage_chance": {"min": 100, "max": 100}},
                     "minecraft:max_stack_size": 1, "minecraft:hand_equipped": True})
        original = copy.deepcopy(body)
        plan = plan_equipment(body)
        self.assertEqual(body, original)
        self.assertEqual((plan.status, plan.identifier, plan.stack_size, plan.durability,
                          plan.damage_bonus, plan.slot, plan.handheld, plan.reasons),
                         ("planned", "sample:reed", 1, 137, None, None, True, ()))
        self.assertEqual(render_equipment_registration(plan), '''        {
            var id = Identifier.fromNamespaceAndPath("sample", "reed");
            var key = ResourceKey.create(Registries.ITEM, id);
            var properties = new Item.Properties().setId(key).durability(137);
            Registry.register(BuiltInRegistries.ITEM, key, new Item(properties));
        }''')
        self.assertEqual(render_equipment_item_model(plan), (
            "assets/sample/models/item/reed.json",
            {"parent": "minecraft:item/handheld", "textures": {"layer0": "sample:item/reed"}},
        ))

    def test_damage_is_a_main_hand_bonus_not_a_material_or_attack_speed(self):
        plan = plan_equipment(item({"minecraft:damage": 7, "minecraft:max_stack_size": 16}))
        self.assertEqual((plan.status, plan.stack_size, plan.damage_bonus, plan.slot, plan.reasons),
                         ("planned", 16, 7, None, ()))
        rendered = render_equipment_registration(plan)
        self.assertIn(".setId(key).stacksTo(16)", rendered)
        self.assertIn("Attributes.ATTACK_DAMAGE, new AttributeModifier(Item.BASE_ATTACK_DAMAGE_ID, 7, "
                      "AttributeModifier.Operation.ADD_VALUE), EquipmentSlotGroup.MAINHAND)", rendered)
        self.assertNotIn("ATTACK_SPEED", rendered)
        self.assertNotIn(".durability(", rendered)
        self.assertIsNone(render_equipment_item_model(plan))

    def test_explicit_player_armor_slots(self):
        for source, target in (("head", "HEAD"), ("chest", "CHEST"),
                               ("legs", "LEGS"), ("feet", "FEET")):
            with self.subTest(slot=source):
                plan = plan_equipment(item({"minecraft:wearable": {"slot": f"slot.armor.{source}",
                                                                   "protection": 0},
                                            "minecraft:durability": {"max_durability": 23}}))
                self.assertEqual((plan.status, plan.stack_size, plan.durability, plan.slot, plan.reasons),
                                 ("planned", 1, 23, target, ()))
                rendered = render_equipment_registration(plan)
                self.assertIn(f".equippable(EquipmentSlot.{target})", rendered)
                self.assertIn(".durability(23)", rendered)
                self.assertNotIn("Attributes.ARMOR", rendered)
                self.assertIsNone(render_equipment_item_model(plan))

    def test_wearable_with_no_protection_or_durability_has_only_its_slot(self):
        plan = plan_equipment(item({"minecraft:wearable": {"slot": "slot.armor.head"}}))
        self.assertEqual((plan.status, plan.durability, plan.stack_size, plan.reasons),
                         ("planned", None, 1, ()))
        rendered = render_equipment_registration(plan)
        self.assertIn(".stacksTo(1).equippable(EquipmentSlot.HEAD)", rendered)
        self.assertNotIn(".durability(", rendered)
        self.assertNotIn(".attributes(", rendered)
        self.assertIsNone(render_equipment_item_model(plan))

    def test_no_inference_from_identifier_or_menu(self):
        body = item({"minecraft:icon": "plain", "minecraft:max_stack_size": 1}, "sample:diamond_sword")
        body["description"]["menu_category"] = {"category": "equipment"}
        plan = plan_equipment(body)
        self.assertEqual((plan.status, plan.reasons), ("not_applicable", ()))
        self.assertIsNone(render_equipment_registration(plan))
        self.assertIsNone(render_equipment_item_model(plan))
        plan = plan_equipment(item({"minecraft:hand_equipped": False}))
        self.assertEqual((plan.status, plan.reasons), ("not_applicable", ()))
        self.assertIsNone(render_equipment_registration(plan))
        self.assertIsNone(render_equipment_item_model(plan))

    def test_manual_reasons_are_concrete_and_never_emit_a_partial_item(self):
        components = {"minecraft:damage": 7,
                      "minecraft:digger": {"destroy_speeds": [{"block": {"tags": "q.any_tag('stone')"},
                                                              "speed": 5}]},
                      "minecraft:wearable": {"slot": "slot.armor.head", "protection": 4},
                      "minecraft:repairable": {"repair_items": []},
                      "sample:effect": {}}
        reasons = (
            "minecraft:digger: Bedrock block selectors, mining speeds and harvest/drop behavior need a Java tool rule mapping",
            "minecraft:repairable: Bedrock repair ingredients and repair amounts need Java repair rules",
            "minecraft:wearable.protection: Java armor does not use Bedrock's damage reduction formula",
            "sample:effect: no equipment conversion rule for this component",
        )
        for entries in (components.items(), reversed(tuple(components.items()))):
            body = item(dict(entries))
            original = copy.deepcopy(body)
            plan = plan_equipment(body)
            self.assertEqual((plan.status, plan.reasons), ("manual", reasons))
            self.assertIsNone(render_equipment_registration(plan))
            self.assertIsNone(render_equipment_item_model(plan))
            self.assertEqual(body, original)

    def test_rejects_invalid_or_non_equivalent_values(self):
        cases = (
            ({"minecraft:durability": {"max_durability": True}},
             "minecraft:durability.max_durability: expected an integer from 1 to 2147483647"),
            ({"minecraft:durability": {"max_durability": 2**31}},
             "minecraft:durability.max_durability: expected an integer from 1 to 2147483647"),
            ({"minecraft:durability": {"max_durability": 40, "damage_chance": {"min": 10, "max": 50}},
              "minecraft:max_stack_size": 1},
             "minecraft:durability.damage_chance: Java durability has no equivalent Bedrock per-use chance"),
            ({"minecraft:durability": {"max_durability": 40, "damage_chance": {"min": 100.0, "max": 100}},
              "minecraft:max_stack_size": 1},
             "minecraft:durability.damage_chance: expected integer min and max percentages in ascending order"),
            ({"minecraft:wearable": {"slot": "slot.armor.head"}, "minecraft:max_stack_size": 8},
             "minecraft:max_stack_size: Bedrock player armor slots require nonstackable items"),
            ({"minecraft:durability": {"max_durability": 40}, "minecraft:max_stack_size": 8},
             "minecraft:max_stack_size: Java damageable items cannot stack"),
            ({"minecraft:durability": {"max_durability": 40}},
             "minecraft:max_stack_size: specify 1 for a damageable item outside a player armor slot"),
            ({"minecraft:damage": -1},
             "minecraft:damage: expected an integer bonus from 0 to 2047 for a player with base damage 1"),
            ({"minecraft:damage": 2048},
             "minecraft:damage: expected an integer bonus from 0 to 2047 for a player with base damage 1"),
            ({"minecraft:damage": 4, "minecraft:max_stack_size": True},
             "minecraft:max_stack_size: expected an integer from 1 to 64"),
            ({"minecraft:hand_equipped": "true"}, "minecraft:hand_equipped: expected a boolean"),
            ({"minecraft:wearable": {"slot": "slot.weapon.offhand"}},
             "minecraft:wearable.slot: only the four player armor slots have an automatic mapping"),
            ({"minecraft:wearable": {"slot": "slot.armor.legs", "protection": False}},
             "minecraft:wearable.protection: expected a nonnegative integer"),
            ({"minecraft:wearable": {"slot": "slot.armor.legs", "custom": 1}},
             "minecraft:wearable.custom: unsupported field"),
        )
        for components, reason in cases:
            with self.subTest(components=components):
                plan = plan_equipment(item(components))
                self.assertEqual((plan.status, plan.reasons), ("manual", (reason,)))
                self.assertIsNone(render_equipment_registration(plan))
                self.assertIsNone(render_equipment_item_model(plan))

    def test_rejects_malformed_definition_and_unsafe_identifier(self):
        for body, reason in (({}, "components: expected an object"),
                             (item({"minecraft:damage": 2}, 'sample:bad";'),
                              "description.identifier: expected a custom namespaced identifier"),
                             (item({"minecraft:damage": 2}, "minecraft:stick"),
                              "description.identifier: expected a custom namespaced identifier")):
            with self.subTest(body=body):
                plan = plan_equipment(body)
                self.assertEqual((plan.status, plan.reasons), ("manual", (reason,)))
                self.assertIsNone(render_equipment_registration(plan))
                self.assertIsNone(render_equipment_item_model(plan))
