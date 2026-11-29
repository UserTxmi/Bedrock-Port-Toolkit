import gzip
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

from tests.structure_fixture import build


_RESOURCES = "src/generated/main/resources"
_REPORT = "build/test-results/gameTest/results.xml"
_JAR = "build/libs/bedrock-port-generated-1.0.0.jar"
_NAMES = (
    "bedrock_port_gametest:structure/structure_lab/axis_sample/-place",
    "bedrock_port_gametest:structure/structure_lab/nested/stone_sample/-place",
    "bedrock_port_gametest:oracle/axis_sample",
    "bedrock_port_gametest:oracle/nested/stone_sample",
)
_TEMPLATES = (
    "data/structure_lab/structure/axis_sample.nbt",
    "data/structure_lab/structure/nested/stone_sample.nbt",
)


class StructureBuildVerificationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        scratch = tempfile.TemporaryDirectory()
        cls.addClassCleanup(scratch.cleanup)
        root = Path(scratch.name)
        source = build(root / "input")
        cls.templates = {}
        for rotation in (0, 90):
            project = root / f"java-{rotation}"
            result = cls.cli("bedrock_port", "convert", source, project, "--rotation", rotation)
            if (result.returncode, result.stderr) != (0, ""):
                raise AssertionError(f"fixture conversion failed: {result.returncode}: {result.stderr}")
            cls.templates[rotation] = {path: (project / _RESOURCES / path).read_bytes() for path in _TEMPLATES}

    @staticmethod
    def cli(module, *args):
        return subprocess.run([sys.executable, "-B", "-m", module, *map(str, args)],
                              cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True)

    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.project = Path(scratch.name)
        self.report = self.project / _REPORT
        self.jar = self.project / _JAR
        self.report.parent.mkdir(parents=True)
        self.jar.parent.mkdir(parents=True)
        self.write_report()
        self.write_templates(self.templates[0])
        self.write_jar()

    def write_report(self, names=_NAMES, *, outcome=None):
        cases = []
        for name in names:
            result = f"<{outcome}/>" if outcome and name == _NAMES[-1] else ""
            cases.append(f'<testcase classname="fabric-gametest-api-v1:empty" name="{name}" time="0.003">'
                         f'{result}</testcase>')
        self.report.write_text(f'<testsuite><testsuite time="3.002">{"".join(cases)}</testsuite></testsuite>',
                               encoding="utf-8")

    def write_templates(self, entries):
        for entry, data in entries.items():
            path = self.project / _RESOURCES / entry
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

    def write_jar(self, paths=_TEMPLATES, *, metadata='{"id":"bedrock_port_generated"}', entries=None):
        if entries is None:
            entries = self.templates[0]
        with ZipFile(self.jar, "w") as jar:
            jar.writestr("fabric.mod.json", metadata)
            jar.writestr("bedrockport/generated/GeneratedMod.class", b"")
            for path in paths:
                jar.writestr(path, entries.get(path, b""))

    def verify(self, error=None):
        def snapshot():
            return {path: path.read_bytes() for path in self.project.rglob("*") if path.is_file()}

        before = snapshot()
        result = self.cli("tools.verify_structure_build", self.project)
        self.assertEqual(snapshot(), before)
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (1, "", f"{error}\n") if error else
                         (0, "structure_lab: verified 4 GameTests and the production JAR.\n", ""))

    def test_exact_passing_fabric_report_and_production_jar(self):
        self.write_report(tuple(reversed(_NAMES)))
        for rotation, entries in self.templates.items():
            with self.subTest(rotation=rotation):
                self.write_templates(entries)
                self.write_jar(entries=entries)
                self.verify()

    def test_requires_each_packaged_template_to_match_the_generated_bytes(self):
        for entry in _TEMPLATES:
            with self.subTest(entry=entry):
                entries = self.templates[0].copy()
                # Same Java NBT, but not the same generated gzip bytes.
                entries[entry] = gzip.compress(gzip.decompress(entries[entry]), mtime=1)
                self.write_jar(entries=entries)
                self.verify(f"{_JAR}: {entry} does not match the generated resource")

    def test_requires_each_generated_template(self):
        for entry in _TEMPLATES:
            with self.subTest(entry=entry):
                self.write_templates(self.templates[0])
                (self.project / _RESOURCES / entry).unlink()
                self.verify(f"{_RESOURCES}/{entry}: generated resource is missing")

    def test_rejects_matching_but_invalid_fixture_payloads(self):
        for entry, other in (_TEMPLATES, _TEMPLATES[::-1]):
            valid = self.templates[0][entry]
            for bad in (b"fixture", valid[:-1], gzip.compress(b"fixture"), self.templates[0][other]):
                with self.subTest(entry=entry, data=bad):
                    entries = dict(self.templates[0], **{entry: bad})
                    self.write_templates(entries)
                    self.write_jar(entries=entries)
                    self.verify(f"{_JAR}: {entry} is not expected Structure Lab Java gzip NBT")

    def test_rejects_templates_from_different_rotations(self):
        entries = {entry: self.templates[rotation][entry] for entry, rotation in zip(_TEMPLATES, (0, 90))}
        self.write_templates(entries)
        self.write_jar(entries=entries)
        self.verify(f"{_JAR}: Structure Lab templates must be from the same rotation")

    def test_rejects_corrupt_jar_and_template_entry(self):
        self.jar.write_bytes(b"not a ZIP file")
        self.verify(f"{_JAR}: invalid JAR")
        self.write_jar()
        payload = self.templates[0][_TEMPLATES[0]]
        archive = self.jar.read_bytes()
        self.assertEqual(archive.count(payload), 1)
        self.jar.write_bytes(archive.replace(payload, bytes([payload[0] ^ 1]) + payload[1:]))
        self.verify(f"{_JAR}: invalid JAR")

    def test_rejects_wrong_or_missing_cases(self):
        for names in ((), _NAMES[:-1], (*_NAMES, "extra"), (*_NAMES[:-1], _NAMES[0]),
                      (*_NAMES[:-1], "bedrock_port_gametest:oracle/stone_sample")):
            with self.subTest(names=names):
                self.write_report(names)
                self.verify(f"{_REPORT}: expected exactly four named Structure Lab GameTests")

    def test_rejects_failing_or_unrun_cases(self):
        for outcome in ("failure", "error", "skipped"):
            with self.subTest(outcome=outcome):
                self.write_report(outcome=outcome)
                self.verify(f"{_REPORT}: {_NAMES[-1]} did not pass")

    def test_requires_a_valid_report(self):
        self.report.unlink()
        self.verify(f"{_REPORT}: report is missing")
        self.report.write_text("<testsuite>", encoding="utf-8")
        self.verify(f"{_REPORT}: invalid XML")

    def test_requires_exact_production_templates(self):
        for paths in (_TEMPLATES[:-1],
                      (*_TEMPLATES, "data/structure_lab/structure/missing_dependency.nbt"),
                      (*_TEMPLATES, "data/structure_lab/structure/malformed.nbt")):
            with self.subTest(paths=paths):
                self.write_jar(paths)
                self.verify(f"{_JAR}: expected exactly the two Structure Lab templates")

    def test_checks_production_mod_and_excludes_game_test_content(self):
        for entry in ("bedrockport/gametest/StructureGameTests.class",
                      "bedrockport/oracle/StructureOracle.class",
                      "data/bedrock_port_gametest/test_instance/oracle/axis_sample.json",
                      "data/bedrock_port_gametest/structure/-placement_arena.nbt"):
            with self.subTest(entry=entry):
                self.write_jar((*_TEMPLATES, entry))
                self.verify(f"{_JAR}: contains GameTest entry {entry}")
        self.write_jar(metadata='{"id":"bedrock_port_gametest"}')
        self.verify(f"{_JAR}: does not contain the production mod")
