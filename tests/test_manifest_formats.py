import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

from tests.fixtures import build


class ManifestFormatTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.directory, _ = build(self.root)
        self.bp = self.directory / "Logic/manifest.json"
        self.rp = self.directory / "Art/Nested/manifest.json"

    def change(self, path, edit):
        manifest = json.loads(path.read_bytes())
        edit(manifest)
        path.write_text(json.dumps(manifest), encoding="utf-8")

    def upgrade(self, path):
        def strings(manifest):
            manifest["format_version"] = 3
            manifest["metadata"] = {"authors": ["Fixture authors"]}
            for obj, field in [(manifest["header"], "min_engine_version"),
                               (manifest["header"], "version"),
                               *((m, "version") for m in manifest["modules"]),
                               *((d, "version") for d in manifest.get("dependencies", []) if "uuid" in d)]:
                obj[field] = ".".join(map(str, obj[field]))
        self.change(path, strings)

    def archive(self):
        archive = self.root / "clay-lab.mcaddon"
        with zipfile.ZipFile(archive, "w") as output:
            for path in sorted(self.directory.rglob("*")):
                if path.is_file():
                    output.write(path, path.relative_to(self.directory).as_posix())
        return archive

    def inspect(self, path):
        before = ({p: p.read_bytes() for p in path.rglob("*") if p.is_file()}
                  if path.is_dir() else {path: path.read_bytes()})
        result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", "inspect", str(path)],
                                text=True, encoding="utf-8", capture_output=True)
        after = ({p: p.read_bytes() for p in path.rglob("*") if p.is_file()}
                 if path.is_dir() else {path: path.read_bytes()})
        self.assertEqual(after, before)
        return result.returncode, result.stdout, result.stderr

    def report(self, path):
        code, stdout, stderr = self.inspect(path)
        self.assertEqual((code, stderr), (0, ""))
        report = json.loads(stdout)
        self.assertEqual(stdout, json.dumps(report, indent=2, sort_keys=True) + "\n")
        return report

    def test_equivalent_manifests_in_directory_and_mcaddon(self):
        baseline = self.inspect(self.directory)
        self.assertEqual((baseline[0], baseline[2]), (0, ""))
        report = json.loads(baseline[1])
        self.assertEqual(report["compatibility_totals"], {"automatic": 3, "manual": 0, "unsupported": 0})
        rp, bp = report["packs"]
        self.assertEqual(bp["dependencies"], [rp["uuid"]])
        self.assertEqual(bp["version"], [1, 0, 0])
        self.assertEqual(self.inspect(self.archive()), baseline)
        original = self.rp.read_bytes()
        self.upgrade(self.rp)
        with self.subTest(bp=2, rp=3):
            self.assertEqual(self.inspect(self.directory), baseline)
            self.assertEqual(self.inspect(self.archive()), baseline)
        self.upgrade(self.bp)
        with self.subTest(bp=3, rp=3):
            self.assertEqual(self.inspect(self.directory), baseline)
            self.assertEqual(self.inspect(self.archive()), baseline)
        self.rp.write_bytes(original)
        with self.subTest(bp=3, rp=2):
            self.assertEqual(self.inspect(self.directory), baseline)
            self.assertEqual(self.inspect(self.archive()), baseline)
        self.change(self.bp, lambda m: m["dependencies"][0].update(version=[1, 0, 0]))
        with self.subTest(bp=3, rp=2, dependency="vector"):
            self.assertEqual(self.inspect(self.archive()), baseline)

    def test_format_2_pack_version_still_requires_a_vector(self):
        self.change(self.bp, lambda m: m["header"].update(version="1.0.0"))
        self.assertEqual(self.inspect(self.directory), (1, "", "error: Logic: invalid manifest version\n"))
        output = self.root / "fabric"
        result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", "convert", str(self.directory), str(output)],
                                text=True, encoding="utf-8", capture_output=True)
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (1, "", "error: Logic: invalid manifest version\n"))
        self.assertFalse(output.exists())

    def test_malformed_manifest_versions_name_the_field(self):
        self.upgrade(self.bp)
        original = self.bp.read_bytes()
        cases = [
            (lambda m: m.update(format_version=4), "expected format_version 2 or 3"),
            (lambda m: m["header"].update(version="01.0.0"), "invalid header.version: expected a SemVer string"),
            (lambda m: m["header"].pop("min_engine_version"),
             "invalid header.min_engine_version: expected a SemVer string"),
            (lambda m: m["modules"][0].update(version=[1, 0, 0]),
             "invalid modules[0].version: expected a SemVer string"),
            (lambda m: m["dependencies"][0].update(version="1.0.0-rc.01"),
             "invalid dependencies[0].version: expected a version vector or SemVer string"),
            (lambda m: m["dependencies"][0].update(uuid="nope"),
             "invalid dependencies[0].uuid: expected a UUID"),
            (lambda m: m["dependencies"].append({"module_name": "@minecraft/server", "version": 2}),
             "invalid dependencies[1].version: expected a SemVer string"),
        ]
        for change, error in cases:
            with self.subTest(error=error):
                self.bp.write_bytes(original)
                self.change(self.bp, change)
                self.assertEqual(self.inspect(self.archive()), (1, "", f"error: Logic: {error}\n"))

    def test_script_requirements_are_inventoried_without_conversion(self):
        def add_script(manifest):
            manifest["modules"].append({"type": "script", "language": "javascript", "entry": "scripts/main.js",
                                        "uuid": "00000000-0000-4000-8000-000000000a11", "version": [1, 0, 0]})
            manifest["dependencies"].append({"module_name": "@minecraft/server", "version": "2.0.0-beta"})
        self.change(self.bp, add_script)
        script = self.bp.parent / "scripts/main.js"
        script.parent.mkdir()
        script.write_text("// Original test fixture\n", encoding="utf-8")
        baseline = self.report(self.directory)
        self.upgrade(self.bp)
        self.upgrade(self.rp)
        report = self.report(self.archive())
        self.assertEqual(report, baseline)
        rp, bp = report["packs"]
        self.assertEqual(bp["dependencies"], [rp["uuid"]])
        self.assertEqual(bp["issues"], ["unsupported manifest module: script",
                                        "unsupported module dependency: @minecraft/server"])
        self.assertEqual(report["compatibility_totals"], {"automatic": 0, "manual": 0, "unsupported": 4})
        self.assertEqual({entry["id"] for entry in report["entries"]},
                         {"claylab:chip", "claylab:tile", "claylab:tile_recipe", None})
        scripts = [entry for entry in report["entries"] if entry["id"] is None]
        self.assertEqual([(entry["source"], entry["status"], entry["reason"]) for entry in scripts],
                         [("Logic/scripts/main.js", "unsupported", "unsupported data content: scripts")])

    def test_missing_and_mismatched_uuid_refs_keep_identity_and_order(self):
        self.upgrade(self.bp)
        self.upgrade(self.rp)
        target = "00000000-0000-4000-8000-000000000102"
        missing = "00000000-0000-4000-8000-00000000000a"
        dep = {"uuid": target, "version": "1.0.0-rc.1+fixture.2"}
        self.change(self.rp, lambda m: m["header"].update(version="1.0.0-rc.1+fixture.1"))
        self.change(self.bp, lambda m: m.update(dependencies=[dep, {"uuid": missing.upper(), "version": "2.0.0"}]))
        report = self.report(self.archive())
        rp, bp = report["packs"]
        self.assertEqual(rp["version"], "1.0.0-rc.1+fixture.1")
        self.assertEqual(bp["dependencies"], [missing, target])
        issues = [f"unresolved pack dependency: {missing} @ 2.0.0",
                  f"unresolved pack dependency: {target} @ 1.0.0-rc.1+fixture.2"]
        self.assertEqual(bp["issues"], issues)
        self.assertEqual(report["compatibility_totals"], {"automatic": 0, "manual": 0, "unsupported": 3})
        self.assertEqual({entry["reason"] for entry in report["entries"]}, {"; ".join(issues)})

        self.change(self.bp, lambda m: m.update(dependencies=[dict(dep, version=rp["version"])]))
        report = self.report(self.directory)
        self.assertEqual(report["packs"][1]["issues"], [])
        self.assertEqual(report["compatibility_totals"], {"automatic": 3, "manual": 0, "unsupported": 0})
