"""Public checks for the original entity client probe (no Minecraft required)."""
import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tests.test_graph_probe import cli


MODULE = "tests.entity_client_probe"


class EntityClientProbeTests(unittest.TestCase):
    def test_build_writes_original_resource_pack_and_rejects_existing_destination(self):
        with TemporaryDirectory() as directory:
            pack = Path(directory) / "rp"
            self.assertEqual(cli(MODULE, "build", str(pack)), (0, "", ""))
            files = {f.relative_to(pack).as_posix(): f.read_bytes()
                     for f in pack.rglob("*") if f.is_file()}
            self.assertEqual(set(files), {"manifest.json", "models/entity/hinge.geo.json",
                                         "animations/hinge.animation.json", "textures/entity/hinge.png"})
            self.assertTrue(files["textures/entity/hinge.png"].startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertEqual(cli(MODULE, "build", str(pack)),
                             (1, "", "entity client probe: destination already exists\n"))
            self.assertEqual({f.relative_to(pack).as_posix(): f.read_bytes()
                              for f in pack.rglob("*") if f.is_file()}, files)

    def test_check_requires_native_draw_samples_and_directional_framebuffer_control(self):
        report = {"samples": [
            {"age": 2, "root": [-1.4, -8.2, 0.3], "tip": [-6.4, -11.2, 2.3], "tip_axis": [0.8, 0.6, 0]},
            {"age": 10, "root": [-3, -9, 1.5], "tip": [-8, -12, 3.5], "tip_axis": [0.8, 0.6, 0]},
            {"age": 18, "root": [-4.6, -9.8, 2.7], "tip": [-9.6, -12.8, 4.7], "tip_axis": [0.8, 0.6, 0]},
        ], "frame": {"before_red": 0, "before_cyan": 0, "red": 250, "cyan": 180,
                      "red_x": 410, "cyan_x": 340}}
        with TemporaryDirectory() as directory:
            path = Path(directory) / "observed.json"
            path.write_text(json.dumps(report), encoding="utf-8")
            self.assertEqual(cli(MODULE, "check", str(path)),
                             (0, "entity client probe: poses and framebuffer verified\n", ""))
            for field, value, message in (
                ("samples", report["samples"][:2], "expected three draw samples"),
                ("age", 8, "unexpected draw sample age"),
                ("tip", [-8, -8, 3.5], "tip pose differs at age 10"),
                ("root", [3, -9, 1.5], "root pose differs at age 10"),
                ("tip_axis", [0.8, -0.6, 0], "tip_axis pose differs at age 10"),
                ("before_red", 31, "framebuffer control contains marker pixels"),
                ("cyan", 0, "framebuffer is missing marker pixels"),
                ("red_x", 330, "framebuffer marker order differs"),
            ):
                with self.subTest(field=field):
                    altered = copy.deepcopy(report)
                    if field == "samples":
                        altered[field] = value
                    elif field in {"age", "root", "tip", "tip_axis"}:
                        altered["samples"][1][field] = value
                    else:
                        altered["frame"][field] = value
                    data = json.dumps(altered).encode()
                    path.write_bytes(data)
                    self.assertEqual(cli(MODULE, "check", str(path)),
                                     (1, "", f"entity client probe: {message}\n"))
                    self.assertEqual(path.read_bytes(), data)

    def test_run_requires_a_generated_project_before_creating_evidence(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertEqual(cli(MODULE, "run", str(root / "missing"), str(root / "evidence"),
                                 "--cache", str(root), "--entity", "hinge_probe:hinge"),
                             (1, "", "entity client probe: generated Fabric project is not ready\n"))
            self.assertEqual(list(root.iterdir()), [])
