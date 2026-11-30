import math
import unittest

from bedrock_port.geometry import parse_geometry
from tests.test_geometry import _cube, _document, _place


def _model(cube, version="1.12.0", **bone):
    document = _document([{"name": "rotor", "cubes": [cube], **bone}])
    return parse_geometry({**document, "format_version": version})["geometry.orrery"]


class GeometryExtensionTests(unittest.TestCase):
    def test_directed_rectangles_and_normals_in_newer_modern_versions(self):
        cube = _cube(size=[3.5, 2, 5], uv={
            "north": {"uv": [10, 17], "uv_size": [-5, 3]},
            "south": {"uv": [13, 22], "uv_size": [6, -4]},
            "west": {"uv": [64, 48], "uv_size": [-8, -5]},
            "east": {"uv": [0, 0], "uv_size": [2, 7]},
            "up": {"uv": [1.5, 2.25], "uv_size": [3.25, 5.5]},
            "down": {"uv": [63, 47], "uv_size": [1, 1]},
        })
        expected = {"north": [10, 17, 5, 20], "south": [13, 22, 19, 18],
                    "east": [64, 48, 56, 43], "west": [0, 0, 2, 7],
                    "up": [1.5, 2.25, 4.75, 7.75], "down": [63, 47, 64, 48]}
        for version in ("1.12.0", "1.16.0", "1.21.0", "1.26.0"):
            with self.subTest(version=version):
                baked = _model(cube, version)["bones"][0]["cubes"][0]
                self.assertEqual(baked, {"origin": [-5.5, -7, -4], "size": [3.5, 2, 5],
                                         "pivot": [0, 0, 0], "rotation": [0, 0, 0], "inflate": 0,
                                         "uv_mode": "faces", "faces": expected})

    def test_plane_only_declared_face_keeps_uv_and_rotates_around_child_pivot(self):
        document = _document([
            {"name": "gimbal", "parent": "axle", "pivot": [3, 4, -1], "rotation": [90, 90, 0],
             "cubes": [_cube(origin=[2, 5, -4], size=[0, 2.5, 5], pivot=[2, 6, 0],
                             rotation=[0, 0, -90], uv={"west": {"uv": [9, 13], "uv_size": [-2, 3]}})]},
            {"name": "axle", "pivot": [1, 2, 3], "rotation": [0, 0, 90]},
        ])
        axle, gimbal = parse_geometry(document)["geometry.orrery"]["bones"]
        cube = gimbal["cubes"][0]
        self.assertEqual((cube["origin"], cube["pivot"], cube["rotation"], cube["size"]),
                         ([0, -1.5, -4], [1, -2, 1], [0, 0, -90], [0, 2.5, 5]))
        self.assertEqual(cube["uv_mode"], "faces")
        self.assertEqual(cube["faces"], {"east": [9, 13, 7, 16]})
        # East quad, with signed U. Source corners on x=2 have
        # (y,z)=(7.5,-4),(5,-4),(5,1),(7.5,1) in outward Java order.
        u0, v0, u1, v1 = cube["faces"]["east"]
        for (uv, point), (exact_uv, exact_position) in zip(
            (((u0, v0), (0, -1.5, -4)), ((u0, v1), (0, 1, -4)),
             ((u1, v1), (0, 1, 1)), ((u1, v0), (0, -1.5, 1))),
            (((9, 13), (4, -6, -1.5)), ((9, 16), (4, -6, 1)),
             ((7, 16), (-1, -6, 1)), ((7, 13), (-1, -6, -1.5))),
        ):
            self.assertEqual(uv, exact_uv)
            placed = _place(_place(_place(point, cube), gimbal), axle)
            for actual, target in zip(placed, exact_position):
                self.assertAlmostEqual(actual, target)

    def test_plane_box_net_stays_native_and_keeps_mirror_override(self):
        first = _model(_cube(size=[3, 2, 0], uv=[58, 46]), mirror=True)["bones"][0]["cubes"][0]
        self.assertEqual(first, {"origin": [-5, -7, -4], "size": [3, 2, 0], "uv": [58, 46],
                                 "pivot": [0, 0, 0], "rotation": [0, 0, 0], "mirror": True, "inflate": 0})
        second = _model(_cube(size=[0, 2, 5], uv=[54, 41], inflate=0.25, mirror=False),
                        mirror=True)["bones"][0]["cubes"][0]
        self.assertEqual((second["origin"], second["uv"], second["inflate"], second["mirror"]),
                         ([-2, -7, -4], [54, 41], 0.25, False))
        with self.assertRaisesRegex(ValueError, r"cube.*\.uv: box UV extends outside"):
            _model(_cube(size=[3, 2, 0], uv=[59, 46]))

    def test_face_mirror_override_and_explicit_zero_width_uv(self):
        uv = {"south": {"uv": [4, 7], "uv_size": [0, -7]}}
        baked = _model(_cube(uv=uv, mirror=False), mirror=True)["bones"][0]["cubes"][0]
        self.assertEqual(baked["faces"], {"south": [4, 7, 4, 0]})
        with self.assertRaisesRegex(ValueError, r"cube.*\.mirror:.*per-face UV"):
            _model(_cube(uv=uv), mirror=True)

    def test_rejects_unrepresentable_faces_versions_and_extents(self):
        face = {"north": {"uv": [4, 7], "uv_size": [5, 3]}}
        cases = (
            (_cube(uv={}), r"\.uv: expected at least one face"),
            (_cube(uv={"top": face["north"]}), r"\.uv: unsupported field 'top'"),
            (_cube(uv={"north": {"uv": [4, 7]}}), r"\.uv\.north\.uv_size: expected an array"),
            (_cube(uv={"north": {**face["north"], "uv_rotation": 90}}), r"\.uv\.north: unsupported field 'uv_rotation'"),
            (_cube(uv={"north": {**face["north"], "material_instance": "other"}}), r"\.uv\.north: unsupported field 'material_instance'"),
            (_cube(uv={"north": {"uv": [4, 7], "uv_size": [-5, 3]}}), r"\.uv\.north: face UV extends outside"),
            (_cube(uv={"north": {"uv": [65, 7], "uv_size": [-5, 3]}}), r"\.uv\.north: face UV extends outside"),
            (_cube(uv={"north": {"uv": [4, 7], "uv_size": [5, 42]}}), r"\.uv\.north: face UV extends outside"),
            (_cube(uv={"north": {"uv": [4, 7], "uv_size": [True, 3]}}), r"\.uv\.north\.uv_size\[0\]: expected a finite number"),
            (_cube(size=[0, 0, 5], uv=face), r"\.size: expected a cuboid or single-axis plane"),
            (_cube(size=[3, 2, 0], inflate=-0.1), r"\.inflate: inflation collapses or inverts"),
            (_cube(size=[3.5, 2, 5]), r"\.size\[0\]: expected a finite integer"),
        )
        for cube, diagnostic in cases:
            with self.subTest(cube=cube), self.assertRaisesRegex(ValueError, diagnostic):
                _model(cube)
        for size in (-1, 2**20 + 1, 10**400, math.nan, math.inf, True):
            with self.subTest(size=size), self.assertRaisesRegex(ValueError, r"\.size\[0\]: expected a finite number"):
                _model(_cube(size=[size, 2, 5], uv=face))
        for version in ("1.8.0", "1.21.20", "1.26.40", "99.0.0"):
            with self.subTest(version=version), self.assertRaisesRegex(ValueError, r"^format_version:"):
                _model(_cube(uv=face), version)
