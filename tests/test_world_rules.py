from copy import deepcopy
import json
import unittest

from bedrock_port.custom_biomes import CustomBiomeResolver, plan_custom_biome, plan_custom_biome_rule
from bedrock_port.world_rules import plan_feature_rule


def native_surface_rule():
    """Original input for a native fixture with a configured feature in vanilla desert."""
    return {"format_version": "1.21.60", "minecraft:feature_rules": {
        "description": {"identifier": "fixture:desert_marker_rule", "places_feature": "fixture:marker"},
        "conditions": {
            "placement_pass": "surface_pass",
            "minecraft:biome_filter": {"test": "has_biome_tag", "value": "desert"},
        },
        "distribution": {
            "iterations": 4,
            "x": {"distribution": "uniform", "extent": [0, 15]},
            "z": {"distribution": "uniform", "extent": [0, 15]},
            "y": "q.heightmap(v.worldx, v.worldz)",
        },
    }}


def resolve(id_):
    return {"fixture:marker": "fixture:configured/desert_marker"}.get(id_)


class FeatureRuleTests(unittest.TestCase):
    def check_manual(self, document, reason, resolver=resolve, id_="fixture:desert_marker_rule"):
        before = deepcopy(document)
        plan = plan_feature_rule(document, resolver)
        self.assertEqual(document, before)
        self.assertEqual((plan.status, plan.id, plan.reason), ("manual", id_, reason))
        self.assertEqual((plan.feature_id, plan.placed_feature, plan.biome_selector,
                          plan.dimension, plan.generation_step, plan.limitations), (None,) * 5 + ((),))

    def test_original_native_surface_fixture(self):
        document = native_surface_rule()
        before = deepcopy(document)
        plan = plan_feature_rule(document, resolve)
        self.assertEqual(plan, plan_feature_rule(document, resolve))
        self.assertEqual(document, before)
        self.assertEqual((plan.status, plan.reason, plan.id, plan.feature_id), (
            "planned", None, "fixture:desert_marker_rule", "fixture:configured/desert_marker"))
        self.assertEqual((plan.biome_selector, plan.dimension, plan.generation_step), (
            "minecraft:desert", "minecraft:overworld", "VEGETAL_DECORATION"))
        self.assertEqual(json.loads(json.dumps(plan.placed_feature)), {
            "feature": "fixture:configured/desert_marker",
            "placement": [{"type": "minecraft:count", "count": 4}, {"type": "minecraft:in_square"},
                          {"type": "minecraft:heightmap", "heightmap": "WORLD_SURFACE_WG"},
                          {"type": "minecraft:biome"}],
        })
        limits = " ".join(plan.limitations)
        for boundary in ("seed", "chunk", "heightmap", "dimension", "stage"):
            self.assertIn(boundary, limits)

    def test_underground_fixed_count_and_absolute_uniform_range(self):
        document = native_surface_rule()
        body = document["minecraft:feature_rules"]
        body["conditions"].update(placement_pass="underground_pass", **{
            "minecraft:biome_filter": {"test": "has_biome_tag", "operator": "equals", "value": "overworld"},
        })
        body["distribution"].update(iterations=256, y={"distribution": "uniform", "extent": [-64, 319]},
                                    coordinate_eval_order="xzy")
        for axis in ("x", "z"):
            body["distribution"][axis]["extent"] = [0, 16]
        plan = plan_feature_rule(document, resolve)
        self.assertEqual((plan.status, plan.reason, plan.biome_selector, plan.dimension, plan.generation_step),
                         ("planned", None, "#minecraft:is_overworld", "minecraft:overworld", "UNDERGROUND_ORES"))
        self.assertEqual(plan.placed_feature, {"feature": "fixture:configured/desert_marker", "placement": [
            {"type": "minecraft:count", "count": 256}, {"type": "minecraft:in_square"},
            {"type": "minecraft:height_range", "height": {"type": "minecraft:uniform",
                "min_inclusive": {"absolute": -64}, "max_inclusive": {"absolute": 319}}},
            {"type": "minecraft:biome"},
        ]})

    def test_reciprocal_chance_gates_count_and_fixed_height(self):
        document = native_surface_rule()
        body = document["minecraft:feature_rules"]
        body["conditions"]["placement_pass"] = "after_surface_pass"
        for chance, expected in ((25, 4), ({"numerator": 2, "denominator": 10}, 5), (100, None)):
            with self.subTest(chance=chance):
                body["distribution"].update(scatter_chance=chance, y=10)
                plan = plan_feature_rule(document, resolve)
                self.assertEqual((plan.status, plan.reason, plan.generation_step),
                                 ("planned", None, "VEGETAL_DECORATION"))
                modifiers = [] if expected is None else [{"type": "minecraft:rarity_filter", "chance": expected}]
                self.assertEqual(plan.placed_feature, {"feature": "fixture:configured/desert_marker", "placement": [
                    *modifiers, {"type": "minecraft:count", "count": 4}, {"type": "minecraft:in_square"},
                    {"type": "minecraft:height_range", "height": {"absolute": 10}}, {"type": "minecraft:biome"},
                ]})

    def test_xyz_accepts_only_independent_supported_heights(self):
        for height in (-64, 319, {"distribution": "uniform", "extent": [10, 12]}):
            with self.subTest(height=height):
                document = native_surface_rule()
                distribution = document["minecraft:feature_rules"]["distribution"]
                distribution.update(y=height, coordinate_eval_order="xzy")
                expected = plan_feature_rule(document, resolve)
                self.assertEqual(expected.status, "planned")
                distribution["coordinate_eval_order"] = "xyz"
                before = deepcopy(document)
                self.assertEqual(plan_feature_rule(document, resolve), expected)
                self.assertEqual(document, before)
                self.check_manual(document, "unresolved configured feature: fixture:marker", lambda _: None)
        distribution.update(y="query.heightmap(variable.worldx,variable.worldz)")
        self.check_manual(document, "unsupported coordinate evaluation order")
        distribution.update(y="v.worldx")
        self.check_manual(document, "unsupported coordinate evaluation order")
        distribution.update(y=320)
        self.check_manual(document, "unsupported coordinate evaluation order")
        distribution.update(y=10, coordinate_eval_order="yxz")
        self.check_manual(document, "unsupported coordinate evaluation order")

    def test_custom_biome_rule_preserves_dependent_xyz_rejection(self):
        from tests.test_custom_biomes import lagoon, leaf, rule

        document = rule(leaf("fixture:damp"))
        document["minecraft:feature_rules"]["distribution"]["coordinate_eval_order"] = "xyz"
        before = deepcopy(document)
        selector = CustomBiomeResolver([plan_custom_biome(lagoon())])
        plan = plan_custom_biome_rule(document, self.fail, selector)
        self.assertEqual((plan.status, plan.reason, plan.biome_ids, plan.placed_feature),
                         ("manual", "unsupported coordinate evaluation order", (), None))
        self.assertEqual(document, before)

    def test_simple_singleton_filter_and_long_heightmap_alias(self):
        document = native_surface_rule()
        body = document["minecraft:feature_rules"]
        leaf = body["conditions"]["minecraft:biome_filter"]
        body["conditions"]["minecraft:biome_filter"] = [{"all_of": [dict(leaf, operator="==")]}]
        body["distribution"]["y"] = "query.heightmap(variable.worldx,variable.worldz)"
        self.assertEqual(plan_feature_rule(document, resolve), plan_feature_rule(native_surface_rule(), resolve))

    def test_unknown_negated_wildcard_and_compound_filters_are_manual(self):
        for filter_, reason in (
            ({"test": "has_biome_tag", "value": "fixture:moon"}, "unmapped biome tag: fixture:moon"),
            ({"test": "has_biome_tag", "value": "*"}, "unmapped biome tag: *"),
            ({"test": "has_biome_tag", "operator": "!=", "value": "desert"}, "unsupported biome filter"),
            ({"all_of": [{"test": "has_biome_tag", "value": "overworld"},
                         {"test": "has_biome_tag", "value": "desert"}]}, "unsupported biome filter"),
            ({"any_of": []}, "unsupported biome filter"),
            ({"test": "has_biome_tag", "subject": "other", "value": "desert"}, "unsupported biome filter"),
            ({"test": "has_biome_tag", "value": []}, "unsupported biome filter"),
        ):
            with self.subTest(filter=filter_):
                document = native_surface_rule()
                document["minecraft:feature_rules"]["conditions"]["minecraft:biome_filter"] = filter_
                self.check_manual(document, reason)

    def test_unrepresentable_or_out_of_bounds_distribution_is_manual(self):
        for fields, reason in (
            ({"iterations": True}, "iterations must be an integer from 1 to 256"),
            ({"iterations": 0}, "iterations must be an integer from 1 to 256"),
            ({"iterations": 257}, "iterations must be an integer from 1 to 256"),
            ({"iterations": "math.random(1, 4)"}, "iterations must be an integer from 1 to 256"),
            ({"x": {"distribution": "uniform", "extent": [-1, 15]}}, "x must use chunk-wide uniform scatter"),
            ({"z": {"distribution": "uniform", "extent": [0, 17]}}, "z must use chunk-wide uniform scatter"),
            ({"x": {"distribution": "uniform", "extent": [False, 15]}}, "x must use chunk-wide uniform scatter"),
            ({"z": {"distribution": "gaussian", "extent": [0, 15]}}, "z must use chunk-wide uniform scatter"),
            ({"y": "q.heightmap(v.worldx, v.worldz) - 1"}, "unsupported y distribution"),
            ({"y": "q.heightmap(v.worldz, v.worldx)"}, "unsupported y distribution"),
            ({"y": -65}, "unsupported y distribution"),
            ({"y": {"distribution": "uniform", "extent": [6, 5]}}, "unsupported y distribution"),
            ({"y": {"distribution": "uniform", "extent": [0, 320]}}, "unsupported y distribution"),
            ({"coordinate_eval_order": "xyz"}, "unsupported coordinate evaluation order"),
            ({"scatter_chance": 70}, "scatter_chance must be an exact reciprocal probability"),
            ({"scatter_chance": {"numerator": 3, "denominator": 8}}, "scatter_chance must be an exact reciprocal probability"),
            ({"scatter_chance": 0}, "invalid scatter_chance"),
            ({"scatter_chance": True}, "invalid scatter_chance"),
            ({"scatter_chance": None}, "invalid scatter_chance"),
            ({"scatter_chance": {"numerator": 1, "denominator": 2147483648}}, "invalid scatter_chance"),
            ({"scatter_chance": {"numerator": 1, "denominator": 0}}, "invalid scatter_chance"),
            ({"project_input_to_floor": True}, "unsupported feature rule distribution fields"),
        ):
            with self.subTest(fields=fields):
                document = native_surface_rule()
                document["minecraft:feature_rules"]["distribution"].update(fields)
                self.check_manual(document, reason)

    def test_stage_missing_filter_and_unresolved_dependencies_are_manual(self):
        document = native_surface_rule()
        self.check_manual(document, "unresolved configured feature: fixture:marker", lambda _: None)
        self.check_manual(document, "invalid configured feature identifier", lambda _: "fixture:../missing")
        conditions = document["minecraft:feature_rules"]["conditions"]
        for stage in ("sky_pass", "first_pass", "before_surface_pass", "final_pass"):
            with self.subTest(stage=stage):
                conditions["placement_pass"] = stage
                self.check_manual(document, "unsupported feature rule placement pass", self.fail)
        del conditions["minecraft:biome_filter"]
        self.check_manual(document, "expected placement_pass and minecraft:biome_filter")

    def test_invalid_documents_and_identifiers_are_manual(self):
        self.check_manual(None, "expected a minecraft:feature_rules document", id_=None)
        document = native_surface_rule()
        description = document["minecraft:feature_rules"]["description"]
        for bad in ("fixture:../escape", "fixture:nul", "minecraft:desert_marker_rule", "fixture:world//marker"):
            with self.subTest(bad=bad):
                description["identifier"] = bad
                self.check_manual(document, "invalid placed feature identifier", id_=None)
        description.update(identifier="fixture:desert_marker_rule", places_feature="marker")
        self.check_manual(document, "invalid places_feature identifier")
