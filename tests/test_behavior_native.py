"""Original Trail Finch behavior fixture and functional generation checks."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from bedrock_port import behavior_native
from bedrock_port.reader import InputError
from tests.test_entity_native import ANIMATIONS, CLIP_ID, GEOMETRY, GEOMETRY_ID, TEXTURE, _json, _png

ENTITY_ID = "trail_lab:finch"
COMPONENTS = {
    "minecraft:health": {"value": 16, "max": 20},
    "minecraft:collision_box": {"width": 0.7, "height": 1.1},
    "minecraft:movement": {"value": 0.24},
    "minecraft:attack": {"damage": 3},
    "minecraft:knockback_resistance": {"value": 0.2},
    "minecraft:physics": {"has_collision": True, "has_gravity": True},
    "minecraft:pushable": {"is_pushable": False, "is_pushable_by_piston": False},
    "minecraft:navigation.walk": {"can_walk": True, "is_amphibious": False},
    "minecraft:movement.basic": {},
    "minecraft:jump.static": {},
    "minecraft:behavior.nearest_attackable_target": {
        "priority": 1, "must_see": True, "must_reach": True, "within_radius": 8,
        "entity_types": [{"filters": {"test": "is_family", "subject": "other", "value": "cow"},
                          "max_dist": 6}],
    },
    "minecraft:behavior.melee_attack": {"priority": 2, "speed_multiplier": 1.1, "track_target": True},
    "minecraft:behavior.tempt": {"priority": 3, "items": ["minecraft:wheat"], "speed_multiplier": 0.8},
    "minecraft:behavior.random_stroll": {"priority": 4, "speed_multiplier": 0.7},
}


def _entity(root, components, entity_id=ENTITY_ID):
    _json(root, "behavior/entities/finch.json", {"format_version": "1.20.0", "minecraft:entity": {
        "description": {"identifier": entity_id, "is_spawnable": True, "is_summonable": True},
        "components": components,
    }})
    _json(root, "resources/entity/finch.entity.json", {"format_version": "1.10.0", "minecraft:client_entity": {
        "description": {"identifier": entity_id, "geometry": {"default": GEOMETRY_ID},
                        "textures": {"default": TEXTURE}, "animations": {"walk": CLIP_ID}},
    }})


def trail_fixture(root):
    """Build the public original fixture without altering any third-party input."""
    resource_uuid = "8eb93973-c138-4ee2-b104-53164c0c6001"
    _json(root, "resources/manifest.json", {"format_version": 2, "header": {
        "name": "Trail Finch visuals", "uuid": resource_uuid, "version": [1, 0, 0]},
        "modules": [{"type": "resources"}],
    })
    _json(root, "resources/models/entity/finch.geo.json", GEOMETRY)
    _json(root, "resources/animations/finch.animation.json", ANIMATIONS)
    texture = root / "resources" / TEXTURE
    texture.parent.mkdir(parents=True)
    texture.write_bytes(_png())
    _json(root, "behavior/manifest.json", {
        "format_version": 2, "header": {"name": "Trail Finch", "description": "Original native AI fixture",
        "uuid": "d34616df-3ae7-4a27-9d97-314de67563ab", "version": [1, 0, 0], "min_engine_version": [1, 20, 0]},
        "modules": [{"type": "data", "uuid": "7dc552b4-7421-43ec-b826-63e7d00f88c1", "version": [1, 0, 0]}],
        "dependencies": [{"uuid": resource_uuid, "version": [1, 0, 0]}],
    })
    _entity(root, COMPONENTS)
    return root


class NativeBehaviorTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        base = Path(scratch.name)
        self.input = trail_fixture(base / "input")
        self.output = base / "project"

    def generate(self, *, output=None, clip=CLIP_ID, entity_id=ENTITY_ID, texture=TEXTURE):
        return behavior_native.generate_mob(self.input, output or self.output, entity_id, GEOMETRY_ID, texture, clip)

    @staticmethod
    def snapshot(root):
        return {file.relative_to(root): file.read_bytes() if file.is_file() else None for file in root.rglob("*")}

    def rejected(self, reason, **kwargs):
        original = self.snapshot(self.input)
        output = self.snapshot(self.output)
        with self.assertRaisesRegex(InputError, reason):
            self.generate(**kwargs)
        self.assertEqual(self.snapshot(self.input), original)
        self.assertEqual(self.snapshot(self.output), output)
        if not output:
            self.assertFalse(self.output.exists())

    def test_functional_profile_and_opt_in_locomotion(self):
        original = self.snapshot(self.input)
        report = self.generate()
        self.assertEqual(json.loads(json.dumps(report)), report)
        self.assertEqual(self.snapshot(self.input), original)
        self.assertEqual(report["status"], "generated")
        self.assertEqual(report["entity_id"], ENTITY_ID)
        self.assertEqual(report["physics"]["values"]["health"], {"current": 16, "max": 20})
        goals = report["goals"]["values"]["goals"]
        self.assertEqual([(g["selector"], g["priority"], g["kind"]) for g in goals], [
            ("target", 1, "nearest_attackable_target"), ("goal", 2, "melee_attack"),
            ("goal", 3, "tempt"), ("goal", 4, "random_stroll"),
        ])
        self.assertEqual((goals[0]["entity_type"], goals[0]["max_dist"], goals[0]["within_radius"]),
                         ("minecraft:cow", 6, 8))
        self.assertEqual(report["animation_policy"], "locomotion_loop")
        self.assertEqual(report["clip"]["id"], CLIP_ID)
        self.assertTrue((self.output / ".bedrock-port-entity-preview").is_file())
        self.assertTrue(any(b"extends PathfinderMob" in raw for p, raw in self.snapshot(self.output).items()
                            if p.suffix == ".java"))
        self.assertTrue(any(b"walkAnimationSpeed" in raw for p, raw in self.snapshot(self.output).items()
                            if p.suffix == ".java"))

    def test_static_player_selector_and_distinct_registrations(self):
        components = deepcopy(COMPONENTS)
        target = components["minecraft:behavior.nearest_attackable_target"]
        target["entity_types"][0]["filters"]["value"] = "player"
        target["must_reach"] = False
        _entity(self.input, components)
        first = self.generate(clip=None)
        self.assertEqual(first["animation_policy"], "static")
        self.assertIsNone(first["clip"])
        self.assertEqual(first["goals"]["values"]["goals"][0]["entity_type"], "minecraft:player")
        other = "trail_lab:other"
        _entity(self.input, components, other)
        second = self.generate(output=self.output.with_name("other"), entity_id=other, clip=None)
        self.assertEqual(second["entity_id"], other)
        self.assertNotEqual(first["mod_id"], second["mod_id"])

    def test_rejects_unmapped_or_unfaithful_behavior_without_creating_output(self):
        for name, tweak, reason in (
            ("unknown", {"minecraft:custom": {}}, "minecraft:custom"),
            ("goals", {"minecraft:behavior.ranged_attack": {}}, "ranged_attack"),
            ("rejected physics", {"minecraft:attack": {"damage": [1, 3]}}, "attack"),
            ("unrepresentable", {"minecraft:physics": {"has_collision": False}}, "has_collision"),
            ("missing", {"minecraft:jump.static": None}, "jump.static"),
            ("movement underflows", {"minecraft:movement": {"value": 1e-100}}, "movement"),
            ("melee aim", {"minecraft:behavior.melee_attack": {"priority": 2, "track_target": False}}, "track_target"),
            ("target distance", {"minecraft:behavior.nearest_attackable_target":
                                 COMPONENTS["minecraft:behavior.nearest_attackable_target"] | {"within_radius": 17}},
             "within_radius must not exceed 16"),
            ("custom cow family", {"minecraft:type_family": {"family": ["cow"]}}, "own cow family"),
            ("movement cap", {"minecraft:movement": {"value": 0.24, "max": 1}}, "movement.*max"),
            ("current only", {"minecraft:health": {"value": 3}}, "health.*max"),
            ("dead", {"minecraft:health": {"value": 0, "max": 3}}, "health.*current"),
            ("zero damage", {"minecraft:attack": {"damage": 0}}, "attack"),
        ):
            with self.subTest(name=name):
                components = COMPONENTS | tweak
                _entity(self.input, {k: v for k, v in components.items() if v is not None})
                self.rejected(reason)

    def test_rejects_reserved_ids_outputs_and_nonlooping_clip(self):
        _entity(self.input, COMPONENTS, "minecraft:cow")
        self.rejected("safe explicit custom entity identifier", entity_id="minecraft:cow")
        _entity(self.input, COMPONENTS)
        self.rejected("must match the linked client entity", texture="textures/entity/unbound.png")
        self.rejected("must match a linked client animation binding", clip="animation.unbound")
        clips = deepcopy(ANIMATIONS)
        clips["animations"][CLIP_ID]["loop"] = False
        _json(self.input / "resources", "animations/finch.animation.json", clips)
        self.rejected("loop")
        self.generate(clip=None)
        self.rejected("requires a new output directory", clip=None)
        self.rejected("must not target an entity preview project", output=self.output / "nested", clip=None)
        self.rejected("input and output must not overlap", output=self.input / "nested", clip=None)
