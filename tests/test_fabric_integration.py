"""Public CLI coverage for source-only integration into an existing Fabric project."""
from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from bedrock_port.__main__ import main
from tests.test_script_native import COMPONENT, ITEM, SCRIPT, orchard_fixture


class FabricIntegrationTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.input = orchard_fixture(self.root / "addon")
        self.host = self.root / "host"
        self.output = self.root / "stage"
        self.write("build.gradle", "throw new RuntimeException('must not execute')\n")
        self.write("gradle.properties", "minecraft_version=26.3\nloader_version=0.20.1\nfabric_version=0.167.0+26.3\n")
        self.write("src/main/resources/fabric.mod.json", json.dumps({
            "schemaVersion": 1, "id": "test_host", "version": "${version}",
            "entrypoints": {"main": ["test_host.Manual"]},
            "depends": {"fabricloader": ">=0.20.1", "minecraft": "26.3", "java": ">=25"},
        }))
        self.write("src/main/java/test_host/Manual.java", """\
package test_host;
class Manual {
    String selected = "orchard_lab:wafer";
    void finishUsingItem() {}
}
""")

    def write(self, relative, content):
        path = self.host / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    @staticmethod
    def snapshot(root):
        return {path.relative_to(root).as_posix(): (path.read_bytes() if path.is_file() else None)
                for path in root.rglob("*") if not path.is_symlink()}

    def cli(self, command, *flags, output=None, source=None):
        before = self.snapshot(self.input), self.snapshot(self.host)
        args = [command, str(source or self.input), str(self.host)]
        if command == "stage-integration":
            args.append(str(output or self.output))
        result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", *args,
                                 "--item", ITEM, "--component", COMPONENT, *flags],
                                capture_output=True, text=True, encoding="utf-8")
        self.assertEqual((self.snapshot(self.input), self.snapshot(self.host)), before)
        return result.returncode, result.stdout, result.stderr

    def report(self, command="plan-integration", *flags, output=None):
        code, stdout, stderr = self.cli(command, *flags, output=output)
        self.assertEqual((code, stderr), (0, ""), stdout + stderr)
        report = json.loads(stdout)
        self.assertEqual(stdout, json.dumps(report, indent=2, sort_keys=True) + "\n")
        return report

    def rejected(self, message, *flags, output=None, source=None):
        destination = output or self.output
        before = self.snapshot(destination), destination.exists()
        self.assertEqual(self.cli("stage-integration", *flags, output=destination, source=source),
                         (1, "", f"error: {message}\n"))
        self.assertEqual((self.snapshot(destination), destination.exists()), before)

    def test_read_only_plan_and_deterministic_stage_include_manual_wiring_and_provenance(self):
        before = self.snapshot(self.root)
        plan = self.report()
        self.assertEqual(self.snapshot(self.root), before)
        self.assertEqual(plan["status"], "ready-for-manual-review")
        self.assertEqual(plan["conflicts"], [])
        self.assertEqual(plan["runtime_validation"], "not_run")
        self.assertEqual(plan["target"]["gradle_properties"], {
            "minecraft_version": "26.3", "loader_version": "0.20.1", "fabric_version": "0.167.0+26.3"})
        manifest, = plan["target"]["manifests"]
        self.assertEqual((manifest["id"], manifest["version"], manifest["entrypoints"]["main"]),
                         ("test_host", "${version}", ["test_host.Manual"]))
        self.assertEqual(plan["target"]["source_roots"], ["src/main/java", "src/main/resources"])
        self.assertEqual(plan["target"]["wiring"]["status"], "unknown")
        self.assertEqual(plan["target"]["wiring"]["item_literals"], ["src/main/java/test_host/Manual.java"])
        self.assertEqual(plan["target"]["wiring"]["completion_markers"], ["src/main/java/test_host/Manual.java"])
        self.assertEqual(plan["requirements"]["minecraft"], "26.3")
        self.assertEqual(plan["requirements"]["fabric_api"], "not required by this module")
        self.assertEqual(plan["hook"]["item"], ITEM)
        self.assertIn("authoritative server", plan["hook"]["dispatch"])
        self.assertIn("afterCompletedUse", plan["hook"]["method"])
        self.assertIn("external-tag-producer", {row["code"] for row in plan["callback"]["unresolved"]})
        self.assertEqual(plan["callback"]["source"]["sha256"], sha256((self.input / SCRIPT).read_bytes()).hexdigest())
        self.assertEqual(self.report("stage-integration"), plan)
        stage = {p: data for p, data in self.snapshot(self.output).items() if data is not None}
        self.assertEqual(json.loads(stage.pop("integration-plan.json")), plan)
        self.assertEqual(set(stage), set(plan["owned_files"]))
        for path, data in stage.items():
            self.assertEqual(sha256(data).hexdigest(), plan["owned_files"][path])
            self.assertTrue(data.startswith(f'package {plan["module"]["package"]};\n'.encode()))
        body = next(raw for path, raw in stage.items() if path.endswith("ConsumptionCallback.java"))
        self.assertIn(b'sourceValid && hasTag.test("orchard_ready")', body)
        second = self.root / "second"
        self.assertEqual(self.report("stage-integration", output=second), plan)
        self.assertEqual(self.snapshot(second), self.snapshot(self.output))
        self.rejected("entity generation requires a new output directory")

    def test_stage_rescans_for_new_casefolded_path_and_off_path_package_conflicts(self):
        plan = self.report()
        path = next(path for path in plan["owned_files"] if path.endswith("ConsumptionCallback.java"))
        collision = path.replace("ConsumptionCallback.java", "consumptioncallback.java")
        self.write(collision, "// manual source, never overwritten")
        package = plan["module"]["package"]
        alternate = "src/other/java/manual/Renamed.java"
        self.write(alternate, f"/* preamble */ package {package}; class Renamed {{}}\n")
        changed = self.report()
        self.assertNotEqual(changed["target"]["snapshot_sha256"], plan["target"]["snapshot_sha256"])
        self.assertEqual(changed["status"], "conflicts")
        self.assertIn({"kind": "destination-path", "path": collision}, changed["conflicts"])
        self.assertIn({"kind": "java-package", "path": alternate}, changed["conflicts"])
        self.rejected("Fabric integration has conflicts; run plan-integration for details")

    def test_stage_refuses_overlap_bad_source_and_imported_java_without_writing(self):
        self.rejected("Fabric project and output must not overlap", output=self.host / "stage")
        self.rejected("input and output must not overlap", output=self.input / "stage")
        self.rejected("unsafe path: '../wafer.js'", "--source", "../wafer.js:3")
        imported = self.root / "imported"
        imported.mkdir()
        (imported / "ConsumptionCallback.java").write_text("untrusted Java", encoding="utf-8")
        self.rejected("no manifest.json found", source=imported)
        explicit = self.report("stage-integration", "--source", f"{SCRIPT}:3")
        self.assertEqual(explicit["callback"]["source"]["selection"], "explicit-source")

    def test_inconclusive_wiring_and_bounded_scan(self):
        self.write("src/main/java/test_host/Manual.java", "package test_host; class Manual {}\n")
        plan = self.report()
        self.assertEqual(plan["target"]["wiring"], {
            "status": "unknown", "item_literals": [], "completion_markers": []})
        large = "src/main/java/test_host/Huge.java"
        self.write(large, " " * (1024 * 1024 + 1))
        self.rejected(f"Fabric project scan file exceeds 1 MiB: {large!r}")

    def test_metadata_preserving_host_copy_can_plan_and_stage(self):
        original = self.host
        self.host = self.root / "copied-host"
        timestamp = 1_650_000_000_123_456_700
        for path in original.rglob("*"):
            if path.is_file():
                os.utime(path, ns=(timestamp, timestamp))
        shutil.copytree(original, self.host, copy_function=shutil.copy2)
        copied = self.host / "build.gradle"
        info = copied.lstat()
        with copied.open("rb") as stream:
            handle = os.fstat(stream.fileno())
        code, stdout, stderr = self.cli("plan-integration")
        self.assertEqual((code, stderr), (0, ""), {
            "path": (info.st_atime_ns, info.st_mtime_ns, info.st_ctime_ns),
            "handle": (handle.st_atime_ns, handle.st_mtime_ns, handle.st_ctime_ns),
        })
        report = json.loads(stdout)
        self.assertEqual(stdout, json.dumps(report, indent=2, sort_keys=True) + "\n")
        self.assertEqual(self.report("stage-integration"), report)

        # Exercise divergent timestamp views even on filesystems where the real copy agrees.
        fstat = os.fstat

        def different_timestamp_view(fd):
            info = fstat(fd)
            _, (values, extras) = info.__reduce__()[:2]
            values = list(values)
            values[8] -= 1
            values[9] += 2
            extras.update(st_mtime=info.st_mtime - 1, st_mtime_ns=info.st_mtime_ns - 1_000_000_000,
                          st_ctime=info.st_ctime + 2, st_ctime_ns=info.st_ctime_ns + 2_000_000_000)
            return os.stat_result(values, extras)

        before = self.snapshot(self.host), self.snapshot(self.input)
        stage = self.root / "timestamp-view-stage"
        actual_out, actual_err = StringIO(), StringIO()
        with patch("bedrock_port.fabric_target.os.fstat", different_timestamp_view), \
                redirect_stdout(actual_out), redirect_stderr(actual_err):
            code = main(["stage-integration", str(self.input), str(self.host), str(stage),
                         "--item", ITEM, "--component", COMPONENT])
        self.assertEqual((code, actual_out.getvalue(), actual_err.getvalue()), (0, stdout, ""))
        self.assertEqual(self.snapshot(stage), self.snapshot(self.output))
        self.assertEqual((self.snapshot(self.host), self.snapshot(self.input)), before)

    def test_same_size_edit_after_open_is_rejected_without_staging(self):
        path = self.host / "build.gradle"
        original = path.read_bytes()
        before = self.snapshot(self.host), self.snapshot(self.input)
        open_path = Path.open
        changed = original.replace(b"must not execute", b"must not be read")
        self.assertEqual(len(changed), len(original))
        old = path.stat()

        def open_then_edit(current, mode="r", *args, **kwargs):
            stream = open_path(current, mode, *args, **kwargs)
            if current == path and mode == "rb":
                with open_path(current, "r+b") as writer:
                    writer.write(changed)
                os.utime(current, ns=(old.st_atime_ns, old.st_mtime_ns - 2_000_000_000))
            return stream

        stdout, stderr = StringIO(), StringIO()
        with patch.object(Path, "open", open_then_edit), redirect_stdout(stdout), redirect_stderr(stderr):
            code = main(["stage-integration", str(self.input), str(self.host), str(self.output),
                         "--item", ITEM, "--component", COMPONENT])
        self.assertEqual((code, stdout.getvalue(), stderr.getvalue()),
                         (1, "", "error: Fabric project changed during scan: 'build.gradle'\n"))
        self.assertEqual(path.read_bytes(), changed)
        before[0]["build.gradle"] = changed
        self.assertEqual((self.snapshot(self.host), self.snapshot(self.input)), before)
        self.assertFalse(self.output.exists())

    def test_stage_refuses_hardlinked_java_without_writing(self):
        original = self.root / "other.java"
        original.write_text("// not owned by the host", encoding="utf-8")
        relative = "src/main/java/Alias.java"
        os.link(original, self.host / relative)
        self.rejected(f"unsafe Fabric project path: {relative!r}")
        self.assertEqual(original.read_text(encoding="utf-8"), "// not owned by the host")

    def test_stage_refuses_linked_host_member_and_output_ancestor(self):
        linked_output = self.root / "linked-output"
        try:
            linked_output.symlink_to(self.host, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"directory symlinks unavailable: {exc}")
        # Never recurse into an output symlink in a test helper.
        self.assertEqual(self.cli("stage-integration", output=linked_output / "stage"),
                         (1, "", f"error: unsafe output path: {str(linked_output)!r}\n"))
        self.assertTrue(linked_output.is_symlink())
        self.assertFalse((self.host / "stage").exists())
        link = self.host / "src/main/java/link"
        link.symlink_to(self.input, target_is_directory=True)
        self.rejected("unsafe Fabric project path: 'src/main/java/link'")
        self.assertTrue(link.is_symlink())
