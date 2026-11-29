import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from bedrock_port.__main__ import main
from bedrock_port.planner import Entry, Plan
from bedrock_port.structure_codec import JavaState, encode_java_structure
from tests.structure_fixture import build
from tests.structure_oracle import overlay


_MAIN = "src/generated/main/resources/data"
_TEST = "src/generated/gametest"
_INSTANCES = f"{_TEST}/resources/data/bedrock_port_gametest/test_instance"


def _structure(identifier, size=(3, 2, 4)):
    return Entry("structure", identifier, f"{identifier}.mcstructure", "fixture",
                 data={"size": list(size), "rotation": 0, "fidelity": "not_verified", "worldgen": "out_of_scope"},
                 structure_nbt=encode_java_structure(size, [JavaState("minecraft:stone")], [((0, 0, 0), 0)]))


class StructureOutputTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.input = Path(scratch.name, "input")
        self.input.mkdir()
        self.output = Path(scratch.name, "output")

    def convert_from(self, source, rotation=0):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = main(["convert", str(source), str(self.output), "--rotation", str(rotation)])
        return code, stdout.getvalue(), stderr.getvalue()

    def convert(self, *entries):
        with patch("bedrock_port.__main__.plan_addon", return_value=Plan((), entries, {})):
            return self.convert_from(self.input)

    def snapshot(self):
        return {file.relative_to(self.output).as_posix(): file.read_bytes()
                for file in self.output.rglob("*") if file.is_file()}

    def test_mixed_batch_emits_native_templates_and_separate_placement_checks(self):
        small = _structure("structure_lab:nested/stone_sample")
        large = _structure("structure_lab:oversized", (17, 1, 1))
        deep = _structure("structure_lab:" + "/".join(["n"] * 24))
        invalid = Entry("structure", "structure_lab:bad", "bad.mcstructure", "fixture", reason="truncated NBT")
        item = Entry("item", "structure_lab:chip", "chip.json", "fixture",
                     data={"names": {}, "stack_size": 64}, texture_bytes=b"fixture png")
        code, stdout, stderr = self.convert(small, large, invalid, item, deep)
        self.assertEqual((code, stderr), (0, ""))
        report = json.loads(stdout)
        self.assertEqual(report["counts"], {"planned": 4, "emitted": 4, "unsupported": 1})
        self.assertEqual(report["inventory"]["compatibility_totals"],
                         {"automatic": 4, "manual": 0, "unsupported": 1})
        self.assertEqual(report["inventory"]["entries"][2], invalid.report())
        emitted = {row["id"]: row for row in report["emitted"]}
        self.assertEqual(emitted[small.id]["placement_validation"], {
            "status": "not_run", "game_test": "bedrock_port_gametest:structure/structure_lab/nested/stone_sample/-place"})
        self.assertEqual(emitted[large.id]["placement_validation"], {
            "status": "not_tested", "reason": "Template exceeds the 16-block-per-axis placement test limit"})
        self.assertEqual(emitted[deep.id]["placement_validation"], {
            "status": "not_tested", "reason": "Template path exceeds generated GameTest resource limits"})
        for entry in report["inventory"]["entries"][:2]:
            self.assertEqual(entry["data"]["worldgen"], "out_of_scope")
            self.assertEqual(entry["data"]["fidelity"], "not_verified")
        self.assertEqual(emitted[item.id], {"type": "item", "id": item.id})
        files = self.snapshot()
        self.assertEqual({path: nbt for path, nbt in files.items() if path.endswith(".nbt") and path.startswith(_MAIN)}, {
            f"{_MAIN}/structure_lab/structure/nested/stone_sample.nbt": small.structure_nbt,
            f"{_MAIN}/structure_lab/structure/oversized.nbt": large.structure_nbt,
            f"{_MAIN}/structure_lab/structure/{deep.id.split(':', 1)[1]}.nbt": deep.structure_nbt,
        })
        instances = {path for path in files if path.startswith(f"{_INSTANCES}/structure/")}
        self.assertEqual(instances, {f"{_INSTANCES}/structure/structure_lab/nested/stone_sample/-place.json"})
        self.assertEqual(self.convert(small, large, invalid, item, deep), (0, stdout, ""))
        self.assertEqual(self.snapshot(), files)

    def test_original_fixture_emits_only_valid_source_templates_and_accepts_oracle_overlay(self):
        source = build(self.input)
        for rotation in (0, 90):
            with self.subTest(rotation=rotation):
                code, stdout, stderr = self.convert_from(source, rotation)
                self.assertEqual((code, stderr), (0, ""))
                report = json.loads(stdout)
                self.assertEqual(report["counts"], {"planned": 2, "emitted": 2, "unsupported": 2},
                                 report["inventory"]["entries"])
                self.assertEqual(report["inventory"]["compatibility_totals"],
                                 {"automatic": 2, "manual": 1, "unsupported": 1})
                files = self.snapshot()
                self.assertEqual({path for path in files if path.startswith(f"{_MAIN}/structure_lab/structure/")}, {
                    f"{_MAIN}/structure_lab/structure/axis_sample.nbt",
                    f"{_MAIN}/structure_lab/structure/nested/stone_sample.nbt",
                })
                oracle = source.parent / f"oracle-{rotation}"
                overlay(self.output, oracle, rotation)
                self.assertEqual(self.snapshot(), files)
                metadata = json.loads((oracle / "resources/fabric.mod.json").read_bytes())
                self.assertEqual(metadata["environment"], "server")
                self.assertIn("bedrockport.oracle.StructureOracle", metadata["entrypoints"]["main"])
                instances = oracle / "resources/data/bedrock_port_gametest/test_instance/oracle"
                self.assertEqual({path.relative_to(instances).as_posix() for path in instances.rglob("*.json")},
                                 {"axis_sample.json", "nested/stone_sample.json"})

    def test_nested_path_does_not_collide_with_another_game_test_file(self):
        entries = (_structure("structure_lab:room"), _structure("structure_lab:room.json/deeper"))
        code, stdout, stderr = self.convert(*entries)
        self.assertEqual((code, stderr), (0, ""))
        self.assertEqual(json.loads(stdout)["counts"], {"planned": 2, "emitted": 2, "unsupported": 0})
        files = self.snapshot()
        for path in ("room", "room.json/deeper"):
            self.assertIn(f"{_INSTANCES}/structure/structure_lab/{path}/-place.json", files)
            self.assertIn(f"{_MAIN}/structure_lab/structure/{path}.nbt", files)

    def test_regeneration_removes_stale_templates_and_test_assets_not_manual_files(self):
        entry = _structure("structure_lab:nested/stone_sample")
        code, _, stderr = self.convert(entry)
        self.assertEqual((code, stderr), (0, ""))
        manual = "src/main/resources/data/structure_lab/structure/nested/stone_sample.nbt"
        (self.output / manual).parent.mkdir(parents=True)
        (self.output / manual).write_bytes(b"manual")
        code, stdout, stderr = self.convert()
        self.assertEqual((code, stderr), (0, ""))
        self.assertEqual(json.loads(stdout)["counts"], {"planned": 0, "emitted": 0, "unsupported": 0})
        files = self.snapshot()
        self.assertEqual({path: data for path, data in files.items() if path.endswith(".nbt")}, {manual: b"manual"})
        self.assertFalse(any(path.startswith(f"{_INSTANCES}/structure/") or path.endswith("StructureGameTests.java")
                             for path in files))

    def test_invalid_structure_path_does_not_change_project(self):
        code, _, stderr = self.convert(_structure("structure_lab:keep"))
        self.assertEqual((code, stderr), (0, ""))
        files = self.snapshot()
        for identifier in ("structure_lab:../escape", "structure_lab:nested//sample", "structure_lab:nested/con/item",
                           "structure_lab:nested/leaf./item", "minecraft:reserved"):
            with self.subTest(identifier=identifier):
                self.assertEqual(self.convert(_structure(identifier)),
                                 (1, "", f"error: invalid generated structure identifier: {identifier!r}\n"))
                self.assertEqual(self.snapshot(), files)
