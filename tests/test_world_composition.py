"""Original fixtures for composition planning and its Java 26.3 output contract."""
from copy import deepcopy
import unittest

from bedrock_port import world_composition as composition


A, B = "sample:branch/a", "minecraft:borrowed"
TARGETS = {A: "converted:plant/a", B: "converted:dependency/b"}


def definition(kind, **fields):
    return {"format_version": "1.26.0", f"minecraft:{kind}_feature": {
        "description": {"identifier": "sample:parent"}, **fields,
    }}


def placed(ref, *modifiers):
    return {"feature": TARGETS[ref], "placement": list(modifiers)}


class WorldCompositionTests(unittest.TestCase):
    def assert_refused(self, document, status, reason, *, resolve_feature=None, dependencies=()):
        before = deepcopy(document)
        plan = composition.plan_composition(document, resolve_feature=resolve_feature or self.unexpected)
        self.assertEqual((plan.status, plan.reason, plan.configured_feature, plan.runtime, plan.dependencies),
                         (status, reason, None, None, dependencies))
        self.assertEqual(document, before)

    def unexpected(self, ref):
        self.fail(f"unexpected resolution: {ref}")

    def test_weighted_uses_one_native_weighted_selector_with_resolved_ids(self):
        document = definition("weighted_random", features=[[A, 3], [B, 17], [A, 5]])
        calls = []

        def resolve(ref):
            calls.append(ref)
            return TARGETS[ref]

        self.assertEqual(composition.composition_dependencies(document), (A, B))
        result = composition.plan_composition(document, resolve_feature=resolve)
        self.assertEqual(calls, [A, B])
        self.assertEqual((result.identifier, result.status, result.reason, result.dependencies, result.runtime),
                         ("sample:parent", "automatic", None, (A, B), None))
        self.assertEqual(result.configured_feature, {"type": "minecraft:weighted_random_selector", "features": [
            {"data": placed(A), "weight": 3}, {"data": placed(B), "weight": 17}, {"data": placed(A), "weight": 5},
        ]})

    def test_refs_are_strict_and_missing_children_never_emit_partial_output(self):
        for kind, fields, reason in (
            ("weighted_random", {"features": [[A, 1], ["sample:../bad", 2]]},
             "features[1][0] must be a namespaced feature ID"),
            ("weighted_random", {"features": [[A, 1, B]]}, "features[0] must be a [feature ID, weight] pair"),
            ("aggregate", {"features": [A, [B, 1]]}, "features[1] must be a namespaced feature ID"),
            ("scatter", {"places_feature": "unqualified"}, "places_feature must be a namespaced feature ID"),
        ):
            with self.subTest(kind=kind, fields=fields):
                document = definition(kind, **fields)
                with self.assertRaisesRegex(ValueError, "namespaced|pair"):
                    composition.composition_dependencies(document)
                self.assert_refused(document, "unsupported", reason)
        document = definition("weighted_random", features=[[A, 1], [B, 1]])
        self.assert_refused(document, "manual", f"unresolved configured feature: {B}",
                            resolve_feature={A: TARGETS[A]}.get, dependencies=(A, B))
        self.assert_refused(document, "unsupported", f"invalid Java configured feature ID for {B}",
                            resolve_feature=(TARGETS | {B: "target:../bad"}).get, dependencies=(A, B))

    def test_source_vanilla_overrides_and_graph_cycles_are_integration_decisions(self):
        document = definition("aggregate", features=[B])
        document["minecraft:aggregate_feature"]["description"]["identifier"] = B
        self.assertEqual(composition.composition_dependencies(document), (B,))
        result = composition.plan_composition(document, resolve_feature=lambda _: None)
        self.assertEqual((result.identifier, result.status, result.configured_feature, result.reason),
                         (B, "manual", None, f"unresolved configured feature: {B}"))

    def test_weight_and_fanout_limits(self):
        for features, status, reason, deps in (
            ([], "unsupported", "features must be a nonempty array", ()),
            ([[A, True]], "unsupported", "features[0][1] must be a positive integer weight", (A,)),
            ([[A, 0]], "unsupported", "features[0][1] must be a positive integer weight", (A,)),
            ([[A, 1.25]], "unsupported", "features[0][1] must be a positive integer weight", (A,)),
            ([[A, 2_147_483_647], [B, 1]], "manual", "sum of weights exceeds 2147483647", (A, B)),
            ([[A, 1]] * 257, "manual", "features exceeds the limit of 256 entries", ()),
        ):
            with self.subTest(reason=reason):
                self.assert_refused(definition("weighted_random", features=features), status, reason, dependencies=deps)
        result = composition.plan_composition(definition("weighted_random", features=[[A, 2_147_483_647]]),
                                              resolve_feature=TARGETS.get)
        self.assertEqual(result.configured_feature["features"], [{"data": placed(A), "weight": 2_147_483_647}])
        result = composition.plan_composition(definition("weighted_random", features=[[A, 1]] * 256),
                                              resolve_feature=TARGETS.get)
        self.assertEqual(result.configured_feature["features"], [{"data": placed(A), "weight": 1}] * 256)

    def test_scatter_nested_uniform_order_count_and_exact_chance_once_per_origin(self):
        document = definition("scatter", places_feature=A, distribution={
            "iterations": 1000, "coordinate_eval_order": "zxy", "x": {"distribution": "uniform", "extent": [-2, 8]},
            "y": -1, "z": {"distribution": "uniform", "extent": [0, 16]},
            "scatter_chance": {"numerator": 2, "denominator": 7},
        })
        result = composition.plan_composition(document, resolve_feature=TARGETS.get)
        self.assertEqual((result.status, result.dependencies, result.runtime), ("automatic", (A,), None))
        self.assertEqual(result.configured_feature, {"type": "minecraft:weighted_random_selector", "features": [
            {"data": placed(A, {"type": "minecraft:count", "count": 1000},
                            {"type": "minecraft:offset", "x": 0, "y": 0,
                             "z": {"type": "minecraft:uniform", "min_inclusive": 0, "max_inclusive": 16}},
                            {"type": "minecraft:offset", "x": {"type": "minecraft:uniform", "min_inclusive": -2,
                                                                 "max_inclusive": 8}, "y": 0, "z": 0},
                            {"type": "minecraft:offset", "x": 0, "y": -1, "z": 0}), "weight": 2},
            {"data": {"feature": {"type": "minecraft:no_op"},
                      "placement": [{"type": "minecraft:count", "count": 0}]}, "weight": 5},
        ]})

    def test_scatter_legacy_fixed_offsets_and_percentages(self):
        for count, chance in ((1, 100), (4096, 100), (0, 100), (1, 0), (1, 50)):
            with self.subTest(count=count, chance=chance):
                document = definition("scatter", places_feature=A, iterations=count, x=-16, y=0, z=0,
                                      project_input_to_floor=False, scatter_chance=chance)
                result = composition.plan_composition(document, resolve_feature=TARGETS.get)
                mods = [{"type": "minecraft:count", "count": count},
                        {"type": "minecraft:offset", "x": -16, "y": 0, "z": 0}]
                if chance == 0:
                    mods = [{"type": "minecraft:count", "count": 0}]
                expected = {"type": "minecraft:overlay", "features": [placed(A, *mods)]}
                if chance == 50:
                    expected = {"type": "minecraft:weighted_random_selector", "features": [
                        {"data": placed(A, *mods), "weight": 1},
                        {"data": {"feature": {"type": "minecraft:no_op"},
                                  "placement": [{"type": "minecraft:count", "count": 0}]}, "weight": 1},
                    ]}
                self.assertEqual((result.status, result.configured_feature), ("automatic", expected))

    def test_scatter_near_misses_keep_refs_but_never_drop_semantics(self):
        fixed = {"iterations": 1, "x": 0, "y": 0, "z": 0}
        for fields, status, reason in (
            ({"iterations": 4097}, "manual", "iterations exceeds the limit of 4096"),
            ({"iterations": "math.random_integer(1, 5)"}, "manual", "iterations: Molang is not translated"),
            ({"iterations": True}, "unsupported", "iterations must be a nonnegative integer"),
            ({"x": 17}, "manual", "x: offsets must be within -16..16"),
            ({"y": "q.heightmap(v.worldx,v.worldz)"}, "manual", "y: Molang is not translated"),
            ({"z": {"distribution": "fixed_grid", "extent": [0, 6]}}, "manual", "z: distribution fixed_grid is not translated"),
            ({"x": {"distribution": "uniform", "extent": [3, -3]}}, "unsupported", "x.extent must be two ordered integers"),
            ({"scatter_chance": "v.probability"}, "manual", "scatter_chance: Molang is not translated"),
            ({"scatter_chance": 0.1}, "manual", "scatter_chance: floating-point percentages are not translated"),
            ({"scatter_chance": {"numerator": 2, "denominator": 0}}, "unsupported", "invalid scatter_chance probability"),
            ({"scatter_chance": {"numerator": 1, "denominator": 2_147_483_648}}, "manual",
             "scatter_chance: reduced denominator exceeds 2147483647"),
            ({"project_input_to_floor": True}, "manual", "project_input_to_floor is not translated"),
            ({"coordinate_eval_order": "xzz"}, "unsupported", "coordinate_eval_order must be a permutation of xyz"),
            ({"distribution": fixed}, "manual", "cannot mix nested and top-level scatter controls"),
            ({"new_control": True}, "manual", "unsupported scatter_feature fields: new_control"),
        ):
            with self.subTest(fields=fields):
                document = definition("scatter", places_feature=A, **(fixed | fields))
                self.assertEqual(composition.composition_dependencies(document), (A,))
                self.assert_refused(document, status, reason, dependencies=(A,))

    def test_aggregate_preserves_repeated_children_and_all_stop_modes(self):
        for fields in ({}, {"early_out": "none"}, {"early_out": "first_failure"}, {"early_out": "first_success"}):
            with self.subTest(fields=fields):
                result = composition.plan_composition(definition("aggregate", features=[B, A, B], **fields),
                                                      resolve_feature=TARGETS.get)
                mode = fields.get("early_out", "none")
                self.assertEqual((result.status, result.dependencies), ("automatic", (B, A)))
                if mode == "none":
                    self.assertIsNone(result.runtime)
                    self.assertEqual(result.configured_feature,
                                     {"type": "minecraft:overlay", "features": [placed(B), placed(A), placed(B)]})
                else:
                    self.assertEqual(result.configured_feature, {"type": "bedrock_port_generated:aggregate",
                                     "features": [TARGETS[B], TARGETS[A], TARGETS[B]], "early_out": mode})
                    self.assertEqual(result.runtime.java_path, "bedrockport/generated/BedrockAggregateFeature.java")
                    self.assertEqual(result.runtime.registration,
                                     "BedrockAggregateFeature.register();")
                    self.assertIn("BuiltInRegistries.FEATURE_TYPE", result.runtime.java_source)
        self.assert_refused(definition("aggregate", features=[A], early_out="first_match"), "manual",
                            "unsupported aggregate early_out", dependencies=(A,))
        self.assert_refused(definition("aggregate", features=[A] * 257), "manual",
                            "features exceeds the limit of 256 entries")
        self.assert_refused(definition("scatter", places_feature=B, iterations=0, x=0, y=0, z=0), "manual",
                            f"unresolved configured feature: {B}", resolve_feature=lambda _: None, dependencies=(B,))
