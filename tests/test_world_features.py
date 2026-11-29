"""Original fixtures for the standalone Bedrock feature translator."""
from copy import deepcopy
import unittest

from bedrock_port.structure_states import JavaBlockState
from bedrock_port.world_features import translate_feature


def definition(kind, **fields):
    return {"format_version": "1.13.0", f"minecraft:{kind}": {
        "description": {"identifier": "example:deposit"}, **fields,
    }}


def resolve_block(name, states):
    # A fixture dependency map, not a guess that equal identifiers are equivalent.
    if name in {"example:crystal", "example:sprig"} and not states:
        return JavaBlockState(name.replace("example:", "target:"), {})
    if name in {"minecraft:air", "minecraft:stone", "minecraft:deepslate", "minecraft:dirt"} and not states:
        return JavaBlockState(name, {})
    if name == "minecraft:bone_block" and states == {"deprecated": 0, "pillar_axis": "y"}:
        return JavaBlockState(name, {"axis": "y"})
    return None


class WorldFeatureTests(unittest.TestCase):
    def assert_refused(self, document, status, reason, **kwargs):
        before = deepcopy(document)
        block_resolver = kwargs.pop("resolve_block", resolve_block)
        result = translate_feature(document, resolve_block=block_resolver, **kwargs)
        self.assertEqual((result.status, result.configured_feature, result.reason), (status, None, reason))
        self.assertEqual(document, before)

    def test_ore_size_and_ordered_block_and_state_targets(self):
        document = definition("ore_feature", count=64, discard_chance_on_air_exposure=0.25, replace_rules=[
            {"places_block": "example:crystal", "may_replace": ["stone", "minecraft:deepslate"]},
            {"places_block": {"name": "minecraft:bone_block", "states": {"deprecated": 0, "pillar_axis": "y"}},
             "may_replace": [{"name": "minecraft:bone_block", "states": {"deprecated": 0, "pillar_axis": "y"}}]},
        ])
        result = translate_feature(document, resolve_block=resolve_block)
        bone = {"id": "minecraft:bone_block", "properties": {"axis": "y"}}
        self.assertEqual((result.identifier, result.status, result.reason), ("example:deposit", "automatic", None))
        self.assertEqual(result.configured_feature, {
            "type": "minecraft:ore", "size": 64, "discard_chance_on_air_exposure": 0.25,
            "targets": [
                {"target": {"predicate_type": "minecraft:block_match", "block": "minecraft:stone"}, "state": "target:crystal"},
                {"target": {"predicate_type": "minecraft:block_match", "block": "minecraft:deepslate"}, "state": "target:crystal"},
                {"target": {"predicate_type": "minecraft:blockstate_match", "block_state": bone}, "state": bone},
            ],
        })

    def test_nested_feature_id_does_not_relax_block_id_validation(self):
        document = definition("ore_feature", count=3, replace_rules=[{
            "places_block": "example:crystal", "may_replace": ["stone"],
        }])
        body = document["minecraft:ore_feature"]
        body["description"]["identifier"] = "example:nested/deposit.f"
        result = translate_feature(document, resolve_block=resolve_block)
        self.assertEqual((result.identifier, result.status), ("example:nested/deposit.f", "automatic"))
        body["replace_rules"][0]["places_block"] = "example:nested/crystal"
        self.assert_refused(document, "unsupported", "replace_rules[0].places_block: invalid Bedrock block identifier")
        for unsafe in ("example:../deposit", "example:nested//deposit", "example:nested/aux.json"):
            with self.subTest(unsafe=unsafe):
                body["description"]["identifier"] = unsafe
                self.assert_refused(document, "unsupported", "description.identifier must be a custom namespaced feature ID")

    def test_ore_minimum_and_default_exposure(self):
        document = definition("ore_feature", count=3, replace_rules=[{
            "places_block": "example:crystal", "may_replace": ["stone"],
        }])
        self.assertEqual(translate_feature(document, resolve_block=resolve_block).configured_feature, {
            "type": "minecraft:ore", "size": 3, "discard_chance_on_air_exposure": 0.0,
            "targets": [{"target": {"predicate_type": "minecraft:block_match", "block": "minecraft:stone"},
                         "state": "target:crystal"}],
        })

    def test_ore_near_misses_are_not_partially_emitted(self):
        rule = {"places_block": "example:crystal", "may_replace": ["stone"]}
        for fields, status, reason in (
            ({"count": 65}, "unsupported", "count must be an integer from 1 to 64"),
            ({"count": True}, "unsupported", "count must be an integer from 1 to 64"),
            ({"count": 0}, "unsupported", "count must be an integer from 1 to 64"),
            ({"count": 1}, "manual", "count=1: Java ore veins of this size cannot place blocks"),
            ({"count": 2}, "manual", "count=2: Java ore veins of this size cannot place blocks"),
            ({"discard_chance_on_air_exposure": 1.1}, "unsupported", "discard_chance_on_air_exposure must be a number from 0 to 1"),
            ({"replace_rules": [{"places_block": "example:crystal"}]}, "manual", "replace_rules[0].may_replace must explicitly list blocks"),
            ({"replace_rules": [rule, {**rule, "places_block": "example:missing"}]}, "manual", "replace_rules[1].places_block: unresolved block example:missing"),
            ({"replace_rules": [rule, {**rule, "places_block": "dirt"}]}, "manual", "replace_rules[1].may_replace[0]: target overlaps an earlier replacement rule"),
            ({"replace_rules": [rule, rule], "discard_chance_on_air_exposure": 0.5}, "manual", "replace_rules[1].may_replace[0]: target overlaps an earlier replacement rule"),
            ({"replace_rules": [{**rule, "may_replace": ["#minecraft:base_stone"]}]}, "unsupported", "replace_rules[0].may_replace[0]: invalid Bedrock block identifier"),
            ({"replace_rules": [{**rule, "may_replace": [{"name": "bone_block", "states": {"pillar_axis": "y"}}]}]}, "manual", "replace_rules[0].may_replace[0]: unresolved block minecraft:bone_block"),
        ):
            with self.subTest(fields=fields):
                self.assert_refused(definition("ore_feature", **({"count": 4, "replace_rules": [rule]} | fields)), status, reason)

    def test_unverified_java_block_resolution_cannot_be_emitted(self):
        document = definition("ore_feature", count=3, replace_rules=[{
            "places_block": "example:crystal", "may_replace": ["stone"],
        }])
        self.assert_refused(document, "unsupported",
                            "replace_rules[0].places_block: invalid Java block resolution for example:crystal",
                            resolve_block=lambda *_: JavaBlockState("target:../crystal", {}))

    def test_single_block_filters_replacement_and_bottom_at_the_attempt_position(self):
        document = definition("single_block_feature", places_block="example:sprig", enforce_placement_rules=False,
                              enforce_survivability_rules=False, may_replace=["air"], may_attach_to={"bottom": ["dirt"]})
        result = translate_feature(document, resolve_block=resolve_block)
        self.assertEqual((result.identifier, result.status, result.reason), ("example:deposit", "automatic", None))
        self.assertEqual(result.configured_feature, {"type": "minecraft:sequence", "features": [{
            "feature": {"type": "minecraft:replace_single_block", "targets": [
                {"target": {"predicate_type": "minecraft:always_true"}, "state": "target:sprig"},
            ]},
            "placement": [{"type": "minecraft:block_predicate_filter", "predicate": {
                "type": "minecraft:all_of", "predicates": [
                    {"type": "minecraft:matching_blocks", "blocks": ["minecraft:air"]},
                    {"type": "minecraft:matching_blocks", "blocks": ["minecraft:dirt"], "offset": [0, -1, 0]},
                ],
            }}],
        }]})

    def test_single_block_does_not_drop_checks_or_guess_a_default_target(self):
        common = dict(places_block="example:crystal", enforce_placement_rules=False, enforce_survivability_rules=False)
        for fields, status, reason in (
            ({}, "manual", "may_replace must explicitly list blocks"),
            ({"enforce_placement_rules": True}, "manual", "enforce_placement_rules: Bedrock placement rules are not translated"),
            ({"enforce_survivability_rules": True}, "manual", "enforce_survivability_rules: equivalent Java survival rules are not proven"),
            ({"enforce_survivability_rules": 0}, "unsupported", "enforce_survivability_rules must be a boolean"),
            ({"may_replace": ["air"], "may_attach_to": {"top": ["dirt"]}}, "manual", "may_attach_to: only a bottom attachment is translated"),
            ({"may_replace": ["air"], "randomize_rotation": True}, "manual", "unsupported single_block_feature fields: randomize_rotation"),
            ({"may_replace": [{"name": "bone_block", "states": {"deprecated": 0, "pillar_axis": "y"}}]}, "manual", "may_replace[0]: state-specific placement predicates are not translated"),
        ):
            with self.subTest(fields=fields):
                self.assert_refused(definition("single_block_feature", **(common | fields)), status, reason)

    def test_structure_requires_verified_template_anchor_and_facing(self):
        document = definition("structure_template_feature", structure_name="example:ruins/gate",
                              facing_direction="south", constraints={})
        document["format_version"] = "1.21.60"
        calls = []

        def resolve(name, facing):
            calls.append((name, facing))
            return "target:verified/gate"

        result = translate_feature(document, resolve_structure=resolve)
        self.assertEqual(calls, [("example:ruins/gate", "south")])
        self.assertEqual((result.identifier, result.status, result.reason), ("example:deposit", "automatic", None))
        self.assertEqual(result.configured_feature, {"type": "minecraft:template", "templates": [
            {"data": {"id": "target:verified/gate", "rotations": ["none"]}, "weight": 1},
        ]})
        self.assert_refused(document, "manual", "structure_name: no template with verified Java anchor and facing for example:ruins/gate")

    def test_structure_constraints_do_not_invoke_template_resolution(self):
        def unexpected(*args):
            self.fail(f"unexpected template lookup: {args!r}")

        for fields, reason in (
            ({"constraints": {"grounded": {}}}, "constraints: native template placement cannot enforce grounded"),
            ({"adjustment_radius": 2}, "adjustment_radius: native template placement does not search for a site"),
        ):
            with self.subTest(fields=fields):
                self.assert_refused(definition("structure_template_feature", structure_name="example:gate", facing_direction="south",
                                               **fields), "manual", reason, resolve_structure=unexpected)

    def test_trees_biomes_and_unknown_families_are_not_substituted(self):
        for kind, status, reason in (
            ("tree_feature", "manual", "tree_feature: equivalent trunk, canopy, and growth rules are not proven"),
            ("biome", "unsupported", "biome is not a configured feature"),
            ("weighted_random_feature", "unsupported", "configured feature type is not translated: minecraft:weighted_random_feature"),
        ):
            with self.subTest(kind=kind):
                self.assert_refused(definition(kind), status, reason)

    def test_rejects_malformed_document_and_vanilla_feature_override(self):
        self.assert_refused([], "unsupported", "configured feature document must be an object")
        self.assert_refused({"format_version": "1.13.0", "minecraft:ore_feature": {}, "minecraft:tree_feature": {}},
                            "unsupported", "expected exactly one namespaced configured feature definition")
        document = definition("ore_feature")
        document["minecraft:ore_feature"]["description"]["identifier"] = "minecraft:ore_coal"
        self.assert_refused(document, "unsupported", "description.identifier must be a custom namespaced feature ID")
