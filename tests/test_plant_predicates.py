"""Original fixtures for bounded single-block vegetation translation."""
from copy import deepcopy
import unittest

from bedrock_port.structure_states import JavaBlockState
from bedrock_port.world_features import translate_feature


def plant(**fields):
    return {"format_version": "1.21.80", "minecraft:single_block_feature": {
        "description": {"identifier": "river_garden:bank_sprig"},
        **(dict(places_block="fern", enforce_placement_rules=False, enforce_survivability_rules=False,
                may_replace=["air"], may_attach_to={"bottom": ["dirt"], "top": "air"}) | fields),
    }}


def resolve(name, states):
    if name in {"minecraft:air", "minecraft:dirt", "minecraft:grass_block", "minecraft:obsidian"} and not states:
        return JavaBlockState(name, {})
    return None


def configured(output, *predicates):
    predicate = predicates[0] if len(predicates) == 1 else {"type": "minecraft:all_of", "predicates": list(predicates)}
    return {"type": "minecraft:sequence", "features": [{
        "feature": {"type": "minecraft:replace_single_block", "targets": [{
            "target": {"predicate_type": "minecraft:always_true"}, "state": output,
        }]},
        "placement": [{"type": "minecraft:block_predicate_filter", "predicate": predicate}],
    }]}


AIR = {"type": "minecraft:matching_blocks", "blocks": ["minecraft:air"]}
BELOW = {"type": "minecraft:matching_blocks", "blocks": ["minecraft:dirt"], "offset": [0, -1, 0]}
ABOVE = {"type": "minecraft:matching_blocks", "blocks": ["minecraft:air"], "offset": [0, 1, 0]}


class PlantPredicateTests(unittest.TestCase):
    def check(self, document, status, result=None, reason=None, **kwargs):
        before = deepcopy(document)
        mapped = translate_feature(document, resolve_block=kwargs.pop("resolve_block", resolve), **kwargs)
        self.assertEqual(document, before)
        self.assertEqual((mapped.identifier, mapped.status, mapped.configured_feature, mapped.reason),
                         ("river_garden:bank_sprig", status, result, reason))

    def test_top_and_bottom_are_both_required_in_addition_to_replacement(self):
        self.check(plant(places_block="obsidian", may_attach_to={
            "top": [{"name": "air"}], "bottom": ["dirt", {"name": "grass_block"}, "dirt"],
        }), "automatic", configured("minecraft:obsidian", AIR,
                                     BELOW | {"blocks": ["minecraft:dirt", "minecraft:grass_block"]}, ABOVE))

    def test_reviewed_stateless_plants_work_as_outputs_and_whole_block_matches(self):
        for block in ("short_grass", "fern", "dandelion", "poppy", "pink_tulip", "blue_orchid"):
            with self.subTest(block=block):
                self.check(plant(places_block={"name": block}, may_replace=["air", block]), "automatic",
                           configured(f"minecraft:{block}", AIR | {"blocks": ["minecraft:air", f"minecraft:{block}"]},
                                      BELOW, ABOVE))

    def test_unproven_rules_or_blocks_do_not_produce_a_partial_feature(self):
        for fields, status, reason in (
            ({"enforce_placement_rules": True}, "manual",
             "enforce_placement_rules: Bedrock placement rules are not translated"),
            ({"enforce_survivability_rules": True}, "manual",
             "enforce_survivability_rules: equivalent Java survival rules are not proven"),
            ({"enforce_survivability_rules": 1}, "unsupported", "enforce_survivability_rules must be a boolean"),
            ({"places_block": "river_garden:fern"}, "manual", "places_block: unresolved block river_garden:fern"),
            ({"places_block": {"name": "fern", "states": {"age": 0}}}, "manual", "places_block: unresolved block minecraft:fern"),
            ({"places_block": "tall_grass"}, "manual", "places_block: unresolved block minecraft:tall_grass"),
            ({"may_replace": []}, "manual", "may_replace must explicitly list blocks"),
            ({"may_attach_to": {"bottom": "dirt", "top": []}}, "manual", "may_attach_to.top must explicitly list blocks"),
            ({"may_attach_to": {"bottom": "dirt", "top": "river_garden:air"}}, "manual",
             "may_attach_to.top[0]: unresolved block river_garden:air"),
            ({"may_attach_to": {"bottom": "dirt", "top": "#minecraft:air"}}, "unsupported",
             "may_attach_to.top[0]: invalid Bedrock block identifier"),
            ({"may_attach_to": {"bottom": "dirt", "top": 1}}, "unsupported", "may_attach_to.top must be an array"),
            ({"may_attach_to": {"bottom": "dirt", "top": "air", "sides": ["air"]}}, "manual",
             "may_attach_to: only a bottom attachment is translated"),
        ):
            with self.subTest(fields=fields):
                self.check(plant(**fields), status, reason=reason)

    def test_existing_bottom_and_supplied_resolvers_preserve_authority(self):
        def place(name, states):
            return JavaBlockState("target:decorative_fern", {}) if name == "minecraft:fern" else resolve(name, states)

        def match(name, states):
            return JavaBlockState("target:ferns", {}) if name == "minecraft:fern" else resolve(name, states)

        self.check(plant(may_replace=["fern"], may_attach_to={"bottom": "dirt"}), "automatic",
                   configured("target:decorative_fern", AIR | {"blocks": ["target:ferns"]}, BELOW),
                   resolve_block=place, resolve_single_block_match=match)
