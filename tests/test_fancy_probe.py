"""The fancy-trunk variant must exercise the new emitted shape, not the old fixture."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tests.test_graph_probe import cli


class FancyProbeTests(unittest.TestCase):
    def test_fancy_fixture_converts_and_checks_straight_placer_and_soil_intersection(self):
        with TemporaryDirectory() as directory:
            pack = Path(directory) / "input"
            candidate = Path(directory) / "candidate"
            self.assertEqual(cli("tests.fancy_probe", "build", str(pack)), (0, "", ""))
            code, stdout, stderr = cli("bedrock_port", "convert", str(pack), str(candidate))
            self.assertEqual((code, stderr), (0, ""))
            conversion = json.loads(stdout)
            self.assertEqual(conversion["counts"], {"planned": 15, "emitted": 15, "unsupported": 0})
            self.assertEqual(cli("tests.fancy_probe", "source", str(candidate)),
                             (0, "fancy probe: source contract verified\n", ""))

            tree = candidate / "src/generated/main/resources/data/grove_circuit/worldgen/feature/fancy_tree.json"
            trusted = tree.read_bytes()
            for fault, message in (
                ("trunk", "unexpected fancy trunk or crown"),
                ("provider", "unexpected no-write soil provider or soil intersection"),
                ("intersection", "unexpected no-write soil provider or soil intersection"),
            ):
                with self.subTest(fault=fault):
                    altered = json.loads(trusted)
                    child, = altered["features"]
                    if fault == "trunk":
                        child["feature"]["trunk_placer"]["base_height"] = 7
                    elif fault == "provider":
                        child["feature"]["below_trunk_provider"] = {"id": "minecraft:dirt"}
                    else:
                        child["placement"][0]["predicate"]["predicates"][0]["blocks"].append("minecraft:grass_block")
                    data = json.dumps(altered).encode()
                    tree.write_bytes(data)
                    self.assertEqual(cli("tests.fancy_probe", "source", str(candidate)),
                                     (1, "", f"fancy probe: {message}\n"))
                    self.assertEqual(tree.read_bytes(), data)
