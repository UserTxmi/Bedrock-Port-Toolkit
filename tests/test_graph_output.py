"""Composition plan emission through the public convert command."""
from dataclasses import replace
from hashlib import sha256
import json
import unittest

from bedrock_port.planner import Entry, Plan
from bedrock_port.world_composition import plan_composition
from bedrock_port.world_composition_native import AGGREGATE_RUNTIME
from tests import test_world_output as world


_HELPER = "src/generated/main/java/bedrockport/generated/BedrockAggregateFeature.java"
_MANUAL_HELPER = "src/main/java/bedrockport/generated/BedrockAggregateFeature.java"
_CHILD = "world_lab:nested/marker"


def _composition(name, kind, **fields):
    identifier = f"world_lab:nested/{name}"
    feature = plan_composition({"format_version": "1.26.0", f"minecraft:{kind}_feature": {
        "description": {"identifier": identifier}, **fields,
    }}, resolve_feature=lambda ref: ref)
    return Entry("world_feature", identifier, f"features/{name}.json", "fixture",
                 world_feature=feature, limitations=feature.limitations)


class GraphOutputTests(unittest.TestCase):
    setUp = world.WorldOutputTests.setUp
    convert = world.WorldOutputTests.convert
    snapshot = world.WorldOutputTests.snapshot

    def assert_converted(self, *entries):
        plan = Plan((), entries, {})
        expected = {"inventory": plan.report(),
                    "counts": {"planned": len(plan.planned), "emitted": len(plan.planned),
                               "unsupported": len(entries) - len(plan.planned)},
                    "emitted": [{"type": row.kind, "id": row.id,
                                 **({"limitations": list(row.limitations)} if row.limitations else {})}
                                for row in plan.planned]}
        self.assertEqual(self.convert(*entries), (0, json.dumps(expected, indent=2, sort_keys=True) + "\n", ""))

    def put(self, relative, data):
        file = self.output / relative
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)

    def test_emits_nested_native_payloads_and_one_registration_then_removes_helper(self):
        leaf = world._feature()
        overlay = _composition("overlay", "aggregate", features=[_CHILD])
        weighted = _composition("weighted", "weighted_random", features=[[overlay.id, 3], [_CHILD, 1]])
        scatter = _composition("scatter", "scatter", places_feature=weighted.id, iterations=2, x=1, y=0, z=0)
        success = _composition("success", "aggregate", features=[scatter.id, _CHILD, scatter.id],
                               early_out="first_success")
        failure = _composition("failure", "aggregate", features=[success.id], early_out="first_failure")
        rule = world._rule("world_lab:nested/rule", feature=failure.id)
        without_helper = (leaf, overlay, weighted, scatter)

        self.assert_converted(*without_helper)
        baseline = self.snapshot()
        self.assertNotIn(_HELPER, baseline)
        self.assertNotIn(b"BedrockAggregateFeature", baseline[world._MOD])
        entries = (*without_helper, success, failure, rule)
        self.assert_converted(*entries)
        files = self.snapshot()
        expected = {
            "overlay": {"type": "minecraft:overlay", "features": [{"feature": _CHILD, "placement": []}]},
            "weighted": {"type": "minecraft:weighted_random_selector", "features": [
                {"data": {"feature": overlay.id, "placement": []}, "weight": 3},
                {"data": {"feature": _CHILD, "placement": []}, "weight": 1},
            ]},
            "scatter": {"type": "minecraft:overlay", "features": [{"feature": weighted.id, "placement": [
                {"type": "minecraft:count", "count": 2}, {"type": "minecraft:offset", "x": 1, "y": 0, "z": 0},
            ]}]},
            "success": {"type": "bedrock_port_generated:aggregate", "features": [scatter.id, _CHILD, scatter.id],
                        "early_out": "first_success"},
            "failure": {"type": "bedrock_port_generated:aggregate", "features": [success.id],
                        "early_out": "first_failure"},
        }
        for name, payload in expected.items():
            self.assertEqual(json.loads(files[f"{world._DATA}/world_lab/worldgen/feature/nested/{name}.json"]), payload)
        self.assertEqual(json.loads(files[f"{world._DATA}/world_lab/worldgen/placed_feature/nested/rule.json"])["feature"],
                         failure.id)
        self.assertEqual(files[_HELPER], AGGREGATE_RUNTIME.java_source.encode())
        self.assertEqual(json.loads(files[world._LEDGER])["files"][_HELPER], sha256(files[_HELPER]).hexdigest())
        initializer = files[world._MOD].decode().split("public void onInitialize() {", 1)[1].split("\n    }", 1)[0]
        self.assertEqual(initializer.strip().splitlines()[0], "BedrockAggregateFeature.register();")
        self.assertEqual(files[world._MOD].count(b"BedrockAggregateFeature.register();"), 1)
        self.assert_converted(*reversed(entries))
        self.assertEqual(self.snapshot(), files)

        self.assert_converted(*without_helper)
        self.assertEqual(self.snapshot(), baseline)

    def test_rejects_unowned_helper_alias_and_manual_class_collision_without_writes(self):
        leaf = world._feature()
        feature = _composition("success", "aggregate", features=[_CHILD], early_out="first_success")
        cases = ((_HELPER, "unowned output file"),
                 (_HELPER.replace("BedrockAggregateFeature.java", "bedrockaggregatefeature.java"), "unowned output file"),
                 (_MANUAL_HELPER, "conflicting generated helper"))
        for index, (relative, error) in enumerate(cases):
            with self.subTest(relative=relative):
                self.output = self.source.with_name(f"collision-{index}")
                self.put(relative, b"manual")
                self.assertEqual(self.convert(leaf, feature), (1, "", f"error: {error}: {relative!r}\n"))
                self.assertEqual(self.snapshot(), {relative: b"manual"})
        self.assert_converted(leaf)
        files = self.snapshot()
        self.assertEqual(files[_MANUAL_HELPER], b"manual")
        self.assertNotIn(_HELPER, files)

    def test_edited_owned_helper_blocks_updates_and_removal_without_writes(self):
        leaf = world._feature()
        feature = _composition("success", "aggregate", features=[_CHILD], early_out="first_success")
        self.assert_converted(leaf, feature)
        self.put(_HELPER, b"edited")
        before = self.snapshot()
        for entries in ((leaf, feature), (leaf,)):
            with self.subTest(entries=len(entries)):
                self.assertEqual(self.convert(*entries), (1, "", f"error: generated file changed: {_HELPER!r}\n"))
                self.assertEqual(self.snapshot(), before)

    def test_rejects_unknown_or_missing_runtime_without_writes(self):
        leaf = world._feature()
        feature = _composition("success", "aggregate", features=[_CHILD], early_out="first_success")
        self.assert_converted(leaf)
        before = self.snapshot()
        for runtime in (None, replace(AGGREGATE_RUNTIME, java_path="../../Unexpected.java"),
                        replace(AGGREGATE_RUNTIME, java_source="unexpected")):
            with self.subTest(path=getattr(runtime, "java_path", None)):
                invalid = replace(feature, world_feature=replace(feature.world_feature, runtime=runtime))
                self.assertEqual(self.convert(leaf, invalid),
                                 (1, "", f"error: invalid configured feature runtime: {feature.id}\n"))
                self.assertEqual(self.snapshot(), before)
