import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import shutil
import unittest
from unittest.mock import patch
from uuid import UUID

from tests import frontier_probe
from tools import roadmap_frontier_ab as ab


class FrontierABTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def test_dry_run_never_needs_gradle_seed_or_keeps_files(self):
        output = self.root / "absent"
        dry = subprocess.run([sys.executable, "-B", "-m", "tools.roadmap_frontier_ab",
                              str(output), "--order", "BA", "--gradle", "does-not-exist"],
                             cwd=ab.ROOT, capture_output=True, text=True, check=True)
        data = json.loads(dry.stdout)
        self.assertFalse(data["executed"])
        self.assertFalse(output.exists())
        self.assertEqual([a["arm"] for a in data["arms"]], ["B", "A"])
        for arm in data["arms"]:
            commands = arm["commands"]
            for start, variant in ((0, "random"), (5, "omitted")):
                self.assertEqual([p[4] for p in commands[start:start+5]],
                                 ["build", "convert", "source", "run", "check"])
                self.assertTrue(all(p[-2:] == ["--variant", variant]
                                    for i, p in enumerate(commands[start:start+5]) if i != 1))
                self.assertIn(arm["home"], commands[start+3])
                self.assertIn(arm["wrapper"], commands[start+3])
        self.assertNotEqual(data["arms"][0]["home"], data["arms"][1]["home"])

    def test_gradle_wrapper_can_only_switch_daemon_for_an_isolated_world(self):
        a = self.root / "A"
        home = a / "gradle-home"
        project = a / "random" / "evidence" / "control"
        args = ["--offline", "--no-daemon", "--max-workers=2", "--console=plain",
                "-p", str(project), "-I", str(ab.ROOT / "tests/worldgen_probe_assets/overlay.gradle"),
                "-I", str(ab.ROOT / "tests/frontier_probe_assets/overlay.gradle"),
                "-Dorg.gradle.jvmargs=-Xmx1g", "-Pfabric.loom.disableObfuscation=true",
                "-Porg.gradle.java.installations.auto-download=false",
                "-Porg.gradle.java.installations.auto-detect=false", "jar", "runWorldgenProbe"]
        self.assertEqual(ab._gradle_argv(args, a, home, "random", False), (args, "control"))
        copy = args[:]
        copy[1] = "--daemon"
        self.assertEqual(ab._gradle_argv(args, a, home, "random", True), (copy, "control"))
        for bad_args, bad_home, variant in (
                (args, self.root / "B" / "gradle-home", "random"),
                (args, home, "fixed"),
                (args, home, "omitted"),
                (args[1:], home, "random"),
                ([*args, "anotherTask"], home, "random"),
                (["--build-cache", *args], home, "random"),
                ([*args[:7], "/tmp/external.init.gradle", *args[8:]], home, "random"),
                (["--daemon", *args], home, "random")):
            with self.subTest(args=bad_args, home=bad_home, variant=variant):
                with self.assertRaises(ValueError):
                    ab._gradle_argv(bad_args, a, bad_home, variant, True)

    @unittest.skipUnless(os.name == "posix", "POSIX launcher")
    def test_executable_wrapper_records_a_synthetic_gradle_run(self):
        arm = self.root / "B"
        arm.mkdir()
        wrapper = arm / "gradle-probe"
        ab._write_wrapper(wrapper)
        fake = self.root / "fake-gradle"
        fake.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
        fake.chmod(0o700)
        # The subprocess is deliberately only a fake launcher. With no receipt,
        # even its exit status 0 must not become a successful observed build.
        argv = ab._expected_argv(arm / "omitted" / "evidence" / "control")
        ambient = {k: v for k, v in os.environ.items() if k not in ab._external_keys(os.environ)}
        env = ab._arm_env(ambient, arm / "gradle-home", arm, fake)
        env["WORLDGEN_FRONTIER_VARIANT"] = "omitted"
        output = subprocess.run([wrapper, *argv], cwd=ab.ROOT, capture_output=True, text=True, env=env)
        self.assertEqual(output.returncode, 2)
        self.assertEqual(output.stdout.splitlines()[:4],
                         ["--offline", "--daemon", "--max-workers=2", "--console=plain"])
        log = json.loads((arm / "launches.jsonl").read_text())
        self.assertEqual((log["label"], log["variant"], log["exit_code"]), ("control", "omitted", 0))
        self.assertIn("missing build/PID/lifecycle evidence", log["evidence_error"])

    @unittest.skipUnless(shutil.which("true"), "POSIX executable marker")
    def test_expected_gradle_command_matches_the_live_probe_without_launching_it(self):
        class Captured(Exception):
            pass

        root = self.root / "A"
        cache = root / "gradle-home"
        (cache / "caches").mkdir(parents=True)
        for variant in ab.VARIANTS:
            arm = root / variant
            bedrock, candidate, evidence = (arm / p for p in ("bedrock", "candidate", "evidence"))
            frontier_probe.build(bedrock, variant)
            subprocess.run([sys.executable, "-B", "-m", "bedrock_port", "convert", bedrock, candidate],
                           check=True, cwd=ab.ROOT, capture_output=True)

            def capture(command, log, env):
                self.assertEqual(log.name, "candidate.log")
                self.assertEqual(env["GRADLE_USER_HOME"], str(cache))
                self.assertEqual(ab._gradle_argv(command[1:], root, cache, variant, False),
                                 (command[1:], "candidate"))
                raise Captured()

            with patch.object(frontier_probe, "_gradle", side_effect=capture), self.assertRaises(Captured):
                frontier_probe.run(candidate, evidence, "true", cache, variant)

    def test_snapshot_copies_only_seed_and_rejects_locks(self):
        source = self.root / "source"
        for name in ab.SEED_DIRS:
            directory = source / "caches" / name
            directory.mkdir(parents=True)
            (directory / "fixed").write_text(name)
        (source / "daemon").mkdir()
        (source / "caches" / "build-cache").mkdir()
        (source / "gradle.properties").write_text("DO NOT IMPORT")
        snapshot = self.root / "snapshot"
        digest = ab._snapshot(source, snapshot)
        self.assertEqual({p.name for p in snapshot.iterdir()}, set(ab.SEED_DIRS))
        self.assertEqual(ab._digest(snapshot), digest)
        self.assertEqual(ab._snapshot(source, self.root / "other"), digest)
        (source / "caches/modules-2/modules-2.lock").touch()
        with self.assertRaisesRegex(ValueError, "remove locks"):
            ab._snapshot(source, self.root / "locked")

    def test_external_caches_and_init_cannot_join_the_comparison(self):
        source = {key: "external" for key in ab._EXTERNAL}
        source["GRADLE_USER_HOME"] = "outside"
        source["JAVA_HOME"] = "local-java-25"
        env = ab._arm_env(source, self.root / "home", self.root, "local-gradle")
        self.assertEqual(env["GRADLE_USER_HOME"], str(self.root / "home"))
        self.assertEqual(env["JAVA_HOME"], "local-java-25")
        self.assertFalse(set(ab._EXTERNAL) & env.keys())
        for key in (*ab._JVM_OPTIONS, "ORG_GRADLE_PROJECT_org.gradle.caching"):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, key):
                ab._arm_env({key: "value"}, self.root / "home", self.root, "local-gradle")
        init = self.root / "gradle-dist" / "init.d"
        init.mkdir(parents=True)
        binary = init.parent / "bin" / "gradle"
        ab._check_gradle_dist(binary)
        (init / "outside.init.gradle").touch()
        with self.assertRaisesRegex(ValueError, "external init"):
            ab._check_gradle_dist(binary)

    def _log_text(self, home, build=1, uid=2, pid=3, stopped=True):
        prefix = "2026-12-17T14:55:24.159-0300"
        channel = "org.gradle.launcher.daemon.server."
        received = (f"{prefix} [INFO] [{channel}DefaultIncomingConnectionHandler] "
                    f"Received command: Build{{id={UUID(int=build)}, currentDir={ab.ROOT}}}.")
        executing = (f"{prefix} [DEBUG] [{channel}exec.ExecuteBuild] Executing build with daemon context: "
                     f"DefaultDaemonContext[uid={UUID(int=uid)},javaHome=/jdk,javaVersion=25,"
                     f"daemonRegistryDir={home / 'daemon'},pid={pid},idleTimeout=120000]")
        shutdown = f"{prefix} [DEBUG] [{channel}DaemonStateCoordinator] daemon has stopped."
        return "\n".join([received, executing, *([shutdown] if stopped else []), ""])

    def test_log_slice_attributes_a_single_build_and_requires_process_exit(self):
        home = self.root / "gradle-home"
        directory = home / "daemon" / ab.VERSION
        directory.mkdir(parents=True)
        log = directory / "daemon-3.out.log"
        log.write_text(self._log_text(home, build=100, stopped=False))
        before = ab._daemon_snapshot(home)
        with log.open("a") as f:
            f.write(self._log_text(home, build=101))
        with patch.object(ab, "_alive", return_value=False):
            self.assertEqual(ab._wait_evidence(home, before, False), {
                "build_id": str(UUID(int=101)), "daemon_uid": str(UUID(int=2)), "daemon_pid": 3,
                "daemon_stopped": True,
            })
        with (patch.object(ab, "_alive", return_value=True),
              patch.object(ab, "perf_counter", side_effect=[0, 4]),
              self.assertRaisesRegex(ValueError, "lifecycle evidence")):
            ab._wait_evidence(home, before, False)
        with self.assertRaisesRegex(ValueError, "exactly one build"):
            ab._daemon_delta(home, {})

    def test_log_rejects_foreign_pid_registry_or_mixing_builds(self):
        home = self.root / "gradle-home"
        directory = home / "daemon" / ab.VERSION
        directory.mkdir(parents=True)
        log = directory / "daemon-3.out.log"
        for text in (self._log_text(home, pid=4), self._log_text(self.root / "other"),
                     self._log_text(home, build=4) + self._log_text(home, build=5)):
            with self.subTest(text=text):
                log.write_text(text)
                with self.assertRaises(ValueError):
                    ab._daemon_delta(home, {})
        log.write_text(self._log_text(home, stopped=False))
        with patch.object(ab, "_alive", return_value=True):
            self.assertFalse(ab._wait_evidence(home, {}, True)["daemon_stopped"])

    def test_gate_requires_unique_builds_and_intended_daemon_lifecycles(self):
        expected = [dict(variant=variant, label=label, exit_code=0, build_id=str(i),
                         daemon_pid=i, daemon_uid=str(i), daemon_stopped=True, argv_sha256="argv")
                    for i, (variant, label) in enumerate(((v, n) for v in ab.VARIANTS for n in ab.LABELS), 1)]
        shared = [dict(row, daemon_pid=1, daemon_uid="one", daemon_stopped=False) for row in expected]
        ab._check_launches(expected, False)
        ab._check_launches(shared, True)
        for rows, reuse in ((shared[:3], True), (expected, True), (shared, False),
                            (expected[:3] + [dict(expected[-1], exit_code=1)], False),
                            (expected[:3] + [dict(expected[-1], build_id="1")], False),
                            (shared[:3] + [dict(shared[-1], daemon_pid=21)], True),
                            (shared[:3] + [dict(shared[-1], argv_sha256="different")], True)):
            with self.subTest(rows=rows, reuse=reuse), self.assertRaises(ValueError):
                ab._check_launches(rows, reuse)

    def test_cleanup_failure_keeps_primary_failure_and_writes_separate_log(self):
        primary = ValueError("first failure")
        with (patch.object(ab, "_log", side_effect=primary),
              patch.object(ab, "_cleanup", side_effect=ValueError("second failure")),
              self.assertRaisesRegex(ValueError, "first failure") as caught):
            ab._run_phases([["command"]], self.root, {}, "gradle", self.root, True)
        self.assertIn("second failure", "\n".join(caught.exception.__notes__))
        self.assertIn("second failure", (self.root / "cleanup-error.log").read_text())


if __name__ == "__main__":
    unittest.main()
