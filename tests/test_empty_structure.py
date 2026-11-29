import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from bedrock_port.__main__ import main
from tests.structure_fixture import build, encode_structure


class EmptyStructureTests(unittest.TestCase):
    def test_all_omitted_is_manual_but_explicit_air_is_placeable(self):
        with tempfile.TemporaryDirectory() as directory:
            scratch = Path(directory)
            source = scratch / "input"
            structures = source / "structures/structure_lab"
            structures.mkdir(parents=True)
            (source / "manifest.json").write_bytes((build(scratch) / "manifest.json").read_bytes())
            palette = [("minecraft:air", {})]
            (structures / "omitted.mcstructure").write_bytes(encode_structure((1, 1, 1), palette, {}))
            (structures / "air.mcstructure").write_bytes(encode_structure((1, 1, 1), palette, {(0, 0, 0): 0}))

            output = scratch / "project"
            stdout, stderr = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                code = main(["convert", str(source), str(output)])
            self.assertEqual((code, stderr.getvalue()), (0, ""))
            report = json.loads(stdout.getvalue())
            entries = {entry["id"]: entry for entry in report["inventory"]["entries"]}
            omitted = entries["structure_lab:omitted"]
            self.assertEqual((omitted["compatibility"], omitted["status"], omitted.get("reason")),
                             ("manual", "unsupported", "Structure has no placed blocks (all cells are omitted); "
                              "add a block or handle the no-op manually"))
            self.assertEqual(omitted["data"], {"source_size": [1, 1, 1], "size": [1, 1, 1], "rotation": 0,
                                               "dependencies": [], "nbt": "not_encoded",
                                               "fidelity": "not_verified", "worldgen": "out_of_scope"})
            self.assertEqual(report["counts"], {"planned": 1, "emitted": 1, "unsupported": 1})
            self.assertEqual(report["inventory"]["compatibility_totals"],
                             {"automatic": 1, "manual": 1, "unsupported": 0})
            self.assertEqual(report["emitted"], [{"type": "structure", "id": "structure_lab:air",
                                                  "placement_validation": {"status": "not_run", "game_test":
                                                      "bedrock_port_gametest:structure/structure_lab/air/-place"}}])
            templates = output / "src/generated/main/resources/data/structure_lab/structure"
            self.assertEqual({p.name for p in templates.glob("*.nbt")}, {"air.nbt"})
            tests = output / ("src/generated/gametest/resources/data/bedrock_port_gametest/"
                              "test_instance/structure/structure_lab")
            self.assertEqual({p.relative_to(tests).as_posix() for p in tests.rglob("*.json")}, {"air/-place.json"})
