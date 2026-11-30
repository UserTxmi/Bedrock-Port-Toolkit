"""Authored fixtures for the bounded spawn-event projection."""
import json
import unittest
from copy import deepcopy

from bedrock_port.entity_events import analyze_events
from bedrock_port.entity_goals import analyze_goals
from bedrock_port.entity_physics import analyze_physics
from bedrock_port.reader import InputError, read_json


SPAWN = "minecraft:entity_spawned"
BASE = {"minecraft:health": {"value": 8, "max": 8}, "minecraft:navigation.walk": {}}
GROWTH = {"minecraft:movement": {"value": 0.25}, "minecraft:movement.basic": {}}
AI = {"minecraft:jump.static": {}, "minecraft:behavior.random_stroll": {"priority": 4}}


def entity():
    return deepcopy({
        "components": BASE,
        "component_groups": {"test:growth": GROWTH, "test:ai": AI},
        "events": {SPAWN: {"add": {"component_groups": ["test:growth", "test:ai"]}}},
    })


class EntityEventTests(unittest.TestCase):
    def test_single_spawn_activation_resolves_cross_group_prerequisites(self):
        source = entity()
        before = deepcopy(source)
        state = BASE | GROWTH | AI
        expected = {
            "spawn_event": SPAWN,
            "initial_state": {"active_groups": ["test:ai", "test:growth"],
                              "physics": analyze_physics(state), "goals": analyze_goals(state)},
            "transitions": [],
            "blockers": [],
        }
        self.assertEqual(analyze_events(source), expected)
        self.assertEqual(analyze_events(source), json.loads(json.dumps(expected, allow_nan=False)))
        self.assertEqual(source, before)
        source["events"][SPAWN]["add"]["component_groups"].reverse()
        self.assertEqual(analyze_events(source), expected)

    def test_static_source_preserves_existing_analyzer_results(self):
        state = BASE | GROWTH | AI
        expected = {"spawn_event": None, "transitions": [], "blockers": [],
                    "initial_state": {"active_groups": [], "physics": analyze_physics(state),
                                      "goals": analyze_goals(state)}}
        self.assertEqual(analyze_events({"components": state}), expected)
        self.assertEqual(analyze_events({"components": state, "events": {}, "component_groups": {}}), expected)

    def assert_no_projection(self, source, blockers):
        before = deepcopy(source)
        self.assertEqual(analyze_events(source), {
            "spawn_event": None, "initial_state": None, "transitions": [], "blockers": blockers,
        })
        self.assertEqual(source, before)

    def test_unknown_duplicate_and_unreached_groups_block_projection(self):
        for names, expected in (
            (["test:growth", "test:unknown"], ["unknown component group: test:unknown",
                                              "component group is not reached at spawn: test:ai"]),
            (["test:growth", "test:growth"], ["duplicate group in spawn activation: test:growth",
                                             "component group is not reached at spawn: test:ai"]),
            (["test:growth"], ["component group is not reached at spawn: test:ai"]),
        ):
            with self.subTest(names=names):
                source = entity()
                source["events"][SPAWN]["add"]["component_groups"] = names
                self.assert_no_projection(source, expected)

    def test_no_precedence_for_equal_or_conflicting_component_declarations(self):
        for group, name, payload, previous in (
            ("test:growth", "minecraft:health", BASE["minecraft:health"], "components"),
            ("test:growth", "minecraft:health", {"value": 16, "max": 16}, "components"),
            ("test:growth", "minecraft:jump.static", {}, "component_groups.test:ai"),
        ):
            with self.subTest(group=group, name=name, payload=payload):
                source = entity()
                source["component_groups"][group][name] = payload
                self.assert_no_projection(source, [
                    f"duplicate component {name}: {previous} and component_groups.{group}",
                ])

    def test_other_entry_points_and_actions_are_never_ignored(self):
        for name in ("minecraft:entity_born", "minecraft:entity_transformed", "test:switch"):
            with self.subTest(name=name):
                source = entity()
                source["events"][name] = {"remove": {"component_groups": ["test:ai"]}}
                self.assert_no_projection(source, [f"unsupported entity event: {name}"])
        for action in ("remove", "trigger", "sequence", "randomize", "filters", "set_property", "queue_command"):
            with self.subTest(action=action):
                source = entity()
                source["events"][SPAWN][action] = {}
                self.assert_no_projection(source, [f"{SPAWN}: unsupported spawn action: {action}"])
        source = entity()
        del source["events"]
        self.assert_no_projection(source, [f"component groups require {SPAWN}"])

    def test_event_invocations_and_unowned_primitives_are_diagnostic(self):
        source = entity()
        source["components"]["minecraft:timer"] = {"time_down_event": {"event": SPAWN}}
        source["component_groups"]["test:ai"]["minecraft:interact"] = {
            "interactions": [{"on_interact": {"event": SPAWN}}],
        }
        source["component_groups"]["test:ai"]["minecraft:behavior.random_stroll"]["on_start"] = {"event": SPAWN}
        source["component_groups"]["test:growth"]["test:unknown"] = {}
        profile = analyze_events(source)
        self.assertEqual(profile["blockers"], [
            "minecraft:behavior.random_stroll: unsupported component fields: on_start",
            "minecraft:interact: direct player interaction has no supported conversion",
            "minecraft:timer: entity events and triggers are not converted",
            "unsupported component: test:unknown",
        ])
        self.assertEqual(profile["transitions"], [])
        self.assertEqual(profile["initial_state"]["goals"]["values"]["goals"], [])

    def test_missing_dependencies_from_effective_state_remain_blockers(self):
        source = entity()
        del source["component_groups"]["test:ai"]["minecraft:jump.static"]
        self.assertEqual(analyze_events(source)["blockers"], [
            "minecraft:behavior.random_stroll: missing dependencies: minecraft:jump.static",
            "minecraft:navigation.walk: missing dependencies: minecraft:jump.static",
        ])

    def test_malformed_shapes_and_reader_duplicate_json_keys(self):
        for section in ("components", "component_groups", "events"):
            with self.subTest(section=section):
                source = entity()
                source[section] = []
                self.assert_no_projection(source, [f"{section} must be an object"])
        source = entity()
        source["component_groups"]["test:ai"] = []
        self.assert_no_projection(source, ["component_groups.test:ai must be a nonempty object"])
        for activation in (None, {}, {"component_groups": [], "extra": True},
                           {"component_groups": []}, {"component_groups": [False]}):
            with self.subTest(activation=activation):
                source = entity()
                source["events"][SPAWN]["add"] = activation
                self.assert_no_projection(source, [f"{SPAWN}.add must contain only a nonempty component_groups list of names"])
        with self.assertRaisesRegex(InputError, "duplicate JSON key: add"):
            read_json(b'{"events":{"minecraft:entity_spawned":{"add":{},"add":{}}}}')
