"""Synthetic cases for the bounded branchless fancy-trunk mapping."""
from copy import deepcopy
import unittest

from bedrock_port.structure_states import JavaBlockState
from bedrock_port.world_trees import translate_tree
from tests.test_world_trees import resolve, tree


def branchless_tree():
    doc = tree(fancy_canopy={"leaf_block": "birch_leaves", "radius": 2, "height": 3},
               base_block=["coarse_dirt", "dirt"], may_grow_on=["dirt", "moss_block", "coarse_dirt"],
               may_replace=["air"])
    body = doc["minecraft:tree_feature"]
    del body["trunk"], body["pine_canopy"]
    body["fancy_trunk"] = {
        "trunk_block": "birch_log", "trunk_height": {"base": 6, "variance": 2, "scale": 1},
        "trunk_width": 1, "width_scale": 1, "foliage_altitude_factor": 0.6,
        "branches": {"density": 0, "slope": 0, "min_altitude_factor": 0},
    }
    return doc


class TreeExtensionTests(unittest.TestCase):
    def translate(self, doc):
        before = deepcopy(doc)
        def resolve_block(name, states):
            if not states and name in {"minecraft:coarse_dirt", "minecraft:stone"}:
                return JavaBlockState(name, {})
            return resolve(name, states)

        result = translate_tree(doc, resolve_block=resolve_block)
        self.assertEqual(doc, before)
        return result

    def test_branchless_trunk_uses_native_straight_placer_and_keeps_eligible_soil(self):
        result = self.translate(branchless_tree())
        self.assertEqual((result.identifier, result.status, result.reason), ("orchard:nested/tall", "manual", None))
        self.assertEqual(result.configured_feature, {"type": "minecraft:sequence", "features": [{
            "feature": {
                "type": "minecraft:tree", "trunk_provider": {"id": "minecraft:birch_log", "properties": {"axis": "y"}},
                "trunk_placer": {"type": "minecraft:straight_trunk_placer", "base_height": 6,
                                 "height_rand_a": 2, "height_rand_b": 0},
                "foliage_provider": {"id": "minecraft:birch_leaves"},
                "foliage_placer": {"type": "minecraft:fancy_foliage_placer", "radius": 2, "offset": 0, "height": 3},
                "below_trunk_provider": {"type": "minecraft:rule_based", "rules": []},
                "decorators": [], "ignore_vines": False,
                "minimum_size": {"type": "minecraft:two_layers_feature_size", "upper_size": 0},
            },
            "placement": [{"type": "minecraft:block_predicate_filter", "predicate": {
                "type": "minecraft:all_of", "predicates": [
                    {"type": "minecraft:matching_blocks", "blocks": ["minecraft:dirt", "minecraft:coarse_dirt"],
                     "offset": [0, -1, 0]},
                    {"type": "minecraft:volume_match", "min": [-3, 0, -3], "max": [3, 9, 3],
                     "match": {"type": "minecraft:matching_blocks", "blocks": ["minecraft:air"]}},
                ],
            }}],
        }]})
        self.assertIn("Java attaches foliage at the trunk tip", result.limitations[-2])
        self.assertIn("no base block is written", result.limitations[-1])

    def test_branchless_trunk_reuses_the_pine_canopy_and_single_base(self):
        doc = branchless_tree()
        body = doc["minecraft:tree_feature"]
        del body["fancy_canopy"]
        body["pine_canopy"] = tree()["minecraft:tree_feature"]["pine_canopy"]
        body["base_block"] = ["orchard:loam"]
        result = self.translate(doc)
        self.assertEqual((result.status, result.reason), ("manual", None))
        child, = result.configured_feature["features"]
        self.assertEqual(child["feature"]["below_trunk_provider"], {"id": "target:loam"})
        self.assertEqual(child["feature"]["foliage_placer"], {
            "type": "minecraft:pine_foliage_placer", "radius": 2, "offset": 1,
            "height": {"type": "minecraft:uniform", "min_inclusive": 2, "max_inclusive": 3},
        })
        volume = child["placement"][0]["predicate"]["predicates"][1]
        self.assertEqual((volume["min"], volume["max"]), ([-3, 0, -3], [3, 9, 3]))

    def test_unproven_fancy_trunk_shapes_never_emit(self):
        for field, value, status, reason in (
            ("branches", {"density": 1, "slope": 0, "min_altitude_factor": 0}, "manual",
             "fancy_trunk.branches: only zero branch controls are translated"),
            ("branches", {"density": False, "slope": 0, "min_altitude_factor": 0}, "unsupported",
             "fancy_trunk.branches.density must be a number from 0 to 1"),
            ("trunk_width", 2, "manual", "fancy_trunk: only unit trunk width and scales are translated"),
            ("width_scale", 0.5, "manual", "fancy_trunk: only unit trunk width and scales are translated"),
            ("trunk_height", {"base": 6, "variance": 2, "scale": 0.5}, "manual",
             "fancy_trunk: only unit trunk width and scales are translated"),
            ("trunk_height", {"base": 15, "variance": 1, "scale": 1}, "manual",
             "fancy_trunk.trunk_height: maximum 16 exceeds the bounded native placement envelope (15)"),
            ("foliage_altitude_factor", 1.1, "unsupported",
             "fancy_trunk.foliage_altitude_factor must be a number from 0 to 1"),
        ):
            with self.subTest(field=field, value=value):
                doc = branchless_tree()
                doc["minecraft:tree_feature"]["fancy_trunk"][field] = value
                result = self.translate(doc)
                self.assertEqual((result.status, result.configured_feature, result.reason, result.limitations),
                                 (status, None, reason, ()))

    def test_unresolved_dependencies_and_reserved_ids_never_emit(self):
        for field, value, status, reason in (
            ("trunk", tree()["minecraft:tree_feature"]["trunk"], "manual",
             "tree_feature: trunk and fancy_trunk cannot be combined"),
            ("base_block", ["dirt", "orchard:missing"], "manual", "base_block[1]: unresolved block orchard:missing"),
            ("base_block", ["dirt", "stone"], "manual", "base_block: soil preservation requires reviewed vanilla soils"),
            ("may_grow_on", ["moss_block"], "manual", "base_block: no listed soil also satisfies may_grow_on"),
            ("may_grow_on", [{"tags": "query.any_tag('dirt')"}], "manual", "unsupported may_grow_on[0] fields: tags"),
            ("may_replace", ["air", "orchard:missing"], "manual", "may_replace[1]: unresolved block orchard:missing"),
            ("fancy_canopy", {"leaf_block": "leaves", "radius": 2, "height": 3}, "manual",
             "fancy_canopy.leaf_block: unresolved block minecraft:leaves"),
            ("description", {"identifier": "minecraft:birch"}, "unsupported",
             "description.identifier must be a custom namespaced feature ID"),
        ):
            with self.subTest(field=field, value=value):
                doc = branchless_tree()
                doc["minecraft:tree_feature"][field] = value
                result = self.translate(doc)
                self.assertEqual((result.status, result.configured_feature, result.reason, result.limitations),
                                 (status, None, reason, ()))
