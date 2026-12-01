"""Original structure-placement inputs; no private templates or pack identifiers."""
from dataclasses import replace
import unittest

from bedrock_port.planner import Entry
from bedrock_port.structure_plan import plan_structure
from bedrock_port.structure_states import JavaBlockState
from bedrock_port.template_native import TEMPLATE_RUNTIME, TEMPLATE_TYPE
from bedrock_port.template_placement import plan_template_placement
from tests.structure_fixture import encode_structure


KIND = "minecraft:structure_template_feature"
NAME = "marker_lab:nested/arch"
FEATURE = "marker_lab:arch_patch"


def definition(**fields):
    return {"format_version": "1.21.0", KIND: {
        "description": {"identifier": FEATURE}, "structure_name": NAME,
        "facing_direction": "south", **fields,
    }}


def target(rotation=0, size=(2, 2, 3)):
    raw = encode_structure(size, [
        ("minecraft:obsidian", {}),
        ("minecraft:carved_pumpkin", {"minecraft:cardinal_direction": "south"}),
    ], {(0, 0, 0): 0, (0, 1, 0): 1})
    return Entry("structure", NAME, "original fixture", "owner", **plan_structure(raw, rotation, None))


class TemplatePlacementTests(unittest.TestCase):
    def setUp(self):
        self.template = target()
        self.assertTrue(self.template.structure_nbt, self.template.reason)
        self.requests = []

    def lookup(self, name):
        self.requests.append(name)
        return self.template, None

    def plan(self, document, **kwargs):
        return plan_template_placement(document, resolve_template=self.lookup, **kwargs)

    def test_air_only_grounded_unburied_with_default_radius(self):
        document = definition(constraints={"grounded": {}, "unburied": {},
                                           "block_intersection": {"block_allowlist": ["minecraft:air"]}})
        plan = self.plan(document)
        self.assertEqual(self.requests, [NAME])
        self.assertEqual((plan.identifier, plan.status, plan.template_id, plan.reason, plan.runtime),
                         (FEATURE, "automatic", NAME, None, TEMPLATE_RUNTIME))
        self.assertEqual(plan.configured_feature, {
            "type": TEMPLATE_TYPE, "template": NAME, "size": [2, 2, 3], "rotation": "none",
            "grounded": True, "unburied": True, "block_allowlist": ["minecraft:air"],
        })
        self.assertEqual(plan.limitations, (
            "Java uses a centered X/Z footprint at the input Y; Bedrock anchor and seed-level parity are not verified.",
            "Java treats the authored template as south-facing; Bedrock source orientation has not been independently verified.",
            "Java conservatively requires support below every footprint column, measured by a sturdy upper face.",
            "Java conservatively rejects columns whose world surface is above the footprint base.",
            "Java tests allowed intersection blocks across the entire bounding box, including omitted template cells.",
        ))
        self.assertNotIn("adjustment_radius", document[KIND])
        self.assertEqual(self.template, target())

    def test_cardinal_rotation_relative_to_baked_template_rotation(self):
        for baked, facing, rotation in (
            (0, "south", "none"), (0, "west", "clockwise_90"), (0, "north", "180"),
            (0, "east", "counterclockwise_90"), (90, "west", "none"), (90, "south", "counterclockwise_90"),
        ):
            with self.subTest(baked=baked, facing=facing):
                self.template = target(baked)
                self.assertIsNone(self.template.reason)
                plan = self.plan(definition(facing_direction=facing))
                self.assertEqual(plan.configured_feature, {"type": TEMPLATE_TYPE, "template": NAME,
                    "size": [3, 2, 2] if baked else [2, 2, 3], "rotation": rotation})
                self.assertEqual((plan.status, plan.reason, plan.runtime), ("automatic", None, TEMPLATE_RUNTIME))

    def test_random_and_omitted_facing_use_runtime_cardinal_rotation(self):
        for baked in (0, 90):
            self.template = target(baked)
            for omitted in (False, True):
                with self.subTest(baked=baked, omitted=omitted):
                    document = definition(facing_direction="random", constraints={"grounded": {}})
                    if omitted:
                        del document[KIND]["facing_direction"]
                    before = repr(document)
                    plan = self.plan(document)
                    self.assertEqual(repr(document), before)
                    self.assertEqual((plan.status, plan.reason, plan.template_id, plan.runtime),
                                     ("automatic", None, NAME, TEMPLATE_RUNTIME))
                    self.assertEqual(plan.configured_feature, {"type": TEMPLATE_TYPE, "template": NAME,
                        "size": [3, 2, 2] if baked else [2, 2, 3], "rotation": "random", "grounded": True})

    def test_bounded_search_and_whole_block_allowlist(self):
        checked = []

        def blocks(name, states):
            checked.append((name, states))
            return JavaBlockState("marker_lab:brush", {}) if name == "source:brush" else None

        plan = self.plan(definition(adjustment_radius=2, constraints={"block_intersection": {
            "block_allowlist": ["minecraft:air", "source:brush", "source:brush"],
        }}), resolve_match=blocks)
        self.assertEqual((plan.reason, plan.status), (None, "automatic"))
        self.assertEqual(plan.configured_feature, {"type": TEMPLATE_TYPE, "template": NAME,
            "size": [2, 2, 3], "rotation": "none", "adjustment_radius": 2,
            "block_allowlist": ["minecraft:air", "marker_lab:brush"]})
        self.assertNotIn(("minecraft:air", {}), checked)
        self.assertEqual(plan.block_dependencies, ("marker_lab:brush",))
        self.assertIn("Java searches same-Y sites by squared horizontal distance; Bedrock search and tie order are not preserved.",
                      plan.limitations)

    def test_forbidden_controls_do_not_resolve_or_emit(self):
        for fields, reason in (
            ({"facing_direction": "up"}, "facing_direction: expected an explicit fixed cardinal direction"),
            ({"facing_direction": None}, "facing_direction: expected an explicit fixed cardinal direction"),
            ({"adjustment_radius": 3}, "adjustment_radius exceeds the supported limit of 2"),
            ({"constraints": {"slope": {}}}, "unsupported constraints fields: slope"),
            ({"constraints": {"grounded": {"percent": 0.5}}}, "unsupported constraints.grounded fields: percent"),
            ({"constraints": {"unburied": {"allow_roofs": True}}}, "unsupported constraints.unburied fields: allow_roofs"),
            ({"constraints": {"block_intersection": {"block_denylist": ["minecraft:water"]}}},
             "unsupported constraints.block_intersection fields: block_denylist"),
            ({"constraints": {"block_intersection": {"block_allowlist": []}}},
             "constraints.block_intersection.block_allowlist must explicitly list blocks"),
            ({"constraints": {"block_intersection": {"block_allowlist": ["minecraft:air"] * 65}}},
             "constraints.block_intersection.block_allowlist exceeds the supported limit of 64"),
            ({"constraints": {"block_intersection": {"block_allowlist": [{"name": "minecraft:air", "states": {"x": 1}}]}}},
             "constraints.block_intersection.block_allowlist[0]: state-specific block matches are not translated"),
            ({"constraints": {"block_intersection": {"block_allowlist": ["source:missing"]}}},
             "constraints.block_intersection.block_allowlist[0]: unresolved block source:missing"),
            ({"y_offset": -1}, "unsupported structure_template_feature fields: y_offset"),
        ):
            with self.subTest(fields=fields):
                self.assert_rejected(self.plan(definition(**fields)), "manual", reason)
                self.assertEqual(self.requests, [])

    def test_malformed_controls_do_not_resolve_or_emit(self):
        for fields, reason in (
            ({"structure_name": "marker_lab:../arch"}, "structure_name must be a namespaced template ID"),
            ({"adjustment_radius": True}, "adjustment_radius must be a nonnegative integer"),
            ({"adjustment_radius": -1}, "adjustment_radius must be a nonnegative integer"),
            ({"constraints": []}, "constraints must be an object"),
        ):
            with self.subTest(fields=fields):
                self.assert_rejected(self.plan(definition(**fields)), "unsupported", reason)
                self.assertEqual(self.requests, [])

    def test_template_must_be_visible_converted_and_within_placement_limits(self):
        for entry, problem, reason in (
            (None, None, f"structure_name: no emitted Java template for {NAME}"),
            (None, "not visible through manifest dependencies",
             f"structure_name: no emitted Java template for {NAME} (not visible through manifest dependencies)"),
            (replace(self.template, structure_nbt=None), None, f"structure_name: no emitted Java template for {NAME}"),
            (replace(self.template, data={**self.template.data, "rotation": 45}), None,
             f"structure_name: unverified baked rotation for {NAME}"),
            (replace(self.template, data={**self.template.data, "size": [2, 2, 2]}), None,
             f"structure_name: inconsistent converted footprint for {NAME}"),
            (target(size=(17, 1, 2)), None, f"structure_name: {NAME} exceeds the native footprint limit"),
            (target(size=(16, 5, 16)), None, f"structure_name: {NAME} exceeds the native footprint limit"),
        ):
            with self.subTest(reason=reason):
                plan = plan_template_placement(definition(), resolve_template=lambda _: (entry, problem))
                self.assert_rejected(plan, "manual", reason)

    def assert_rejected(self, plan, status, reason):
        self.assertEqual((plan.identifier, plan.status, plan.reason), (FEATURE, status, reason))
        self.assertEqual((plan.configured_feature, plan.runtime, plan.template_id, plan.block_dependencies,
                          plan.limitations), (None, None, None, (), ()))
