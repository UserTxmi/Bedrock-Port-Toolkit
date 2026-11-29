"""Warm a disposable Gradle home online for the offline worldgen probe."""
import argparse
import os
from pathlib import Path
import shutil
import sys
import tempfile

from tests import worldgen_probe as probe


# Use the same task graph as the measured run, but resolve the lazy JavaExec
# inputs without starting Minecraft or producing any worldgen evidence.
_WARMUP = """\
gradle.rootProject { project ->
    project.tasks.withType(org.gradle.api.tasks.JavaExec).configureEach { task ->
        if (task.name != 'runWorldgenProbe') return
        task.onlyIf {
            project.sourceSets.each { source ->
                source.compileClasspath.files
                source.runtimeClasspath.files
            }
            project.configurations.matching {
                it.canBeResolved && it.name in ['minecraftLibraries', 'minecraftClientLibraries',
                                                'minecraftServerLibraries', 'loaderDependencies']
            }.each { it.resolve() }
            task.classpath.files
            task.jvmArgumentProviders.each { it.asArguments() }
            task.argumentProviders.each { it.asArguments() }
            return false
        }
    }
}
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path, help="trusted generated project to build in a disposable copy")
    parser.add_argument("log", type=Path, help="new log file outside the candidate project")
    parser.add_argument("--cache", type=Path, required=True, help="disposable Gradle user home for the probe")
    parser.add_argument("--gradle", default="gradle", help="Gradle 9.8.2 executable")
    args = parser.parse_args()
    candidate, log, cache = (path.resolve() for path in (args.candidate, args.log, args.cache))
    try:
        if log.is_relative_to(candidate) or cache.is_relative_to(candidate) or candidate.is_relative_to(cache):
            raise ValueError("log and cache must be outside the candidate project, in separate directory trees from it")
        executable = shutil.which(args.gradle)
        if executable is None:
            raise ValueError(f"Gradle executable not found: {args.gradle}")
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            project = root / "project"
            project.mkdir()
            for name in ("build.gradle", "settings.gradle"):
                shutil.copy2(candidate / name, project / name)
            shutil.copytree(candidate / "src", project / "src")
            overlay = root / "warm.gradle"
            overlay.write_text(_WARMUP, encoding="utf-8")
            assets = probe._ASSETS.resolve()
            env = dict(os.environ, GRADLE_USER_HOME=str(cache), WORLDGEN_PROBE_MARKER=probe._MARKER,
                       WORLDGEN_PROBE_ASSETS=str(assets))
            command = [str(Path(executable).resolve()), "--no-daemon", "--max-workers=2",
                       "--console=plain", "-p", str(project), "-I", str(assets / "overlay.gradle"),
                       "-I", str(overlay), "-Dorg.gradle.jvmargs=-Xmx1g", "-Pfabric.loom.disableObfuscation=true",
                       "-Porg.gradle.java.installations.auto-download=false",
                       "-Porg.gradle.java.installations.auto-detect=false", "jar", "runWorldgenProbe"]
            probe._gradle(command, log, env)
    except (OSError, ValueError) as error:
        sys.exit(f"worldgen probe warm-up: {error}")


if __name__ == "__main__":
    main()
