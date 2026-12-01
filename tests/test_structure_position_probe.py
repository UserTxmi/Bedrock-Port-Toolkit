import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tests import structure_position_probe as probe


class StructurePositionProbeTests(unittest.TestCase):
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
