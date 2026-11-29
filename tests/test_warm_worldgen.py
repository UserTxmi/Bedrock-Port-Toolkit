import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


class WarmWorldgenTests(unittest.TestCase):
    def test_uses_probe_task_graph_online_in_a_disposable_copy(self):
        from tools import warm_worldgen_probe

        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            candidate = root / "candidate"
            files = {"build.gradle": b"build\n", "settings.gradle": b"settings\n",
                     "src/main/resources/example.json": b"{}\n"}
            for name, content in files.items():
                path = candidate / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
            home, log, executable = (root / name for name in ("home", "warm.log", "gradle"))
            copies = []

            def capture(command, output, env):
                project = Path(command[command.index("-p") + 1])
                copies.append(project)
                self.assertNotEqual(project, candidate)
                self.assertEqual({p.relative_to(project).as_posix(): p.read_bytes()
                                  for p in project.rglob("*") if p.is_file()}, files)
                self.assertEqual(command, [str(executable), "--no-daemon", "--max-workers=2",
                                           "--console=plain", "-p", str(project),
                                           "-I", str(Path(env["WORLDGEN_PROBE_ASSETS"]) / "overlay.gradle"),
                                           "-I", str(project.parent / "warm.gradle"),
                                           "-Dorg.gradle.jvmargs=-Xmx1g", "-Pfabric.loom.disableObfuscation=true",
                                           "-Porg.gradle.java.installations.auto-download=false",
                                           "-Porg.gradle.java.installations.auto-detect=false", "jar", "runWorldgenProbe"])
                overlay = (project.parent / "warm.gradle").read_text(encoding="utf-8")
                for input_ in ("project.sourceSets.each", "source.compileClasspath.files",
                               "source.runtimeClasspath.files", "minecraftClientLibraries",
                               "minecraftServerLibraries", "loaderDependencies", "it.resolve()",
                               "task.classpath.files", "task.jvmArgumentProviders.each",
                               "task.argumentProviders.each", "return false"):
                    self.assertIn(input_, overlay)
                self.assertEqual(output, log)
                self.assertEqual(env["GRADLE_USER_HOME"], str(home))
                self.assertEqual(env["WORLDGEN_PROBE_MARKER"], "minecraft:emerald_block")

            with (patch.object(sys, "argv", ["warm_worldgen_probe", str(candidate), str(log), "--cache", str(home)]),
                  patch("shutil.which", return_value=str(executable)),
                  patch("tests.worldgen_probe._gradle", side_effect=capture) as gradle):
                original_home = os.environ.get("GRADLE_USER_HOME")
                self.assertIsNone(warm_worldgen_probe.main())
                gradle.assert_called_once()
                self.assertEqual(os.environ.get("GRADLE_USER_HOME"), original_home)
            self.assertFalse(copies[0].exists())
            self.assertEqual({p.relative_to(candidate).as_posix(): p.read_bytes()
                              for p in candidate.rglob("*") if p.is_file()}, files)
