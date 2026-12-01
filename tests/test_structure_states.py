import unittest

from bedrock_port import structure_states as states


class StructureStateTests(unittest.TestCase):
    def automatic(self, result, family, id_, properties):
        self.assertEqual(result.status, "automatic")
        self.assertIsNone(result.reason)
        self.assertEqual(result.family, family)
        self.assertEqual(result.state, states.JavaBlockState(id_, properties))

    def manual(self, result, family, reason):
        self.assertEqual(result.status, "manual")
        self.assertIsNone(result.state)
        self.assertEqual(result.family, family)
        self.assertEqual(result.reason, reason)

    def test_stateless_whitelist_requires_exact_empty_states(self):
        def unexpected_lookup(name):
            self.fail(f"looked up vanilla block {name}")

        for name in ("air", "stone", "blackstone", "obsidian", "crying_obsidian", "chiseled_tuff",
                     "chiseled_tuff_bricks", "polished_tuff", "tuff_bricks"):
            with self.subTest(name=name):
                id_ = f"minecraft:{name}"
                self.automatic(states.translate_palette_entry(id_, {}, rotation=270, resolve_custom=unexpected_lookup),
                               "vanilla_stateless", id_, {})
                extra = {"unexpected": 0}
                self.manual(states.translate_palette_entry(id_, extra), "vanilla_stateless",
                            f"{id_}: expected no states")
                self.assertEqual(extra, {"unexpected": 0})
        for name, values in (("minecraft:unknown", {}), ("minecraft:polished_tuff_stairs",
                                                         {"weirdo_direction": 2, "upside_down_bit": 0})):
            with self.subTest(name=name):
                self.manual(states.translate_palette_entry(name, values, resolve_custom=unexpected_lookup), None,
                            f"{name}: no verified vanilla block rule")

    def test_polished_tuff_slab_requires_an_observed_vertical_half(self):
        name = "minecraft:polished_tuff_slab"
        key = "minecraft:vertical_half"
        for half in ("bottom", "top"):
            for rotation in (0, 90, 180, 270):
                self.automatic(states.translate_palette_entry(name, {key: half}, rotation=rotation),
                               "vanilla_slab", name, {"type": half, "waterlogged": "false"})
        for values in ({}, {key: "double"}, {key: "bottom", "extra": 0}, {key: 0}):
            self.manual(states.translate_palette_entry(name, values), "vanilla_slab",
                        f"{name}: expected only {key}=bottom/top")
        self.manual(states.translate_palette_entry("minecraft:polished_tuff_double_slab", {}), None,
                    "minecraft:polished_tuff_double_slab: no verified vanilla block rule")

    def test_closed_barrel_facing_rotates_horizontally_only(self):
        name = "minecraft:barrel"
        for source, facing in enumerate(("down", "up", "east", "west", "north", "south")):
            values = {"facing_direction": source, "open_bit": 0}
            self.automatic(states.translate_palette_entry(name, values, rotation=90),
                           "vanilla_barrel", name, {"facing": facing, "open": "false"})
        for values in ({}, {"facing_direction": 6, "open_bit": 0}, {"facing_direction": 1, "open_bit": 1}):
            self.manual(states.translate_palette_entry(name, values), "vanilla_barrel",
                        f"{name}: expected facing_direction=0..5 and open_bit=0 only")

    def test_stone_rejects_legacy_stone_type_even_for_plain_stone(self):
        for variant in ("stone", "granite", "granite_smooth", "diorite", "diorite_smooth",
                        "andesite", "andesite_smooth"):
            with self.subTest(variant=variant):
                values = {"stone_type": variant}
                self.manual(states.translate_palette_entry("minecraft:stone", values),
                            "vanilla_stateless", "minecraft:stone: expected no states")
                self.assertEqual(values, {"stone_type": variant})

    def test_bone_requires_verified_deprecated_value_and_axis(self):
        name = "minecraft:bone_block"
        for axis, odd_axis in (("x", "z"), ("y", "y"), ("z", "x")):
            values = {"deprecated": 0, "pillar_axis": axis}
            for rotation in (0, 90, 180, 270):
                with self.subTest(axis=axis, rotation=rotation):
                    self.automatic(states.translate_palette_entry(name, values, rotation=rotation), "vanilla_pillar",
                                   name, {"axis": odd_axis if rotation in (90, 270) else axis})
                    self.assertEqual(values, {"deprecated": 0, "pillar_axis": axis})
        for values in ({"pillar_axis": "x"}, {"deprecated": 1, "pillar_axis": "x"},
                       {"deprecated": False, "pillar_axis": "x"}, {"deprecated": 0, "pillar_axis": "u"},
                       {"deprecated": 0, "pillar_axis": "x", "extra": 0}):
            with self.subTest(values=values):
                self.manual(states.translate_palette_entry(name, values), "vanilla_pillar",
                            f"{name}: expected deprecated=0 and pillar_axis=x/y/z only")

    def test_facing_and_positions_rotate_clockwise_in_same_rectangular_frame(self):
        name = "minecraft:carved_pumpkin"
        key = "minecraft:cardinal_direction"
        size = (6, 4, 3)
        position = (4, 2, 0)
        north_neighbor = (4, 2, 1)  # Its carving faces toward position.
        cases = ((0, size, position, north_neighbor, "north"),
                 (90, (3, 4, 6), (2, 2, 4), (1, 2, 4), "east"),
                 (180, size, (1, 2, 2), (1, 2, 1), "south"),
                 (270, (3, 4, 6), (0, 2, 1), (1, 2, 1), "west"))
        for angle, bounds, pos, neighbor, facing in cases:
            with self.subTest(angle=angle):
                self.assertEqual(states.rotate_size(size, angle), bounds)
                self.assertEqual(states.rotate_position(position, size, angle), pos)
                self.assertEqual(states.rotate_position(north_neighbor, size, angle), neighbor)
                self.automatic(states.translate_palette_entry(name, {key: "north"}, rotation=angle),
                               "vanilla_facing", name, {"facing": facing})

        bounds, pos, facing = size, position, "north"
        for expected in ("east", "south", "west", "north"):
            pos = states.rotate_position(pos, bounds, 90)
            bounds = states.rotate_size(bounds, 90)
            result = states.translate_palette_entry(name, {key: facing}, rotation=90)
            self.automatic(result, "vanilla_facing", name, {"facing": expected})
            facing = result.state.properties["facing"]
        self.assertEqual((bounds, pos, facing), (size, position, "north"))

        for values in ({}, {"direction": 0}, {key: "up"}, {key: 0}, {key: "north", "extra": 0}):
            with self.subTest(values=values):
                self.manual(states.translate_palette_entry(name, values), "vanilla_facing",
                            f"{name}: expected only minecraft:cardinal_direction=north/east/south/west")

    def test_custom_mapping_uses_only_resolved_pack_visible_proof(self):
        calls = []
        cube, pillar, stair = (f"example:{name}" for name in ("tile", "column", "step"))
        target_cube, target_pillar = "port:tile", "port:column"
        dependencies = {cube: states.CustomBlockDependency(target_cube, "cube"),
                        pillar: states.CustomBlockDependency(target_pillar, "pillar"),
                        stair: states.CustomBlockDependency("port:step", "stairs"),
                        "example:bad_target": states.CustomBlockDependency("minecraft:stone", "cube")}

        def resolve(name):
            calls.append(name)
            return dependencies.get(name)

        self.automatic(states.translate_palette_entry(cube, {}, rotation=90, resolve_custom=resolve),
                       "custom_cube", target_cube, {})
        for face, expected in (("east", "z"), ("west", "z"), ("north", "x"), ("south", "x"),
                               ("up", "y"), ("down", "y")):
            with self.subTest(face=face):
                self.automatic(states.translate_palette_entry(pillar, {"minecraft:block_face": face}, rotation=90,
                                                              resolve_custom=resolve),
                               "custom_pillar", target_pillar, {"axis": expected})
        self.manual(states.translate_palette_entry(cube, {"example:painted": 0}, resolve_custom=resolve),
                    "custom_cube", f"{cube}: expected no states")
        for values in ({}, {"minecraft:block_face": "side"}, {"minecraft:block_face": "up", "extra": 0}):
            self.manual(states.translate_palette_entry(pillar, values, resolve_custom=resolve),
                        "custom_pillar", f"{pillar}: expected only minecraft:block_face=east/west/up/down/north/south")
        self.manual(states.translate_palette_entry(stair, {}, resolve_custom=resolve), None,
                    f"{stair}: incompatible converted block family 'stairs'")
        self.manual(states.translate_palette_entry("example:bad_target", {}, resolve_custom=resolve), None,
                    "example:bad_target: invalid custom Java block identifier 'minecraft:stone'")
        external = "outside:column"
        self.manual(states.translate_palette_entry(external, {}, resolve_custom=resolve), None,
                    f"{external}: no pack-visible converted block dependency")
        self.manual(states.translate_palette_entry(cube, {}), None,
                    f"{cube}: no pack-visible converted block dependency")
        self.assertEqual(calls, [cube, *([pillar] * 6), cube, *([pillar] * 3), stair, "example:bad_target", external])

    def test_invalid_rotation_geometry_and_palette_inputs_are_rejected(self):
        for angle in (-90, 45, 360, 90.0, False):
            with self.subTest(angle=angle):
                for rotate in (lambda: states.rotate_size((2, 3, 4), angle),
                               lambda: states.rotate_position((0, 0, 0), (2, 3, 4), angle),
                               lambda: states.translate_palette_entry("minecraft:air", {}, rotation=angle)):
                    with self.assertRaisesRegex(ValueError, "^rotation must be 0, 90, 180, or 270 degrees$"):
                        rotate()
        for size in ((2, 0, 3), (2, 3), (2, 3, True)):
            with self.subTest(size=size):
                with self.assertRaisesRegex(ValueError, "^size must contain three positive integers$"):
                    states.rotate_size(size, 90)
        size = (2, 3, 4)
        for pos in ((-1, 0, 0), (0, 3, 0), (0, 0, 4), (False, 0, 0), (0, 0)):
            with self.subTest(pos=pos):
                with self.assertRaisesRegex(ValueError, "^position must contain three in-bounds integers$"):
                    states.rotate_position(pos, size, 90)
        self.manual(states.translate_palette_entry("unqualified", {}), None,
                    "invalid Bedrock block identifier 'unqualified'")
        self.manual(states.translate_palette_entry("minecraft:air", []), None,
                    "minecraft:air: states must be a mapping")
