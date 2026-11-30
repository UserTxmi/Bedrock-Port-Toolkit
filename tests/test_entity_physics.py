import json
import unittest

from bedrock_port.entity_physics import analyze_physics


class EntityPhysicsTests(unittest.TestCase):
    def test_typed_profile_preserves_explicit_values_in_source_units(self):
        components = {
            "minecraft:health": {"value": 7.5, "min": 1, "max": 24},
            "minecraft:attack": {"damage": 3.5},
            "minecraft:movement": {"value": 0.23, "max": 0.5},
            "minecraft:knockback_resistance": {"value": 0.25, "max": 0.75},
            "minecraft:collision_box": {"width": 0.75, "height": 1.25},
            "minecraft:physics": {"has_collision": False, "has_gravity": True},
            "minecraft:pushable": {"is_pushable": False, "is_pushable_by_piston": True},
        }
        original = json.loads(json.dumps(components))
        result = analyze_physics(components)
        self.assertEqual(result, {
            "values": {
                "health": {"current": 7.5, "min": 1, "max": 24},
                "attack_damage": 3.5,
                "movement_speed": {"value": 0.23, "max": 0.5},
                "knockback_resistance": {"value": 0.25, "max": 0.75},
                "collision_box": {"width": 0.75, "height": 1.25},
                "physics": {"has_collision": False, "has_gravity": True},
                "pushable": {"is_pushable": False, "is_pushable_by_piston": True},
            },
            "accepted": sorted(components),
            "rejected": {},
        })
        self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)
        result["values"]["physics"]["has_collision"] = True
        self.assertEqual(components, original)

    def test_missing_fields_and_unowned_components_do_not_imply_defaults(self):
        self.assertEqual(analyze_physics({}), {"values": {}, "accepted": [], "rejected": {}})
        for health, expected in (({"value": 4}, {"current": 4}), ({"max": 18}, {"max": 18})):
            with self.subTest(health=health):
                self.assertEqual(analyze_physics({
                    "minecraft:health": health,
                    "minecraft:physics": {"has_gravity": False},
                    "minecraft:pushable": {"is_pushable": False},
                    "minecraft:movement.basic": {},
                    "minecraft:navigation.walk": {},
                    "minecraft:behavior.melee_attack": {},
                    "minecraft:type_family": {},
                    "movement": {"value": 1},
                }), {
                    "values": {"health": expected, "physics": {"has_gravity": False},
                               "pushable": {"is_pushable": False}},
                    "accepted": ["minecraft:health", "minecraft:physics", "minecraft:pushable"],
                    "rejected": {},
                })

    def test_numeric_boundaries_are_inclusive_except_dimensions_and_max_health_floor(self):
        components = {
            "minecraft:health": {"value": 0, "max": 1},
            "minecraft:attack": {"damage": 2048},
            "minecraft:movement": {"value": 0, "max": 1024},
            "minecraft:knockback_resistance": {"value": 0, "max": 1},
            "minecraft:collision_box": {"width": 0.0009765625, "height": 64},
        }
        self.assertEqual(analyze_physics(components), {
            "values": {"health": {"current": 0, "max": 1}, "attack_damage": 2048,
                       "movement_speed": {"value": 0, "max": 1024},
                       "knockback_resistance": {"value": 0, "max": 1},
                       "collision_box": {"width": 0.0009765625, "height": 64}},
            "accepted": sorted(components), "rejected": {},
        })

    def assert_rejected(self, component, payload, reason):
        key = "minecraft:" + component
        # A rejected component must not suppress another, or emit partial values.
        self.assertEqual(analyze_physics({key: payload, "minecraft:pushable": {"is_pushable": True}}), {
            "values": {"pushable": {"is_pushable": True}},
            "accepted": ["minecraft:pushable"], "rejected": {key: reason},
        })

    def test_invalid_numeric_values_and_bounds(self):
        for value in (True, False, None, "1", [], {}, float("nan"), float("inf"), -float("inf"), -1,
                      10**1000):
            with self.subTest(value=value):
                self.assert_rejected("movement", {"value": value}, "value: expected a number in [0, 1024]")
        for component, payload, reason in (
            ("health", {"value": 1025}, "value: expected a number in [0, 1024]"),
            ("health", {"max": 0.5}, "max: expected a number in [1, 1024]"),
            ("health", {"min": -1, "max": 24}, "min: expected a number in [0, 1024]"),
            ("attack", {"damage": 2049}, "damage: expected a number in [0, 2048]"),
            ("knockback_resistance", {"value": 1.1}, "value: expected a number in [0, 1]"),
            ("collision_box", {"width": 0, "height": 1}, "width: expected a number in [0.0009765625, 64]"),
            ("collision_box", {"width": 1, "height": 65}, "height: expected a number in [0.0009765625, 64]"),
        ):
            with self.subTest(component=component, payload=payload):
                self.assert_rejected(component, payload, reason)

    def test_rejects_inconsistent_bounds(self):
        for component, payload, reason in (
            ("health", {"value": 9, "max": 8}, "value must not exceed max"),
            ("health", {"value": 2, "min": 3}, "value must not be below min"),
            ("health", {"min": 5, "max": 4}, "min must not exceed max"),
            ("movement", {"value": 1, "max": 0.5}, "value must not exceed max"),
            ("knockback_resistance", {"value": 1, "max": 0.5}, "value must not exceed max"),
        ):
            with self.subTest(component=component, payload=payload):
                self.assert_rejected(component, payload, reason)

    def test_rejects_unsupported_fields_shapes_and_nonboolean_flags_atomically(self):
        for component, payload, reason in (
            ("health", 20, "expected an object"),
            ("health", {"min": 0}, "expected value or max"),
            ("attack", {"damage": {"range_min": 2, "range_max": 5}}, "damage: expected a number in [0, 2048]"),
            ("attack", {"damage": 2, "effect_name": "example"}, "unsupported fields"),
            ("movement", {"max": 1}, "missing required field: value"),
            ("knockback_resistance", {}, "missing required field: value"),
            ("collision_box", {"width": 0.75}, "missing required field: height"),
            ("physics", {}, "expected at least one explicit field"),
            ("physics", {"has_collision": True, "has_gravity": 1}, "has_gravity: expected a boolean"),
            ("physics", {"has_gravity": True, "other": False}, "unsupported fields"),
        ):
            with self.subTest(component=component, payload=payload):
                self.assert_rejected(component, payload, reason)
        for payload, reason in (
            ({}, "expected at least one explicit field"),
            ({"is_pushable": False, "is_pushable_by_piston": "false"}, "is_pushable_by_piston: expected a boolean"),
        ):
            self.assertEqual(analyze_physics({"minecraft:pushable": payload}), {
                "values": {}, "accepted": [], "rejected": {"minecraft:pushable": reason},
            })

    def test_requires_a_component_dict(self):
        with self.assertRaisesRegex(TypeError, "components must be a dict"):
            analyze_physics([])
