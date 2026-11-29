"""Original examples assembled from public Bedrock block components and traits."""
import copy
import unittest

from bedrock_port.block_rules import plan_block, render_registration, render_resources, verified_native_shape


def block_document(*states, identifier="ceramics:banded_column", geometry="minecraft:geometry.full_block"):
    return {"format_version": "1.21.80", "minecraft:block": {
        "description": {"identifier": identifier, "traits": {
            "minecraft:placement_position": {"enabled_states": list(states)},
        }},
        "components": {"minecraft:geometry": geometry, "minecraft:material_instances": {
            "*": {"texture": "banded_clay", "render_method": "opaque"},
        }},
    }}


def pillar():
    doc = block_document("minecraft:block_face")
    block = doc["minecraft:block"]
    block["components"]["minecraft:material_instances"].update({
        face: {"texture": "clay_rings", "render_method": "opaque"} for face in ("up", "down")
    })
    block["permutations"] = [
        {"condition": " || ".join(f"{query}.block_state ('minecraft:block_face') == '{face}'" for face in faces),
         "components": {"minecraft:transformation": {"rotation": rotation}}}
        for query, faces, rotation in (("q", ("east", "west"), [0, 0, 90]),
                                      ("query", ("south", "north"), [90, 0, 0]))
    ]
    return doc


class BlockRulesTests(unittest.TestCase):
    def manual(self, doc, reason):
        before = copy.deepcopy(doc)
        plan = plan_block(doc)
        self.assertEqual(plan.status, "manual")
        self.assertEqual(plan.reason, reason)
        self.assertIsNone(plan.family)
        self.assertEqual(plan.texture_keys, ())
        for render in (render_registration, lambda p: render_resources(p, {})):
            with self.assertRaisesRegex(ValueError, "^cannot render a manual block plan$"):
                render(plan)
        self.assertEqual(doc, before)

    def test_pillar_plan_and_resources_use_native_axis_and_resolved_textures(self):
        doc = pillar()
        before = copy.deepcopy(doc)
        plan = plan_block(doc)
        self.assertEqual((plan.status, plan.id, plan.family, plan.reason, plan.texture_keys),
                         ("planned", "ceramics:banded_column", "pillar", None, ("banded_clay", "clay_rings")))
        self.assertEqual(render_registration(plan),
                         "new net.minecraft.world.level.block.RotatedPillarBlock(BlockBehaviour.Properties.of().setId(blockKey))")
        textures = {"banded_clay": "ceramics:block/textiles/clay", "clay_rings": "ceramics:block/rings"}
        model = "ceramics:block/banded_column"
        horizontal = "ceramics:bedrock_port_pillar_horizontal/banded_column"
        model_textures = {"side": textures["banded_clay"], "end": textures["clay_rings"]}
        resources = render_resources(plan, textures)
        self.assertEqual(resources, {
            "assets/ceramics/blockstates/banded_column.json": {"variants": {
                "axis=x": {"model": horizontal, "x": 90, "y": 90},
                "axis=y": {"model": model},
                "axis=z": {"model": horizontal, "x": 90},
            }},
            "assets/ceramics/models/block/banded_column.json": {
                "parent": "minecraft:block/cube_column", "textures": model_textures,
            },
            "assets/ceramics/models/bedrock_port_pillar_horizontal/banded_column.json": {
                "parent": "minecraft:block/cube_column_horizontal", "textures": model_textures,
            },
            "assets/ceramics/items/banded_column.json": {"model": {"type": "minecraft:model", "model": model}},
        })
        self.assertEqual(doc, before)
        self.assertEqual(textures, {"banded_clay": "ceramics:block/textiles/clay", "clay_rings": "ceramics:block/rings"})

    def test_scalar_light_and_explicit_full_boxes(self):
        doc = pillar()
        block = doc["minecraft:block"]
        block["components"].update({"minecraft:light_emission": 15, "minecraft:selection_box": True,
                                    "minecraft:collision_box": {"origin": [-8, 0, -8], "size": [16, 16, 16]}})
        block["permutations"].append({"condition": "q.block_state('minecraft:block_face') == 'up'",
                                      "components": {"minecraft:transformation": {"rotation": [0, 0, 0]}}})
        self.assertEqual(render_registration(plan_block(doc)),
                         "new net.minecraft.world.level.block.RotatedPillarBlock("
                         "BlockBehaviour.Properties.of().setId(blockKey).lightLevel(state -> 15))")
        for bad in (-1, 16, True, 1.5):
            with self.subTest(bad=bad):
                block["components"]["minecraft:light_emission"] = bad
                self.manual(doc, "minecraft:light_emission must be an integer from 0 to 15")

    def test_only_complete_non_overlapping_axis_permutations_are_provable(self):
        for mutate, reason in (
            (lambda p: p.pop(), "block_face permutations do not cover all horizontal faces"),
            (lambda p: p.append(copy.deepcopy(p[0])), "multiple permutations affect block_face east"),
            (lambda p: p[0].update(condition="q.block_state('minecraft:block_face') != 'north'"),
             "unsupported block_face permutation condition"),
            (lambda p: p[0]["components"]["minecraft:transformation"].update(rotation=[90, 0, 0]),
             "block_face east does not rotate the pillar to the supported axis"),
            (lambda p: p[0]["components"].update({"minecraft:light_emission": 3}),
             "block_face permutations may only change minecraft:transformation"),
            (lambda p: p[0]["components"]["minecraft:transformation"].update(scale=[1, 0.5, 1]),
             "block_face transformations must contain only rotation"),
        ):
            with self.subTest(reason=reason):
                doc = pillar()
                mutate(doc["minecraft:block"]["permutations"])
                self.manual(doc, reason)

    def test_unverified_geometry_components_and_assets_are_not_guessed(self):
        for key, value, reason in (
            ("minecraft:geometry", "geometry.banded_column", "pillar requires built-in full-block geometry"),
            ("minecraft:collision_box", False, "pillar requires full-block minecraft:collision_box"),
            ("minecraft:collision_box", {"origin": [-8, False, -8], "size": [16, 16, 16]},
             "pillar requires full-block minecraft:collision_box"),
            ("minecraft:selection_box", {"origin": [-8, 0, -8], "size": [16, 8, 16]},
             "pillar requires full-block minecraft:selection_box"),
            ("minecraft:material_instances", {"*": {"texture": "frost", "render_method": "blend"}},
             "pillar requires explicit opaque material instances"),
            ("minecraft:material_instances", {"*": {"texture": "clay", "render_method": "opaque"},
                                               "up": {"texture": "rings", "render_method": "opaque"}},
             "pillar end faces must use the same texture"),
            ("minecraft:destructible_by_mining", {"seconds_to_destroy": 1.4},
             "unsupported block component: minecraft:destructible_by_mining"),
        ):
            with self.subTest(key=key, value=value):
                doc = pillar()
                doc["minecraft:block"]["components"][key] = value
                self.manual(doc, reason)
        plan = plan_block(pillar())
        for missing in (None, "ceramics:block/../rings", "Ceramics:block/rings"):
            with self.subTest(missing=missing):
                textures = {"banded_clay": "ceramics:block/clay"}
                if missing is not None:
                    textures["clay_rings"] = missing
                with self.assertRaisesRegex(ValueError, "^invalid or missing Java texture for 'clay_rings'$"):
                    render_resources(plan, textures)

    def test_shape_traits_do_not_prove_native_behavior(self):
        slab = block_document("minecraft:vertical_half", identifier="ceramics:tile", geometry="geometry.half_tile")
        for key in ("minecraft:collision_box", "minecraft:selection_box"):
            slab["minecraft:block"]["components"][key] = {"origin": [-8, 0, -8], "size": [16, 8, 16]}
        slab["minecraft:block"]["permutations"] = [{
            "condition": "q.block_state('minecraft:vertical_half') == 'top'",
            "components": {"minecraft:transformation": {"translation": [0, 0.5, 0]}}
        }]
        self.manual(slab, "vertical_half alone does not establish native slab geometry, merging or waterlogging")

        stairs = copy.deepcopy(slab)
        stairs["minecraft:block"]["description"]["traits"]["minecraft:placement_direction"] = {
            "enabled_states": ["minecraft:cardinal_direction"],
        }
        stairs["minecraft:block"]["description"]["states"] = {"ceramics:corner_index": [0, 1, 2, 3, 4]}
        self.manual(stairs, "stair traits do not establish native corner, geometry, collision or waterlogging behavior")

        wall = {"format_version": "1.21.130", "use_beta_features": True, "minecraft:block": {
            "description": {"identifier": "ceramics:rampart", "traits": {"minecraft:connection": {
                "enabled_states": ["minecraft:cardinal_connections"],
            }}},
            "components": {"minecraft:geometry": "geometry.rampart"},
        }}
        self.manual(wall, "cardinal connections do not establish native wall post, height or neighbor rules")

    def test_verified_slab_renders_single_and_double_states(self):
        plan = verified_native_shape("ceramics:tile", "slab", "tile_glaze")
        self.assertEqual((plan.status, plan.id, plan.family, plan.texture_keys),
                         ("planned", "ceramics:tile", "slab", ("tile_glaze",)))
        self.assertEqual(render_registration(plan),
                         "new net.minecraft.world.level.block.SlabBlock(BlockBehaviour.Properties.of().setId(blockKey))")
        texture = "ceramics:block/glaze"
        resources = render_resources(plan, {"tile_glaze": texture})
        assets = "assets/ceramics"
        self.assertEqual(resources, {
            f"{assets}/blockstates/tile.json": {"variants": {
                "type=bottom": {"model": "ceramics:block/tile"},
                "type=top": {"model": "ceramics:block/tile_top"},
                "type=double": {"model": "ceramics:block/tile_double"},
            }},
            f"{assets}/models/block/tile.json": {"parent": "minecraft:block/slab",
                "textures": {"top": texture, "side": texture, "bottom": texture}},
            f"{assets}/models/block/tile_top.json": {"parent": "minecraft:block/slab_top",
                "textures": {"top": texture, "side": texture, "bottom": texture}},
            f"{assets}/models/block/tile_double.json": {"parent": "minecraft:block/cube_all",
                "textures": {"all": texture}},
            f"{assets}/items/tile.json": {"model": {"type": "minecraft:model", "model": "ceramics:block/tile"}},
        })

    def test_verified_stair_requires_a_base_and_renders_all_native_shapes(self):
        with self.assertRaisesRegex(ValueError, "^stairs require a distinct registered Java base block identifier$"):
            verified_native_shape("ceramics:step", "stairs", "tile_glaze")
        plan = verified_native_shape("ceramics:step", "stairs", "tile_glaze", base_block="ceramics:tile")
        self.assertEqual(render_registration(plan),
                         "new net.minecraft.world.level.block.StairBlock(BuiltInRegistries.BLOCK.getOptional("
                         "Identifier.fromNamespaceAndPath(\"ceramics\", \"tile\")).orElseThrow().defaultBlockState(), "
                         "BlockBehaviour.Properties.of().setId(blockKey)) {}")
        resources = render_resources(plan, {"tile_glaze": "ceramics:block/glaze"})
        assets = "assets/ceramics"
        states = resources[f"{assets}/blockstates/step.json"]["variants"]
        self.assertEqual(set(states), {f"facing={f},half={h},shape={s}"
                         for f in ("north", "east", "south", "west") for h in ("top", "bottom")
                         for s in ("straight", "inner_left", "inner_right", "outer_left", "outer_right")})
        self.assertEqual(states["facing=east,half=bottom,shape=straight"], {"model": "ceramics:block/step"})
        self.assertEqual(states["facing=north,half=bottom,shape=inner_left"],
                         {"model": "ceramics:block/step_inner", "y": 180, "uvlock": True})
        self.assertEqual(states["facing=west,half=top,shape=outer_right"],
                         {"model": "ceramics:block/step_outer", "x": 180, "y": 270, "uvlock": True})
        for suffix, parent in (("", "stairs"), ("_inner", "inner_stairs"), ("_outer", "outer_stairs")):
            self.assertEqual(resources[f"{assets}/models/block/step{suffix}.json"], {
                "parent": f"minecraft:block/{parent}",
                "textures": dict.fromkeys(("top", "bottom", "side"), "ceramics:block/glaze"),
            })
        self.assertEqual(resources[f"{assets}/items/step.json"],
                         {"model": {"type": "minecraft:model", "model": "ceramics:block/step"}})

    def test_verified_wall_emits_multipart_and_mergeable_tag_contribution(self):
        plan = verified_native_shape("ceramics:rampart", "wall", "tile_glaze")
        self.assertEqual(render_registration(plan),
                         "new net.minecraft.world.level.block.WallBlock(BlockBehaviour.Properties.of().setId(blockKey))")
        resources = render_resources(plan, {"tile_glaze": "ceramics:block/glaze"})
        assets = "assets/ceramics"
        parts = resources[f"{assets}/blockstates/rampart.json"]["multipart"]
        self.assertEqual(len(parts), 9)
        self.assertEqual(parts[0], {"when": {"up": "true"}, "apply": {"model": "ceramics:block/rampart_post"}})
        for index, face in enumerate(("north", "east", "south", "west")):
            for offset, (height, suffix) in enumerate((("low", "side"), ("tall", "side_tall"))):
                apply = {"model": f"ceramics:block/rampart_{suffix}", "uvlock": True}
                if index:
                    apply["y"] = index * 90
                self.assertEqual(parts[1 + 2 * index + offset], {"when": {face: height}, "apply": apply})
        for suffix, parent in (("post", "template_wall_post"), ("side", "template_wall_side"),
                               ("side_tall", "template_wall_side_tall"), ("inventory", "wall_inventory")):
            self.assertEqual(resources[f"{assets}/models/block/rampart_{suffix}.json"], {
                "parent": f"minecraft:block/{parent}", "textures": {"wall": "ceramics:block/glaze"},
            })
        self.assertEqual(resources[f"{assets}/items/rampart.json"],
                         {"model": {"type": "minecraft:model", "model": "ceramics:block/rampart_inventory"}})
        self.assertEqual(resources["data/minecraft/tags/block/walls.json"],
                         {"replace": False, "values": ["ceramics:rampart"]})

    def test_invalid_identifiers_versions_and_unrecognized_blocks_are_manual(self):
        self.manual(block_document("minecraft:block_face", identifier="ceramics:../x"), "invalid Bedrock block identifier")
        invalid = pillar()
        invalid["format_version"] = "1.19.80"
        self.manual(invalid, "expected a Bedrock block format_version of 1.20.20 or newer")
        self.manual(block_document(identifier="ceramics:pretend_stair"), "no supported native shape traits")
        doc = pillar()
        doc["minecraft:block"]["description"]["states"] = {"ceramics:charged": [False, True]}
        self.manual(doc, "custom block states are not supported for pillars")


if __name__ == "__main__":
    unittest.main()
