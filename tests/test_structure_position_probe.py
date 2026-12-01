import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from tests import structure_position_probe as probe
from tests.fixtures import _zip


class StructurePositionProbeTests(unittest.TestCase):
    @staticmethod
    def convert(source, output):
        return subprocess.run([sys.executable, "-B", "-m", "bedrock_port", "convert", str(source), str(output)],
                              capture_output=True, text=True, encoding="utf-8")

    @staticmethod
    def snapshot(root):
        return {p.relative_to(root): (p.read_bytes(), p.stat().st_mtime_ns) if p.is_file() else None
                for p in root.rglob("*")}

    def test_malformed_position_refresh_does_not_mutate_any_output(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source, project, fresh = root / "position.mcaddon", root / "java", root / "fresh"
            probe.build(source)
            result = self.convert(source, project)
            self.assertEqual((result.returncode, result.stderr), (0, ""))
            self.assertEqual(json.loads(result.stdout)["counts"], {"planned": 4, "emitted": 4, "unsupported": 0})
            template = "structures/position_lab/layout.mcstructure"
            with ZipFile(source) as archive:
                files = {name: archive.read(name) for name in archive.namelist() if not name.endswith("/")}
            old = b"\x0a\x01\x005\x0a\x11\x00block_entity_data"
            self.assertEqual(files[template].count(old), 1)
            files[template] = files[template].replace(old, old.replace(b"5", b"6"), 1)
            _zip(files, source)
            malformed = source.read_bytes()
            manual = project / "src/main/resources/keep.txt"
            manual.parent.mkdir(parents=True, exist_ok=True)
            manual.write_text("manual content\n", encoding="utf-8")
            before = self.snapshot(project)
            self.assertIn(Path(".bedrock-port-generated.json"), before)
            self.assertTrue(any(path.name == "-place.json" for path in before))
            self.assertTrue(any(path.name == "layout.nbt" for path in before))

            result = self.convert(source, project)
            with self.subTest("existing project"):
                self.assertEqual(self.snapshot(project), before)
            with self.subTest("explicit error"):
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (1, "", f"error: malformed block position data in {template}: "
                                         "invalid block_position_data index; output was not changed\n"))
            self.assertEqual(source.read_bytes(), malformed)

            result = self.convert(source, fresh)
            self.assertEqual((result.returncode, result.stderr), (0, ""))
            report = json.loads(result.stdout)
            self.assertEqual(result.stdout, json.dumps(report, indent=2, sort_keys=True) + "\n")
            self.assertEqual(report["counts"], {"planned": 3, "emitted": 3, "unsupported": 1})
            row, = [entry for entry in report["inventory"]["entries"] if entry["type"] == "structure"]
            self.assertEqual((row["reason"], row["data"]["block_position_data"]),
                             ("invalid block_position_data index", "malformed"))
            self.assertFalse(list(fresh.rglob("layout.nbt")))
            self.assertEqual(source.read_bytes(), malformed)

    def test_deliberate_removal_and_valid_unsupported_content_still_clean_stale_output(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source, project = root / "position.mcaddon", root / "java"
            probe.build(source)
            valid = source.read_bytes()
            manual = project / "src/main/resources/keep.txt"
            template = "structures/position_lab/layout.mcstructure"
            with ZipFile(source) as archive:
                files = {name: archive.read(name) for name in archive.namelist() if not name.endswith("/")}
            for unsupported in (False, True):
                with self.subTest(unsupported=unsupported):
                    source.write_bytes(valid)
                    generated = self.convert(source, project)
                    self.assertEqual((generated.returncode, generated.stderr), (0, ""))
                    manual.parent.mkdir(parents=True, exist_ok=True)
                    manual.write_bytes(b"manual")
                    self.assertTrue(list(project.rglob("layout.nbt")))
                    edited = dict(files)
                    if unsupported:
                        record = b"\x08\x02\x00id\x0c\x00EnchantTable"
                        self.assertEqual(edited[template].count(record), 1)
                        edited[template] = edited[template].replace(record, b"\x08\x02\x00id\x04\x00Sign", 1)
                    else:
                        del edited[template]
                    _zip(edited, source)
                    before = source.read_bytes()
                    result = self.convert(source, project)
                    self.assertEqual((result.returncode, result.stderr), (0, ""))
                    report = json.loads(result.stdout)
                    self.assertEqual(result.stdout, json.dumps(report, indent=2, sort_keys=True) + "\n")
                    self.assertEqual(report["counts"], {"planned": 3, "emitted": 3, "unsupported": int(unsupported)})
                    self.assertFalse(list(project.rglob("layout.nbt")))
                    self.assertFalse(list(project.rglob("-place.json")))
                    ledger = json.loads((project / ".bedrock-port-generated.json").read_bytes())["files"]
                    self.assertFalse(any(name.endswith(("layout.nbt", "-place.json")) for name in ledger))
                    self.assertEqual(manual.read_bytes(), b"manual")
                    self.assertEqual(source.read_bytes(), before)

    def test_fixture_converts_and_overlay_keeps_production_untouched(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source, project, overlay = root / "position.mcaddon", root / "java", root / "oracle"
            probe.build(source)
            original = source.read_bytes()
            with self.assertRaises(FileExistsError):
                probe.build(source)
            result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", "convert", str(source),
                                     str(project), "--rotation", "90"], capture_output=True, text=True, encoding="utf-8")
            self.assertEqual((result.returncode, result.stderr), (0, ""), result.stderr)
            report = json.loads(result.stdout)
            self.assertEqual(result.stdout, json.dumps(report, indent=2, sort_keys=True) + "\n")
            self.assertEqual(report["counts"], {"planned": 4, "emitted": 4, "unsupported": 0})
            before = {p.relative_to(project): p.read_bytes() for p in project.rglob("*") if p.is_file()}
            probe.prepare(project, overlay, 90)
            self.assertEqual(source.read_bytes(), original)
            self.assertEqual({p.relative_to(project): p.read_bytes() for p in project.rglob("*") if p.is_file()}, before)
            metadata = json.loads((overlay / "resources/fabric.mod.json").read_bytes())
            self.assertIn("bedrockport.oracle.StructurePositionOracle", metadata["entrypoints"]["main"])
            java = overlay / "java/bedrockport/oracle/StructurePositionOracle.java"
            self.assertIn("boolean turned = 90 == 90;", java.read_text(encoding="utf-8"))
            for name in ("layout", "predicates"):
                path = overlay / f"resources/data/bedrock_port_gametest/test_instance/position_oracle/{name}.json"
                self.assertEqual(json.loads(path.read_bytes())["function"], f"bedrock_port_gametest:position_oracle/{name}")

    def test_report_checker_rejects_missing_and_failed_native_cases(self):
        with TemporaryDirectory() as temp:
            project = Path(temp)
            report = project / "build/test-results/gameTest/results.xml"
            report.parent.mkdir(parents=True)
            report.write_text('<testsuite><testcase name="unrelated"/></testsuite>', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "expected exactly the three named position GameTests"):
                probe.check(project)
            report.write_text("<testsuite>" + "".join(f'<testcase name="{name}"><failure/></testcase>'
                                                      for name in probe._CASES) + "</testsuite>", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "GameTest did not pass"):
                probe.check(project)
