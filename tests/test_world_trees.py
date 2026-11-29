"""Original fixtures for the standalone custom tree translator."""
from copy import deepcopy
import unittest

from bedrock_port.structure_states import JavaBlockState
from bedrock_port.world_trees import translate_tree


def tree(height=6, **fields):
    return {"format_version": "1.21.80", "minecraft:tree_feature": {
        "description": {"identifier": "orchard:nested/tall"},
        "trunk": {"trunk_block": {"name": "orchard:stem", "states": {"minecraft:block_face": "up"}},
                  "trunk_height": height},
        "pine_canopy": {"leaf_block": "orchard:needles", "base_radius": 2,
                        "canopy_height": {"range_min": 2, "range_max": 3}},
        "base_block": ["orchard:loam"], "may_grow_on": ["orchard:loam", "dirt"],
        "may_grow_through": ["air"], "may_replace": ["air", "orchard:sprig"],
    } | fields}


def resolve(name, states):
    if name == "orchard:stem" and states == {"minecraft:block_face": "up"}:
        return JavaBlockState("target:stem", {"axis": "y"})
    if not states and name in {"orchard:needles", "orchard:loam", "orchard:sprig", "minecraft:air", "minecraft:dirt"}:
        return JavaBlockState(name.replace("orchard:", "target:"), {})
    return None


class WorldTreeTests(unittest.TestCase):
    def translate(self, document, **options):
        before = deepcopy(document)
        result = translate_tree(document, **({"resolve_block": resolve} | options))
        self.assertEqual(document, before)
        return result

    def refused(self, document, status, reason, **options):
        result = self.translate(document, **options)
        self.assertEqual((result.status, result.configured_feature, result.reason, result.limitations),
                         (status, None, reason, ()))

    def test_pine_with_exact_ground_filter_and_conservative_volume(self):
        result = self.translate(tree({"range_min": 6, "range_max": 8}))
        self.assertEqual((result.identifier, result.status, result.reason), ("orchard:nested/tall", "manual", None))
        self.assertEqual(result.configured_feature, {"type": "minecraft:sequence", "features": [{
            "feature": {
                "type": "minecraft:tree", "trunk_provider": {"id": "target:stem", "properties": {"axis": "y"}},
                "trunk_placer": {"type": "minecraft:straight_trunk_placer", "base_height": 6,
                                 "height_rand_a": 2, "height_rand_b": 0},
                "foliage_provider": {"id": "target:needles"},
                "foliage_placer": {"type": "minecraft:pine_foliage_placer", "radius": 2, "offset": 1,
                                   "height": {"type": "minecraft:uniform", "min_inclusive": 2, "max_inclusive": 3}},
                "below_trunk_provider": {"id": "target:loam"}, "decorators": [], "ignore_vines": False,
                "minimum_size": {"type": "minecraft:two_layers_feature_size", "upper_size": 0},
            },
            "placement": [{"type": "minecraft:block_predicate_filter", "predicate": {
                "type": "minecraft:all_of", "predicates": [
                    {"type": "minecraft:matching_blocks", "blocks": ["target:loam", "minecraft:dirt"],
                     "offset": [0, -1, 0]},
                    {"type": "minecraft:volume_match", "min": [-3, 0, -3], "max": [3, 9, 3],
                     "match": {"type": "minecraft:matching_blocks", "blocks": ["minecraft:air", "target:sprig"]}},
                ],
            }}],
        }]})
        self.assertIn("Trunk column height 6..8 blocks is retained", result.limitations[0])
        self.assertIn("up to 4 foliage layers", result.limitations[1])
        self.assertIn("7×10×7", result.limitations[2])

    def test_fancy_with_fixed_height_forms_and_independent_predicate_resolver(self):
        for height in (5, [5, 5]):
            with self.subTest(height=height):
                doc = tree(height, fancy_canopy={"leaf_block": "orchard:needles", "radius": 2, "height": 2})
                del doc["minecraft:tree_feature"]["pine_canopy"]
                del doc["minecraft:tree_feature"]["may_grow_through"]
                doc["minecraft:tree_feature"]["may_grow_on"] = ["orchard:soil_group"]

                def match(name, states):
                    if name == "orchard:soil_group" and not states:
                        return JavaBlockState("target:loam", {})
                    return resolve(name, states)

                result = self.translate(doc, resolve_match=match)
                self.assertEqual((result.status, result.reason), ("manual", None))
                child, = result.configured_feature["features"]
                self.assertEqual(child["feature"]["trunk_placer"], {
                    "type": "minecraft:straight_trunk_placer", "base_height": 5, "height_rand_a": 0, "height_rand_b": 0,
                })
                self.assertEqual(child["feature"]["foliage_placer"], {
                    "type": "minecraft:fancy_foliage_placer", "height": 2, "radius": 2, "offset": 0,
                })
                ground, volume = child["placement"][0]["predicate"]["predicates"]
                self.assertEqual(ground["blocks"], ["target:loam"])
                self.assertEqual((volume["min"], volume["max"]), ([-3, 0, -3], [3, 6, 3]))
                self.assertIn("up to 3 foliage layers", result.limitations[1])

    def test_unproven_geometry_is_not_substituted(self):
        for fields, reason in (
            ({"mangrove_roots": {"root_block": "orchard:loam"}},
             "mangrove_roots: native root placement is not translated"),
            ({"canopy": {"variation_chance": [{"numerator": 1, "denominator": 2}]}},
             "unsupported tree_feature fields: canopy"),
            ({"trunk": {"trunk_decoration": {}}}, "unsupported trunk fields: trunk_decoration"),
            ({"pine_canopy": {"leaf_blocks": [[1, "orchard:needles"]]}}, "unsupported pine_canopy fields: leaf_blocks"),
            ({"fancy_canopy": {}}, "tree_feature: expected exactly one pine_canopy or fancy_canopy"),
            ({"base_block": ["orchard:loam", "dirt"]}, "base_block: native soil selection requires exactly one source block"),
            ({"trunk": tree([4, 5])["minecraft:tree_feature"]["trunk"]},
             "trunk.trunk_height: nonconstant array sampling is not translated"),
            ({"trunk": tree(16)["minecraft:tree_feature"]["trunk"]},
             "trunk.trunk_height: maximum 16 exceeds the bounded native placement envelope (15)"),
        ):
            with self.subTest(fields=fields):
                self.refused(tree(**fields), "manual", reason)

    def test_dependencies_and_placement_constraints_fail_closed(self):
        for fields, reason in (
            ({"trunk": {"trunk_block": "orchard:missing", "trunk_height": 5}},
             "trunk.trunk_block: unresolved block orchard:missing"),
            ({"pine_canopy": {"leaf_block": "orchard:missing", "base_radius": 1, "canopy_height": 2}},
             "pine_canopy.leaf_block: unresolved block orchard:missing"),
            ({"base_block": ["orchard:missing"]}, "base_block[0]: unresolved block orchard:missing"),
            ({"mangrove_roots": {"root_block": "orchard:missing"}},
             "mangrove_roots.root_block: unresolved block orchard:missing"),
            ({"mangrove_roots": {"root_block": "orchard:loam", "muddy_root_block": "orchard:missing"}},
             "mangrove_roots.muddy_root_block: unresolved block orchard:missing"),
            ({"mangrove_roots": {"root_block": "orchard:loam", "mud_block": "orchard:missing"}},
             "mangrove_roots.mud_block: unresolved block orchard:missing"),
            ({"mangrove_roots": {"root_block": "orchard:loam", "above_root": {"above_root_block": "orchard:missing"}}},
             "mangrove_roots.above_root.above_root_block: unresolved block orchard:missing"),
            ({"mangrove_roots": {"root_block": "orchard:loam", "roots_may_grow_through": ["orchard:missing"]}},
             "mangrove_roots.roots_may_grow_through[0]: unresolved block orchard:missing"),
            ({"may_grow_on": ["orchard:missing"]}, "may_grow_on[0]: unresolved block orchard:missing"),
            ({"may_replace": ["air", "orchard:missing"]}, "may_replace[1]: unresolved block orchard:missing"),
            ({"may_grow_through": ["orchard:missing"]}, "may_grow_through[0]: unresolved block orchard:missing"),
            ({"may_grow_on": [{"tags": "q.any_tag('example')"}]}, "unsupported may_grow_on[0] fields: tags"),
            ({"may_grow_through": ["orchard:sprig"]}, "may_grow_through: non-air pass-through is not translated"),
            ({"may_replace": ["orchard:sprig"]}, "may_replace: native placement requires air in the replacement allowlist"),
            ({"may_replace": [{"name": "orchard:stem", "states": {"minecraft:block_face": "up"}}]},
             "may_replace[0]: state-specific placement predicates are not translated"),
        ):
            with self.subTest(fields=fields):
                self.refused(tree(**fields), "manual", reason)

    def test_rejects_malformed_and_non_tree_input(self):
        self.refused(tree(True), "unsupported", "trunk.trunk_height must be a positive integer")
        self.refused(tree({"range_min": 8, "range_max": 4}), "unsupported",
                     "trunk.trunk_height range_min must not exceed range_max")
        self.refused(tree(pine_canopy={"leaf_block": "orchard:needles", "base_radius": 1, "canopy_height": 7}),
                     "manual", "pine_canopy: foliage height may not exceed the minimum trunk height")
        self.refused(tree(pine_canopy={"leaf_block": "orchard:needles", "base_radius": 17, "canopy_height": 3}),
                     "manual", "pine_canopy.base_radius: maximum 17 exceeds the bounded native placement envelope (16)")
        self.refused({"format_version": "1.21.80", "minecraft:ore_feature": {}}, "unsupported",
                     "expected exactly one minecraft:tree_feature definition")
        self.refused(tree(description={"identifier": "orchard:../unsafe"}), "unsupported",
                     "description.identifier must be a custom namespaced feature ID")
        self.refused(tree(), "unsupported", "trunk.trunk_block: invalid Java block resolution for orchard:stem",
                     resolve_block=lambda *_: JavaBlockState("target:../invalid", {}))
