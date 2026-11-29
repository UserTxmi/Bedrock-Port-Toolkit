import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile


PACK_UUID = "00000000-0000-4000-8000-000000000001"
ROOT = Path(__file__).resolve().parents[1]
FAKE_CLI = '''
import json
from pathlib import Path
import sys
import time

assert Path(__file__).resolve() == Path.cwd() / "bedrock_port" / "__main__.py"
assert len(sys.argv) == 4 and sys.argv[1] == "convert"
source, output = map(Path, sys.argv[2:])
assert not output.exists()
assert (source / "manifest.json").is_file()
assert all(path.read_bytes() == path.stem.encode() for path in source.rglob("*.mcstructure"))
report = json.loads(Path("report.json").read_text(encoding="utf-8"))
output.mkdir()
(output / "private.nbt").write_bytes(b"private payload")
time.sleep(report.pop("delay", 0))
if report.pop("fail", False):
    sys.exit(7)
print(report.pop("invalid") if "invalid" in report else json.dumps(report))
'''


def entry(source, kind, compatibility, identifier=None, *, emitted=False, pack_uuid=PACK_UUID):
    return {"source": source, "pack_uuid": pack_uuid, "type": kind, "compatibility": compatibility,
            "id": identifier, "status": "planned" if emitted else "unsupported"}


def report(*entries, **extra):
    emitted = [{"type": row["type"], "id": row["id"]} for row in entries if row["status"] == "planned"]
    return {"inventory": {"entries": entries}, "emitted": emitted, **extra}


class CompareVersionsTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name)
        self.source = self.scratch / "addon"
        structures = self.source / "structures"
        structures.mkdir(parents=True)
        for name in ("room", "missing", "unlisted"):
            (structures / f"{name}.mcstructure").write_bytes(name.encode())
        (self.source / "manifest.json").write_text(json.dumps({
            "format_version": 2,
            "header": {"name": "Original fixture", "uuid": PACK_UUID, "version": [1, 0, 0]},
            "modules": [{"type": "data"}],
        }), encoding="utf-8")
        self.old = self.checkout("old")
        self.new = self.checkout("new")

    def checkout(self, name):
        cwd = self.scratch / name
        package = cwd / "bedrock_port"
        package.mkdir(parents=True)
        (package / "__init__.py").touch()
        (package / "__main__.py").write_text(FAKE_CLI, encoding="utf-8")
        return cwd

    def run_comparison(self, old, new, *, runs=1):
        for cwd, value in ((self.old, old), (self.new, new)):
            (cwd / "report.json").write_text(json.dumps(value), encoding="utf-8")
        arguments = [str(self.source), "--baseline", str(self.old), "--baseline-id", "v0.2.0",
                     "--candidate", str(self.new), "--candidate-id", "candidate-rev", "--runs", str(runs)]
        before = {path: path.read_bytes() for path in self.scratch.rglob("*") if path.is_file()}
        command = [sys.executable, "-B", "-m", "tools.compare_versions", *arguments]
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
        self.assertEqual({path: path.read_bytes() for path in self.scratch.rglob("*") if path.is_file()}, before)
        return result, command

    def test_shared_denominators_include_legacy_missing_and_unlisted_structures(self):
        item = entry("items/test.json", "item", "automatic", "test:item", emitted=True)
        old = report(item, entry("structures/room.mcstructure", "structures", "unsupported"))
        new = report(item, entry("structures/room.mcstructure", "structure", "automatic", "test:room", emitted=True),
                     entry("structures/missing.mcstructure", "structure", "manual", "test:missing", emitted=True))
        result, command = self.run_comparison(old, new)
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(set(data), {"baseline", "candidate", "delta", "invocation", "runs"})
        self.assertEqual(data["invocation"], command)
        self.assertEqual(data["runs"], 1)
        for side, identifier, all_values, structure_values in (
            ("baseline", "v0.2.0", (1, 0, 3, 4, 1), (0, 0, 3, 3, 0)),
            ("candidate", "candidate-rev", (2, 1, 1, 4, 3), (1, 1, 1, 3, 2)),
            ("delta", None, (1, 1, -2, 0, 2), (1, 1, -2, 0, 2)),
        ):
            section = data[side]
            self.assertEqual(section.get("id"), identifier)
            for scope, values in (("all_content", all_values), ("structures", structure_values)):
                metrics = section[scope]
                coverage = "automatic_coverage_percentage_points" if side == "delta" else "automatic_coverage_percent"
                self.assertEqual(set(metrics), {"automatic", "manual", "unsupported", "total", "emitted", coverage})
                self.assertEqual(tuple(metrics[key] for key in ("automatic", "manual", "unsupported", "total", "emitted")), values)
                self.assertAlmostEqual(metrics[coverage], 100 * values[0] / (4 if scope == "all_content" else 3))
        self.assertNotIn("private payload", result.stdout)

    def test_same_display_source_in_nested_and_literal_packs_counts_twice(self):
        nested_uuid = "00000000-0000-4000-8000-000000000002"
        literal_uuid = "00000000-0000-4000-8000-000000000003"
        manifest = json.loads((self.source / "manifest.json").read_text(encoding="utf-8"))
        path = "structures/shared.mcstructure"
        manifest["header"]["uuid"] = nested_uuid
        with ZipFile(self.source / "logic.mcpack", "w") as archive:
            archive.writestr("bp/manifest.json", json.dumps(manifest))
            archive.writestr(f"bp/{path}", b"shared")
        manifest["header"]["uuid"] = literal_uuid
        literal = self.source / "logic.mcpack!bp"
        (literal / path).parent.mkdir(parents=True)
        (literal / path).write_bytes(b"shared")
        (literal / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

        source = f"logic.mcpack!bp/{path}"
        old = report(entry(source, "structures", "unsupported", pack_uuid=nested_uuid))
        new = report(entry(source, "structure", "automatic", "test:nested", emitted=True, pack_uuid=nested_uuid),
                     entry(source, "structure", "manual", "test:literal", emitted=True, pack_uuid=literal_uuid))
        result, _ = self.run_comparison(old, new)
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stderr)
        data = json.loads(result.stdout)
        for scope in ("all_content", "structures"):
            self.assertEqual(data["baseline"][scope], {"automatic": 0, "manual": 0, "unsupported": 5,
                                                       "total": 5, "emitted": 0, "automatic_coverage_percent": 0})
            self.assertEqual(data["candidate"][scope], {"automatic": 1, "manual": 1, "unsupported": 3,
                                                        "total": 5, "emitted": 2, "automatic_coverage_percent": 20})
            self.assertEqual(data["delta"][scope], {"automatic": 1, "manual": 1, "unsupported": -2,
                                                    "total": 0, "emitted": 2,
                                                    "automatic_coverage_percentage_points": 20})

    def test_empty_structure_denominator_is_undefined(self):
        for path in (self.source / "structures").iterdir():
            path.rename(self.source / path.name)
        item = entry("items/test.json", "item", "manual", "test:item", emitted=True)
        result, _ = self.run_comparison(report(item), report(item))
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stderr)
        data = json.loads(result.stdout)
        for side in ("baseline", "candidate", "delta"):
            coverage = "automatic_coverage_percentage_points" if side == "delta" else "automatic_coverage_percent"
            self.assertEqual(data[side]["structures"], {"automatic": 0, "manual": 0, "unsupported": 0,
                                                       "total": 0, "emitted": 0, coverage: None})

    def test_times_actual_convert_runs_and_reports_candidate_minus_baseline(self):
        result, _ = self.run_comparison(report(delay=0.15), report(delay=0.25), runs=3)
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["runs"], 3)
        self.assertGreaterEqual(data["baseline"]["median_conversion_seconds"], 0.15)
        self.assertGreaterEqual(data["candidate"]["median_conversion_seconds"], 0.25)
        self.assertAlmostEqual(data["delta"]["median_conversion_seconds"],
                               data["candidate"]["median_conversion_seconds"] - data["baseline"]["median_conversion_seconds"])

    def test_rejects_cli_redirected_outside_candidate_checkout(self):
        other = self.checkout("other") / "bedrock_port"
        (other / "__main__.py").write_text(f"print({json.dumps(report())!r})\n", encoding="utf-8")
        (self.new / "bedrock_port" / "__init__.py").write_text(f"__path__ = [{str(other)!r}]\n", encoding="utf-8")
        result, _ = self.run_comparison(report(), report())
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (1, "", "error: candidate run 1: convert exited with code 1\n"))

    def test_failed_or_invalid_conversion_returns_no_partial_metrics(self):
        duplicate = entry("structures/room.mcstructure", "structures", "unsupported")
        for value, error in (
            (report(fail=True), "convert exited with code 7"),
            (report(invalid="private broken report"), "invalid convert JSON report"),
            (report(duplicate, duplicate), "duplicate inventory source"),
        ):
            with self.subTest(error=error):
                result, _ = self.run_comparison(report(), value)
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (1, "", f"error: candidate run 1: {error}\n"))
