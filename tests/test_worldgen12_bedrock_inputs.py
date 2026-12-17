"""Offline checks for the inputs to the Bedrock issue #12 experiment."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tests.worldgen12_bedrock_probe import build, cases


class Bedrock12FixtureTests(unittest.TestCase):
    def test_pack_rules_change_only_y_and_coordinate_order(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            invariants = []
            uuid_set = set()
            for case in cases(16, -32):
                folder = root / case
                result = build(folder, case, 16, -32)
                self.assertEqual(result["expected_marker_xz"], [23, -27])
                self.assertEqual(result["evidence"], "input_only_no_engine_run")
                for relative, digest in result["files_sha256"].items():
                    self.assertEqual(hashlib.sha256((folder / relative).read_bytes()).hexdigest(), digest)
                self.assertEqual(result, build(root / f"{case}_repeat", case, 16, -32))
                manifest = json.loads((folder / "manifest.json").read_bytes())
                uuid_set.update((manifest["header"]["uuid"], manifest["modules"][0]["uuid"]))
                rule = json.loads((folder / "feature_rules/marker_rule.json").read_bytes())
                feature = json.loads((folder / "features/marker.json").read_bytes())
                body = rule["minecraft:feature_rules"]
                self.assertEqual(body["description"]["places_feature"],
                                 feature["minecraft:single_block_feature"]["description"]["identifier"])
                distribution = body["distribution"]
                self.assertEqual(distribution.pop("y"), result["y_expression"])
                self.assertEqual(distribution.pop("coordinate_eval_order"), result["coordinate_eval_order"])
                invariants.append((rule, feature))
            self.assertTrue(all(row == invariants[0] for row in invariants))
            self.assertEqual(len(uuid_set), 2 * len(invariants))
            with self.assertRaises(FileExistsError):
                build(root / "fixed", "fixed", 16, -32)

    def test_rules_set_coordinates_and_keep_discriminating_truth_table(self):
        positive = cases(16, 32)
        negative = cases(16, -32)
        for rows, base in ((positive, 32), (negative, -32)):
            self.assertEqual(rows["raw_xyz"], ("xyz", rows["raw_xzy"][1]))
            self.assertIn("(v.worldx ?? -999) != 23", rows["raw_xyz"][1])
            for term in ("(v.worldz ?? -999) == -999) ? 192", "(v.worldz == 0) ? 208",
                         f"(v.worldz == {base}) ? 224", f"(v.worldz == {base + 5}) ? 229"):
                self.assertIn(term, rows["raw_xyz"][1])
            self.assertEqual(rows["height_xyz"], ("xyz", rows["height_xzy"][1]))
            for key, z in (("height_zero", 0), ("height_base", base), ("height_final", base + 5)):
                self.assertEqual(rows[key], ("xzy", f"query.heightmap(23, {z}) + 96"))
        for base_x, base_z in ((1, 16), (0, 0), (0, 17), (0, 80), (-80, 16)):
            with self.subTest(base_x=base_x, base_z=base_z), self.assertRaises(ValueError):
                cases(base_x, base_z)

    def test_cli_labels_inputs_and_fails_without_overwriting(self):
        with TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "new")
            cmd = [sys.executable, "-B", "-m", "tests.worldgen12_bedrock_probe", "height_xyz", path,
                   "--base-x", "16", "--base-z", "32"]
            first = subprocess.run(cmd, capture_output=True, text=True, check=True)
            self.assertEqual(json.loads(first.stdout)["evidence"], "input_only_no_engine_run")
            again = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(again.returncode, 2)
            self.assertIn("exists", again.stderr)
