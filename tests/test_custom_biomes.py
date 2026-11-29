from copy import deepcopy
import json
import unittest

from bedrock_port import biome_native, custom_biomes
from tests.test_world_rules import native_surface_rule, resolve


FILTER = "minecraft:biome_filter"


def lagoon(name="fixture:lagoon", tags=("fixture:damp", "overworld")):
    return {"format_version": "1.21.110", "minecraft:biome": {
        "description": {"identifier": name},
        "components": {
            "minecraft:climate": {"temperature": 0.6, "downfall": 0.8},
            "minecraft:tags": {"tags": list(tags)},
        },
    }}


def leaf(value, test="has_biome_tag"):
    return {"test": test, "operator": "equals", "value": value}


def rule(filter_):
    document = native_surface_rule()
    document["minecraft:feature_rules"]["conditions"][FILTER] = filter_
    return document


class CustomBiomeTests(unittest.TestCase):
    def test_registry_only_biome_has_native_payload_and_explicit_omissions(self):
        document = lagoon()
        document["minecraft:biome"]["components"].update({
            "minecraft:replace_biomes": {"replacements": [{"dimension": "minecraft:overworld",
                "targets": ["minecraft:plains"], "amount": 0.25, "noise_frequency_scale": 0.75}]},
            "minecraft:surface_builder": {"builder": {"type": "minecraft:overworld"}},
            "minecraft:overworld_height": {"noise_type": "default"},
        })
        before = deepcopy(document)
        plan = custom_biomes.plan_custom_biome(document)
        self.assertEqual(document, before)
        self.assertEqual((plan.status, plan.id, plan.reason, plan.availability, plan.tags),
                         ("planned", "fixture:lagoon", None, "registry_only", ("fixture:damp", "overworld")))
        self.assertEqual(json.loads(json.dumps(biome_native.biome_resources(plan))), {
            "data/fixture/worldgen/biome/lagoon.json": {
                "temperature": 0.6, "downfall": 0.8, "has_precipitation": True,
                "effects": {"water_color": "#3f76e4"}, "carvers": [], "features": [],
            },
        })
        limits = " ".join(plan.limitations)
        for term in ("natural", "mob", "surface", "climate", "minecraft:overworld_height", "minecraft:replace_biomes"):
            self.assertIn(term, limits)

    def test_optional_climate_fields_and_unmapped_climate_controls(self):
        document = lagoon(tags=())
        document["minecraft:biome"]["components"]["minecraft:climate"] = {
            "temperature": 0.4, "snow_accumulation": [0, 1],
        }
        plan = custom_biomes.plan_custom_biome(document)
        self.assertEqual((plan.status, plan.tags, plan.payload["downfall"]), ("planned", (), 0.5))
        self.assertIn("snow_accumulation", " ".join(plan.limitations))

    def test_bad_declarations_cannot_register_or_select(self):
        for name, changes, reason in (
            ("minecraft:plains", {}, "invalid custom biome identifier"),
            ("fixture:../escape", {}, "invalid custom biome identifier"),
            ("fixture:lagoon", {"minecraft:tags": {"tags": ["*"]}}, "invalid custom biome tags"),
            ("fixture:lagoon", {"minecraft:climate": {"temperature": True}}, "invalid custom biome temperature"),
            ("fixture:lagoon", {"minecraft:climate": {"downfall": float("inf")}}, "invalid custom biome downfall"),
        ):
            with self.subTest(name=name, changes=changes):
                document = lagoon(name)
                document["minecraft:biome"]["components"].update(changes)
                plan = custom_biomes.plan_custom_biome(document)
                self.assertEqual((plan.status, plan.reason, plan.payload, plan.tags), ("manual", reason, None, ()))
                self.assertEqual(biome_native.biome_resources(plan), {})
                selector = custom_biomes.CustomBiomeResolver([plan])
                with self.assertRaisesRegex(ValueError, "unresolved custom biome tag"):
                    selector.select(leaf("fixture:damp"))

    def test_exact_tags_and_ids_attach_only_to_declared_matching_biomes(self):
        selector = custom_biomes.CustomBiomeResolver([custom_biomes.plan_custom_biome(d) for d in (
            lagoon("fixture:reedbeds"), lagoon(), lagoon("fixture:dry", ("fixture:dry",)),
        )])
        for filter_, expected in (
            (leaf("fixture:damp"), ["fixture:lagoon", "fixture:reedbeds"]),
            (leaf("overworld"), ["fixture:lagoon", "fixture:reedbeds"]),
            (leaf("fixture:lagoon", "is_biome"), ["fixture:lagoon"]),
            ({"any_of": [leaf("fixture:damp"), {"all_of": [leaf("fixture:dry")]}]},
             ["fixture:dry", "fixture:lagoon", "fixture:reedbeds"]),
            ({"all_of": [[leaf("fixture:damp")], leaf("fixture:reedbeds", "is_biome")]}, ["fixture:reedbeds"]),
        ):
            with self.subTest(filter=filter_):
                document = rule(filter_)
                before = deepcopy(document)
                plan = custom_biomes.plan_custom_biome_rule(document, resolve, selector)
                self.assertEqual(document, before)
                self.assertEqual((plan.status, plan.reason, plan.biome_ids), ("planned", None, tuple(expected)))
                resources = biome_native.custom_rule_resources(plan)
                self.assertEqual(resources, {
                    "data/fixture/worldgen/placed_feature/desert_marker_rule.json": {
                        "feature": "fixture:configured/desert_marker", "placement": [
                            {"type": "minecraft:count", "count": 4}, {"type": "minecraft:in_square"},
                            {"type": "minecraft:heightmap", "heightmap": "WORLD_SURFACE_WG"},
                            {"type": "minecraft:biome"},
                        ],
                    },
                    "data/fixture/fabric/biome_modifier/desert_marker_rule.json": {
                        "type": "fabric:add_features", "biomes": expected,
                        "features": ["fixture:desert_marker_rule"], "step": "vegetal_decoration",
                    },
                })
                self.assertIn("registry-only", " ".join(plan.limitations))

    def test_unproven_selectors_never_fall_back_or_broaden(self):
        selector = custom_biomes.CustomBiomeResolver([custom_biomes.plan_custom_biome(d) for d in (
            lagoon(), lagoon("fixture:dry", ("fixture:dry",)),
        )])
        for filter_, expected in (
            (leaf("desert"), "unresolved custom biome tag: desert"),
            (leaf("fixture:lagoon"), "unresolved custom biome tag: fixture:lagoon"),
            (leaf("fixture:other", "is_biome"), "unresolved custom biome identifier: fixture:other"),
            (leaf("minecraft:plains", "is_biome"), "invalid custom biome identifier"),
            (leaf("*"), "invalid custom biome tag"),
            (dict(leaf("fixture:damp"), operator="!="), "unsupported custom biome filter"),
            (dict(leaf("fixture:damp"), subject="other"), "unsupported custom biome filter"),
            ({"none_of": [leaf("fixture:damp")]}, "unsupported custom biome filter"),
            ({"any_of": [leaf("fixture:damp"), leaf("fixture:missing")]}, "unresolved custom biome tag: fixture:missing"),
            ({"all_of": [leaf("fixture:damp"), leaf("fixture:dry")]}, "custom biome filter matches no visible biome"),
        ):
            with self.subTest(filter=filter_):
                plan = custom_biomes.plan_custom_biome_rule(rule(filter_), resolve, selector)
                self.assertEqual((plan.status, plan.reason, plan.biome_ids, plan.placed_feature),
                                 ("manual", expected, (), None))
                self.assertEqual(biome_native.custom_rule_resources(plan), {})

    def test_duplicate_biome_ids_are_not_silently_resolved(self):
        plan = custom_biomes.plan_custom_biome(lagoon())
        with self.assertRaisesRegex(ValueError, "duplicate custom biome identifier: fixture:lagoon"):
            custom_biomes.CustomBiomeResolver([plan, plan])

    def test_existing_distribution_and_feature_dependencies_still_gate_output(self):
        selector = custom_biomes.CustomBiomeResolver([custom_biomes.plan_custom_biome(lagoon())])
        filter_ = leaf("fixture:damp")
        document = rule(filter_)
        for change, reason, resolver in (
            ({"coordinate_eval_order": "xyz"}, "unsupported coordinate evaluation order", resolve),
            ({"iterations": "math.random(1, 4)"}, "iterations must be an integer from 1 to 256", resolve),
            ({}, "unresolved configured feature: fixture:marker", lambda _: None),
        ):
            with self.subTest(change=change):
                changed = deepcopy(document)
                changed["minecraft:feature_rules"]["distribution"].update(change)
                plan = custom_biomes.plan_custom_biome_rule(changed, resolver, selector)
                self.assertEqual((plan.status, plan.reason, plan.biome_ids, plan.placed_feature),
                                 ("manual", reason, (), None))
                self.assertEqual(biome_native.custom_rule_resources(plan), {})
