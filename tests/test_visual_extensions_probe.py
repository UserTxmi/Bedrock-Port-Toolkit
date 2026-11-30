"""Public checks for the signed-face and two-clock client oracle."""
import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tests.test_graph_probe import cli


MODULE = "tests.visual_extensions_probe"


class VisualExtensionsProbeTests(unittest.TestCase):
    def test_build_writes_original_pack_and_preserves_existing_destination(self):
        with TemporaryDirectory() as directory:
            pack = Path(directory) / "rp"
            self.assertEqual(cli(MODULE, "build", str(pack)), (0, "", ""))
            files = {f.relative_to(pack).as_posix(): f.read_bytes()
                     for f in pack.rglob("*") if f.is_file()}
            self.assertEqual(set(files), {"manifest.json", "models/entity/prism.geo.json",
                                         "animations/prism.animation.json", "textures/entity/prism.png"})
            self.assertTrue(files["textures/entity/prism.png"].startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertEqual(cli(MODULE, "build", str(pack)),
                             (1, "", "visual extensions probe: destination already exists\n"))
            self.assertEqual({f.relative_to(pack).as_posix(): f.read_bytes()
                              for f in pack.rglob("*") if f.is_file()}, files)

    def test_check_requires_two_clocks_on_native_poses_and_signed_uvs_in_frame(self):
        # The middle sample is after the wrap but has an unwrapped lifetime cosine.
        # Age 18 has a larger interpolation weight, and neither endpoint is constant.
        report = {"samples": [
            {"age": 2, "root": [-3.821369, -9.618034, 0], "tip": [-7.821369, -11.618034, 0],
             "tip_axis": [0.8, 0.6, 0]},
            {"age": 11.5, "root": [-3.088356, -6.217987, 0], "tip": [-7.088356, -8.217987, 0],
             "tip_axis": [0.8, 0.6, 0]},
            {"age": 18, "root": [-5.232054, -9.618034, 0], "tip": [-9.232054, -11.618034, 0],
             "tip_axis": [0.8, 0.6, 0]},
        ], "frame": {"before_red": 0, "before_cyan": 0, "red": 250, "cyan": 180,
                      "red_x": 410, "cyan_x": 340, "red_y": 290, "cyan_y": 240}}
        with TemporaryDirectory() as directory:
            path = Path(directory) / "observed.json"
            path.write_text(json.dumps(report), encoding="utf-8")
            self.assertEqual(cli(MODULE, "check", str(path)),
                             (0, "visual extensions probe: two-clock poses and signed UVs verified\n", ""))
            for field, value, message in (
                ("samples", report["samples"][:2], "expected three draw samples"),
                ("age", 8, "unexpected draw sample age"),
                ("root", [-3.088356, -9.782013, 0], "root pose differs at age 11.5"),
                ("root", [2.904537, -6.217987, 0], "root pose differs at age 11.5"),
                ("tip", [-7.088356, -6.217987, 0], "tip pose differs at age 11.5"),
                ("tip_axis", [0.8, -0.6, 0], "tip_axis pose differs at age 11.5"),
                ("before_red", 31, "framebuffer control contains marker pixels"),
                ("cyan", 0, "framebuffer is missing marker pixels"),
                ("red_x", 330, "framebuffer signed U marker order differs"),
                ("red_y", 230, "framebuffer signed V marker order differs"),
                ("red_y", None, "missing or invalid framebuffer evidence"),
            ):
                with self.subTest(field=field, value=value):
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
                                     (1, "", f"visual extensions probe: {message}\n"))
                    self.assertEqual(path.read_bytes(), data)

    def test_run_requires_generated_project_before_creating_evidence(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertEqual(cli(MODULE, "run", str(root / "missing"), str(root / "evidence"),
                                 "--cache", str(root), "--entity", "bedrock_port_generated:preview"),
                             (1, "", "visual extensions probe: generated Fabric project is not ready\n"))
            self.assertEqual(list(root.iterdir()), [])
