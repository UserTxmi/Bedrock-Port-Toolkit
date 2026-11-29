import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile


_REPORT = "build/test-results/gameTest/results.xml"
_JAR = "build/libs/bedrock-port-generated-1.0.0.jar"
_NAMES = ("item/claylab/chip", "block/claylab/tile", "recipe_shaped/claylab/tile_recipe")
_CASES = tuple(f'<testcase name="bedrock_port_gametest:{name}"/>' for name in _NAMES)


class BuildVerificationTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.project = Path(scratch.name)
        self.report = self.project / _REPORT
        self.jar = self.project / _JAR
        self.report.parent.mkdir(parents=True)
        self.jar.parent.mkdir(parents=True)
        self.write_report(*_CASES)
        self.write_jar()

    def write_report(self, *cases, nested=False):
        body = "".join(cases)
        if nested:
            body = body.replace("<testcase ", '<testcase classname="fabric-gametest-api-v1:empty" time="0.003" ')
            xml = ('<?xml version="1.0" encoding="UTF-8" standalone="no"?>'
                   '<testsuite><testsuite time="3.002" timestamp="2026-11-29T01:44:54Z">'
                   f'{body}</testsuite></testsuite>')
        else:
            xml = f'<testsuite tests="{len(cases)}">{body}</testsuite>'
        self.report.write_text(xml, encoding="utf-8")

    def write_jar(self, *extra_names, mod_id="bedrock_port_generated"):
        with zipfile.ZipFile(self.jar, "w") as jar:
            jar.writestr("fabric.mod.json", json.dumps({"id": mod_id}))
            jar.writestr("bedrockport/generated/GeneratedMod.class", b"")
            for name in extra_names:
                jar.writestr(name, b"")

    def verify(self, error=None, *, namespace="claylab"):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "tools.verify_build", str(self.project), namespace],
            cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True,
        )
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (1, "", f"{error}\n") if error else
                         (0, f"{namespace}: verified 3 GameTests and the production JAR.\n", ""))

    def test_valid_report_and_jar_for_each_fixture(self):
        self.verify()
        self.write_report(*(case.replace("claylab", "pixelkiln") for case in reversed(_CASES)))
        self.verify(namespace="pixelkiln")

    def test_nested_fabric_report_passes(self):
        self.write_report(_CASES[1], _CASES[0], _CASES[2], nested=True)
        self.verify()

    def test_missing_or_invalid_report(self):
        self.report.unlink()
        self.verify(f"{_REPORT}: report is missing")
        self.report.write_text("<testsuite>", encoding="utf-8")
        self.verify(f"{_REPORT}: invalid XML")

    def test_report_requires_exact_named_cases(self):
        for nested in (False, True):
            for cases in ((), (*_CASES[:2], _CASES[1]), (*_CASES, '<testcase name="other"/>'),
                          (*_CASES[:2], _CASES[2].replace("claylab", "pixelkiln"))):
                with self.subTest(cases=cases, nested=nested):
                    self.write_report(*cases, nested=nested)
                    self.verify(f"{_REPORT}: expected exactly the item, block, and recipe GameTests for claylab")

    def test_report_requires_each_case_to_pass(self):
        for nested in (False, True):
            for tag in ("failure", "error", "skipped"):
                with self.subTest(tag=tag, nested=nested):
                    failed = _CASES[2].replace("/>", f"><{tag}/></testcase>")
                    self.write_report(*_CASES[:2], failed, nested=nested)
                    self.verify(f"{_REPORT}: bedrock_port_gametest:{_NAMES[2]} did not pass")

    def test_missing_or_invalid_production_jar(self):
        self.jar.unlink()
        self.verify(f"{_JAR}: production JAR is missing")
        self.jar.write_bytes(b"not a ZIP file")
        self.verify(f"{_JAR}: invalid JAR")

    def test_production_jar_excludes_gametest_content(self):
        for name in ("bedrockport/gametest/GeneratedGameTests.class",
                     "data/bedrock_port_gametest/test_instance/item/claylab/chip.json"):
            with self.subTest(name=name):
                self.write_jar(name)
                self.verify(f"{_JAR}: contains GameTest entry {name}")
        self.write_jar(mod_id="bedrock_port_gametest")
        self.verify(f"{_JAR}: does not contain the production mod")
