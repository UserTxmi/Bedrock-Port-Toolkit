import json
import math
import unittest

from bedrock_port.geometry import parse_geometry


def _document(bones, **description):
    return {
        "format_version": "1.12.0",
        "minecraft:geometry": [{
            "description": {"identifier": "geometry.orrery", "texture_width": 64,
                            "texture_height": 48, **description},
            "bones": bones,
        }],
    }


def _cube(**fields):
    return {"origin": [2, 5, -4], "size": [3, 2, 5], "uv": [48, 41], **fields}


def _place(point, part):
    """Apply the consumer's native X-then-Y-then-Z rotations and offset."""
    x, y, z = point
    for axis, degrees in enumerate(part["rotation"]):
        a = math.radians(degrees)
        c, s = math.cos(a), math.sin(a)
        if axis == 0:
            y, z = c * y - s * z, s * y + c * z
        elif axis == 1:
            x, z = c * x + s * z, -s * x + c * z
        else:
            x, y = c * x - s * y, s * x + c * y
    return tuple(v + offset for v, offset in zip((x, y, z), part["pivot"]))


class GeometryTests(unittest.TestCase):
    def test_hierarchy_and_rotated_cube_reconstruct_reference_pivots_and_corners(self):
        model = parse_geometry(_document([
            {"name": "gimbal", "parent": "axle", "pivot": [3, 4, -1],
             "rotation": [90, 90, 0], "cubes": [_cube(pivot=[2, 6, 0], rotation=[0, 0, -90])]},
            {"name": "axle", "pivot": [1, 2, 3], "rotation": [0, 0, 90]},
        ]))["geometry.orrery"]
        axle, gimbal = model["bones"]
        self.assertEqual((axle["name"], axle["parent"], gimbal["name"], gimbal["parent"]),
                         ("axle", None, "gimbal", "axle"))
        self.assertEqual(axle["cubes"], [])
        self.assertEqual(axle["pivot"], [-1, -2, 3])
        self.assertEqual(gimbal["pivot"], [-2, -2, -4])
        cube = gimbal["cubes"][0]
        self.assertEqual(cube["pivot"], [1, -2, 1])
        self.assertEqual(cube["size"], [3, 2, 5])
        for point, expected in (
            # Reference in source space: shift by cube pivot, Rz(-90), move to
            # gimbal pivot, Rx(90) then Ry(90), move to axle pivot, Rz(90).
            # Finally read the resulting source coordinates as (-x, -y, z).
            ((0, 0, 0), (0, -6, 0)),
            (cube["origin"], (4, -3, -1)),
            (tuple(o + s for o, s in zip(cube["origin"], cube["size"])), (-1, -6, 1)),
        ):
            with self.subTest(point=point):
                placed = _place(_place(_place(point, cube), gimbal), axle)
                for actual, target in zip(placed, expected):
                    self.assertAlmostEqual(actual, target)

    def test_box_atlas_boundary_and_mirror_override(self):
        model = parse_geometry(_document([
            {"name": "frame", "mirror": True, "cubes": [_cube(inflate=0.25), _cube(mirror=False)]},
        ]))["geometry.orrery"]
        first, second = model["bones"][0]["cubes"]
        self.assertEqual((model["texture_width"], model["texture_height"]), (64, 48))
        self.assertEqual((first["uv"], first["mirror"], first["inflate"]), ([48, 41], True, 0.25))
        self.assertEqual((second["uv"], second["mirror"], second["inflate"]), ([48, 41], False, 0))
        # Asymmetric 3×2×5 box, hand-laid atlas: the cap row at v=41..46
        # ends at u=59; the side row at v=46..48 ends at u=64.
        u, v = first["uv"]
        self.assertEqual((u + 11, v + 5, u + 16, v + 7), (59, 46, 64, 48))
        for uv in ([49, 41], [48, 42], [-1, 0]):
            with self.subTest(uv=uv), self.assertRaisesRegex(ValueError, r"cube.*\.uv"):
                parse_geometry(_document([{"name": "frame", "cubes": [_cube(uv=uv)]}]))

    def test_preserves_plain_cuboid_and_geometry_ids_as_json(self):
        document = _document([{"name": "frame", "cubes": [_cube()]}],
                             visible_bounds_width=5, visible_bounds_height=3,
                             visible_bounds_offset=[1, 2, 3])
        document["format_version"] = "1.16.0"
        document["minecraft:geometry"] += _document([], identifier="geometry.dial")["minecraft:geometry"]
        output = parse_geometry(document)
        self.assertEqual(json.loads(json.dumps(output, allow_nan=False)), output)
        self.assertEqual(list(output), ["geometry.orrery", "geometry.dial"])
        self.assertEqual(output["geometry.dial"]["bones"], [])
        model = output["geometry.orrery"]
        self.assertEqual((model["visible_bounds_width"], model["visible_bounds_height"],
                          model["visible_bounds_offset"]), (5, 3, [-1, -2, 3]))
        self.assertEqual(model["bones"], [{
            "name": "frame", "parent": None, "pivot": [0, 0, 0], "rotation": [0, 0, 0],
            "cubes": [{"origin": [-5, -7, -4], "size": [3, 2, 5], "uv": [48, 41],
                       "pivot": [0, 0, 0], "rotation": [0, 0, 0], "mirror": False, "inflate": 0}],
        }])

    def test_rejects_unresolved_or_cyclic_hierarchy_and_duplicates(self):
        cases = (
            ([{"name": "a", "parent": "missing"}], r"parent.*missing"),
            ([{"name": "a", "parent": "b"}, {"name": "b", "parent": "a"}], "cycle"),
            ([{"name": "a"}, {"name": "a"}], "duplicate bone"),
        )
        for bones, diagnostic in cases:
            with self.subTest(bones=bones), self.assertRaisesRegex(ValueError, diagnostic):
                parse_geometry(_document(bones))
        document = _document([])
        document["minecraft:geometry"] *= 2
        with self.assertRaisesRegex(ValueError, "duplicate geometry"):
            parse_geometry(document)

    def test_rejects_unknown_fields_and_unsupported_values(self):
        cases = (
            ({"scale": [1, 2, 1]}, r"bone.*scale"),
            ({"poly_mesh": {}}, r"bone.*poly_mesh"),
            ({"pivot": [1, True, 3]}, r"bone.*pivot"),
            ({"rotation": [0, math.inf, 0]}, r"bone.*rotation"),
            ({"mirror": 1}, r"bone.*mirror"),
            ({"cubes": [_cube(uv={"north": {"uv": [0, 0]}})]}, r"cube.*uv"),
            ({"cubes": [_cube(size=[-1, 2, 5])]}, r"cube.*size"),
            ({"cubes": [_cube(origin=[10**400, 0, 0])]}, r"cube.*origin"),
            ({"cubes": [_cube(inflate=-2)]}, r"cube.*inflate"),
            ({"cubes": [_cube(rotation=[0, 1, 0])]}, r"cube.*pivot"),
            ({"cubes": [_cube(scale=[1, 1, 1])]}, r"cube.*scale"),
        )
        for fields, diagnostic in cases:
            with self.subTest(fields=fields), self.assertRaisesRegex(ValueError, diagnostic):
                parse_geometry(_document([{"name": "frame", **fields}]))
        with self.assertRaisesRegex(ValueError, "texture_width"):
            parse_geometry(_document([], texture_width=64.0))
        with self.assertRaisesRegex(ValueError, "format_version"):
            parse_geometry({**_document([]), "format_version": "1.8.0"})
