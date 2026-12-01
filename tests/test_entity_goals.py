"""Authored component fixtures for the independent terrestrial goal profile."""
from copy import deepcopy
import json
import unittest

from bedrock_port.entity_goals import analyze_goals


def components(**entries):
    return {"minecraft:" + name.replace("__", "."): value
            for name, value in entries.items()}


def ground():
    return components(navigation__walk={}, movement__basic={}, jump__static={},
                      movement={"value": 0.25})


def target(value="player", **settings):
    return {"priority": 2, "must_see": True, "within_radius": 16,
            "entity_types": [{"filters": {"test": "is_family", "subject": "other",
                                          "value": value}, "max_dist": 16}],
            **settings}


class EntityGoalTests(unittest.TestCase):
    def test_native_ground_player_target_and_melee(self):
        source = ground() | components(
            behavior__melee_attack={"priority": 2, "speed_multiplier": 1.25, "track_target": True},
            behavior__nearest_attackable_target=target(), attack={"damage": 3},
            type_family={"family": ["sentinel", "mob"]},
        )
        before = deepcopy(source)
        profile = analyze_goals(source)
        self.assertEqual(profile, {
            "accepted": sorted(set(source) - {"minecraft:attack", "minecraft:movement"}),
            "rejected": {},
            "values": {
                "navigation": "walk", "movement": "basic", "jump": "static",
                "families": ["sentinel", "mob"], "missing_dependencies": {},
                "goals": [
                    {"kind": "nearest_attackable_target", "selector": "target", "priority": 2,
                     "family": "player", "entity_type": "minecraft:player", "max_dist": 16.0,
                     "within_radius": 16.0, "must_see": True, "must_reach": False},
                    {"kind": "melee_attack", "selector": "goal", "priority": 2,
                     "speed_multiplier": 1.25, "track_target": True},
                ],
            },
        })
        self.assertEqual(profile, json.loads(json.dumps(profile, allow_nan=False)))
        self.assertEqual(source, before)

    def test_passive_player_temptation_preempts_wander_without_consuming_item(self):
        source = ground() | components(
            behavior__random_stroll={"priority": 7, "speed_multiplier": 0.8},
            behavior__tempt={"priority": 3, "items": ["minecraft:wheat"], "can_get_scared": False},
        )
        profile = analyze_goals(source)
        self.assertEqual(profile["rejected"], {})
        self.assertEqual(profile["values"]["missing_dependencies"], {})
        self.assertEqual(profile["values"]["goals"], [
            {"kind": "tempt", "selector": "goal", "priority": 3,
             "speed_multiplier": 1.0, "item": "minecraft:wheat"},
            {"kind": "random_stroll", "selector": "goal", "priority": 7,
             "speed_multiplier": 0.8},
        ])
        self.assertEqual(analyze_goals(dict(reversed(list(source.items())))), profile)

    def test_exact_vanilla_cow_predicate_and_explicit_ranges(self):
        candidate = target("cow", within_radius=12, must_reach=True)
        candidate["entity_types"][0]["filters"]["operator"] = "equals"
        candidate["entity_types"][0]["max_dist"] = 8
        profile = analyze_goals(ground() | components(behavior__nearest_attackable_target=candidate))
        self.assertEqual(profile["rejected"], {})
        self.assertEqual(profile["values"]["goals"], [
            {"kind": "nearest_attackable_target", "selector": "target", "priority": 2,
             "family": "cow", "entity_type": "minecraft:cow", "max_dist": 8.0,
             "within_radius": 12.0, "must_see": True, "must_reach": True},
        ])

    def test_broader_predicates_and_target_settings_are_not_dropped(self):
        for alteration in (
            {"filters": {"test": "is_family", "subject": "other", "operator": "!=", "value": "player"}},
            {"filters": {"test": "is_family", "subject": "self", "value": "player"}},
            {"filters": {"test": "is_family", "value": "player"}},
            {"filters": {"test": "is_family", "subject": "other", "value": "monster"}},
            {"filters": {"all_of": [{"test": "is_family", "subject": "other", "value": "player"}]}},
            {"filters": {"test": "is_family", "subject": "other", "value": "player", "domain": "x"}},
            {"priority": 0}, {"max_dist": False},
        ):
            with self.subTest(alteration=alteration):
                candidate = target()
                candidate["entity_types"][0].update(alteration)
                profile = analyze_goals(components(behavior__nearest_attackable_target=candidate))
                self.assertEqual(profile["values"]["goals"], [])
                self.assertEqual(list(profile["rejected"]), ["minecraft:behavior.nearest_attackable_target"])
        for candidate in (target(reselect_targets=True), target(must_see=False),
                          target(within_radius=float("inf")), target(entity_types=[]),
                          target(entity_types=target()["entity_types"] * 2)):
            with self.subTest(candidate=candidate):
                profile = analyze_goals(components(behavior__nearest_attackable_target=candidate))
                self.assertEqual(profile["values"]["goals"], [])
                self.assertTrue(profile["rejected"])

    def test_tied_movement_goals_are_not_reordered_or_silently_selected(self):
        profile = analyze_goals(ground() | components(
            behavior__random_stroll={"priority": 0},
            behavior__tempt={"priority": 0, "items": ["minecraft:wheat"]},
        ))
        self.assertEqual(profile["values"]["goals"], [])
        self.assertEqual(profile["rejected"], {
            "minecraft:behavior.random_stroll": "goal priority 0 is shared by movement goals",
            "minecraft:behavior.tempt": "goal priority 0 is shared by movement goals",
        })

    def test_same_selector_look_and_target_ties_are_explicitly_rejected(self):
        profile = analyze_goals(ground() | components(
            behavior__hurt_by_target={"priority": 2}, behavior__nearest_attackable_target=target(),
            behavior__look_at_player={"priority": 3}, behavior__random_look_around={"priority": 3},
        ))
        self.assertEqual(profile["values"]["goals"], [])
        self.assertEqual(profile["rejected"], {
            "minecraft:behavior.hurt_by_target": "goal priority 2 is shared by target goals",
            "minecraft:behavior.nearest_attackable_target": "goal priority 2 is shared by target goals",
            "minecraft:behavior.look_at_player": "goal priority 3 is shared by conflicting action goals",
            "minecraft:behavior.random_look_around": "goal priority 3 is shared by conflicting action goals",
        })

    def test_nonconflicting_goals_can_share_an_action_priority(self):
        source = ground() | components(behavior__look_at_player={"priority": 3},
                                       behavior__random_stroll={"priority": 3})
        profile = analyze_goals(source)
        self.assertEqual(profile["rejected"], {})
        self.assertEqual(profile["values"]["goals"], [
            {"kind": "look_at_player", "selector": "goal", "priority": 3, "look_distance": 8.0, "probability": 0.02},
            {"kind": "random_stroll", "selector": "goal", "priority": 3, "speed_multiplier": 1.0},
        ])
        self.assertEqual(analyze_goals(dict(reversed(list(source.items())))), profile)

    def test_independent_recognition_does_not_satisfy_dependencies(self):
        profile = analyze_goals(components(
            navigation__walk={}, behavior__melee_attack={"priority": 1},
            behavior__nearest_attackable_target=target(must_see=False),
        ))
        self.assertEqual(profile["accepted"], ["minecraft:behavior.melee_attack", "minecraft:navigation.walk"])
        self.assertEqual(profile["values"]["goals"], [
            {"kind": "melee_attack", "selector": "goal", "priority": 1,
             "speed_multiplier": 1.0, "track_target": False},
        ])
        self.assertEqual(profile["values"]["missing_dependencies"], {
            "minecraft:behavior.melee_attack": ["minecraft:attack", "minecraft:behavior.nearest_attackable_target",
                                                "minecraft:jump.static", "minecraft:movement", "minecraft:movement.basic"],
            "minecraft:navigation.walk": ["minecraft:jump.static", "minecraft:movement", "minecraft:movement.basic"],
        })
        self.assertIn("minecraft:behavior.nearest_attackable_target", profile["rejected"])

    def test_rejects_unsupported_navigation_options_and_conflicting_modes(self):
        for patch in (components(navigation__walk={"is_amphibious": True}),
                      components(navigation__walk={"can_walk": 1}),
                      components(navigation__walk={"can_open_doors": True}),
                      components(navigation__walk={"can_path_over_water": True}),
                      components(navigation__walk={"can_walk": False}),
                      components(navigation__walk={"extra": False})):
            with self.subTest(patch=patch):
                profile = analyze_goals(ground() | patch)
                self.assertNotIn("navigation", profile["values"])
                self.assertIn("minecraft:navigation.walk", profile["rejected"])
        for patch in (components(navigation__swim={}), components(movement__fly={}),
                      components(jump__dynamic={}), components(can_fly={})):
            with self.subTest(patch=patch):
                profile = analyze_goals(ground() | patch | components(behavior__random_stroll={"priority": 3}))
                self.assertTrue(set(patch) <= set(profile["rejected"]))
                self.assertIn("minecraft:navigation.walk", profile["rejected"])
                self.assertEqual(profile["values"]["missing_dependencies"]["minecraft:behavior.random_stroll"],
                                 ["minecraft:navigation.walk"])
        equivalent = ground() | components(navigation__walk={"can_walk": True, "is_amphibious": False})
        self.assertEqual(analyze_goals(equivalent), analyze_goals(ground()))

    def test_unknown_behaviors_events_and_interactions_are_never_approximated(self):
        unsupported = components(behavior__ranged_attack={}, behavior__delayed_attack={},
                                 behavior__hurt_by_target={}, behavior__float={},
                                 behavior__unknown={}, interact={"interactions": [{"on_interact": {"event": "open"}}]},
                                 healable={"items": []}, rideable={}, tameable={},
                                 spawn_egg_interaction={}, on_target_acquired={"event": "wake"})
        unsupported |= {"component_groups": {"awakened": {}}, "events": {"open": {}}, "spawn_rules": []}
        profile = analyze_goals(ground() | unsupported)
        self.assertEqual(set(profile["rejected"]), set(unsupported))
        self.assertEqual(profile["values"]["goals"], [])
        self.assertEqual(profile["accepted"], ["minecraft:jump.static", "minecraft:movement.basic", "minecraft:navigation.walk"])

    def test_rejects_malformed_or_unmapped_settings_without_mutating_input(self):
        invalid = [
            ("behavior.random_stroll", {"priority": True}),
            ("behavior.random_stroll", {"priority": 2147483647}),
            ("behavior.random_stroll", {"priority": -1}),
            ("behavior.random_stroll", {"priority": 1, "speed_multiplier": float("nan")}),
            ("behavior.random_stroll", {"priority": 1, "speed_multiplier": 10**400}),
            ("behavior.random_stroll", {"priority": 1, "speed_multiplier": 0}),
            ("behavior.random_stroll", {"priority": 1, "interval": 5}),
            ("behavior.tempt", {"priority": 1, "items": ["addon:wheat"]}),
            ("behavior.tempt", {"priority": 1, "items": ["minecraft:wheat", "minecraft:apple"]}),
            ("behavior.tempt", {"priority": 1, "items": ["minecraft:wheat"], "can_get_scared": True}),
            ("behavior.melee_attack", {"priority": 1, "on_attack": {"event": "attack"}}),
            ("behavior.melee_attack", {"priority": 1, "reach_multiplier": 2}),
            ("type_family", {"family": ["mob", "mob"]}),
            ("type_family", {"family": [True]}),
            ("jump.static", {"jump_power": 0.7}),
            ("movement.basic", {"max_turn": 12}),
            ("movement.basic", []),
        ]
        for name, value in invalid:
            with self.subTest(name=name, value=value):
                key = "minecraft:" + name
                source = ground() | {key: value}
                before = deepcopy(source)
                profile = analyze_goals(source)
                self.assertIn(key, profile["rejected"])
                self.assertNotIn(key, profile["accepted"])
                self.assertEqual(source, before)

    def test_leaves_other_profile_components_and_empty_input_alone(self):
        expected = {"values": {"goals": [], "missing_dependencies": {}}, "accepted": [], "rejected": {}}
        self.assertEqual(analyze_goals({}), expected)
        self.assertEqual(analyze_goals(components(movement={"value": 0.25}, health={"value": 8},
                                                 attack={"damage": 2}, collision_box={})), expected)
