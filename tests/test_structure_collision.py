import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from bedrock_port.__main__ import main
from tests import structure_position_probe
from tests.structure_fixture import encode_structure
from tests.test_convert import RESOURCES, snapshot as project_snapshot


class StructureCollisionTests(unittest.TestCase):
    def test_manual_structure_nbt_blocks_rotated_refresh_without_writes(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            source = root / "position.mcaddon"
            structure_position_probe.build(source)

            def convert(output, rotation):
                stdout, stderr = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                    code = main(["convert", str(source), str(output), "--rotation", rotation])
                return code, stdout.getvalue(), stderr.getvalue()

            relative = "data/position_lab/structure/layout.nbt"
            for manual in (relative, "data/Position_Lab/Structure/Layout.NBT"):
                with self.subTest(manual=manual):
                    output = root / f"project-{manual == relative}"
                    code, _, stderr = convert(output, "0")
                    self.assertEqual((code, stderr), (0, ""))
                    self.assertTrue((output / RESOURCES / relative).is_file())
                    path = f"src/main/resources/{manual}"
                    (output / path).parent.mkdir(parents=True)
                    (output / path).write_bytes(b"handwritten")
                    before = project_snapshot(output)

                    result = convert(output, "90")
                    self.assertEqual(project_snapshot(output), before)
                    self.assertEqual(result, (1, "", f"error: conflicting generated resource: {path!r}\n"))

    def test_authored_templates_with_conflicting_flat_test_paths_convert_and_regenerate(self):
        with tempfile.TemporaryDirectory() as scratch:
            source, output = Path(scratch, "input"), Path(scratch, "output")
            source.mkdir()
            (source / "manifest.json").write_text(json.dumps({
                "format_version": 2,
                "header": {"name": "Collision Lab", "description": "Authored test templates",
                           "uuid": "71be90e4-b9ce-48fe-b7f3-3d9853185b99", "version": [1, 0, 0],
                           "min_engine_version": [1, 21, 80]},
                "modules": [{"type": "data", "uuid": "0221687a-fdd1-4520-8d82-ad67ac45be63",
                             "version": [1, 0, 0]}],
            }), encoding="utf-8")
            templates = (("feature", (1, 1, 1), (0, 0, 0)),
                         ("feature.json/inside", (2, 1, 1), (1, 0, 0)))
            for name, size, cell in templates:
                template = source / f"structures/lab/{name}.mcstructure"
                template.parent.mkdir(parents=True, exist_ok=True)
                template.write_bytes(encode_structure(size, [("minecraft:stone", {})], {cell: 0}))

            def convert():
                stdout, stderr = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                    code = main(["convert", str(source), str(output)])
                return code, stdout.getvalue(), stderr.getvalue()

            def snapshot():
                return {path.relative_to(output).as_posix(): path.read_bytes()
                        for path in output.rglob("*") if path.is_file()}

            code, stdout, stderr = convert()
            self.assertEqual((code, stderr), (0, ""))
            report = json.loads(stdout)
            self.assertEqual(report["counts"], {"planned": 2, "emitted": 2, "unsupported": 0})
            self.assertEqual(report["inventory"]["compatibility_totals"],
                             {"automatic": 2, "manual": 0, "unsupported": 0})
            files = snapshot()
            nbt_root = "src/generated/main/resources/data/lab/structure"
            gametest_root = "src/generated/gametest"
            mod_id = "bedrock_port_gametest"
            instances = f"{gametest_root}/resources/data/{mod_id}/test_instance"
            java = f"{gametest_root}/java/bedrockport/gametest/GeneratedGameTests.java"
            for name, size, _ in templates:
                path = f"structure/lab/{name}/-place"
                test_id = f"{mod_id}:{path}"
                self.assertIn({"type": "structure", "id": f"lab:{name}", "placement_validation": {
                    "status": "not_run", "game_test": test_id,
                }}, report["emitted"])
                self.assertTrue(files[f"{nbt_root}/{name}.nbt"].startswith(b"\x1f\x8b"))
                self.assertEqual(json.loads(files[f"{instances}/{path}.json"])["function"], test_id)
                dimensions = ", ".join(map(str, size))
                registration = (f'register("{path}", test -> '
                                f'StructureGameTests.checkPlacement(test, "lab:{name}", {dimensions}));')
                self.assertIn(registration.encode(), files[java])
            test_relative = f"data/{mod_id}/test_instance/structure/lab/feature/-place.json"
            manual = f"src/main/resources/{test_relative}"
            (output / manual).parent.mkdir(parents=True)
            (output / manual).write_bytes(b"handwritten")
            files[manual] = b"handwritten"
            self.assertEqual(convert(), (0, stdout, ""))
            self.assertEqual(snapshot(), files)

            stale_path = f"{instances}/structure/lab/feature/-place.json"
            (source / "structures/lab/feature.mcstructure").unlink()
            (output / stale_path).write_bytes(b"modified stale GameTest")
            modified = snapshot()
            self.assertEqual(convert(), (1, "", f"error: generated file changed: {stale_path!r}\n"))
            self.assertEqual(snapshot(), modified)

            (output / stale_path).write_bytes(files[stale_path])
            code, stdout, stderr = convert()
            self.assertEqual((code, stderr), (0, ""))
            remaining_report = json.loads(stdout)
            self.assertEqual(remaining_report["counts"], {"planned": 1, "emitted": 1, "unsupported": 0})
            self.assertEqual(remaining_report["emitted"], [row for row in report["emitted"]
                                                           if row["id"] == "lab:feature.json/inside"])
            remaining = snapshot()
            self.assertEqual(files.keys() - remaining.keys(), {stale_path, f"{nbt_root}/feature.nbt"})
            for path in (f"{instances}/structure/lab/feature.json/inside/-place.json",
                         f"{nbt_root}/feature.json/inside.nbt"):
                self.assertEqual(remaining[path], files[path])
