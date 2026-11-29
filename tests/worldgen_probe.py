"""Run and check a fresh-chunk Minecraft 26.3 ore oracle (see worldgen_probe_assets/README.md)."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
from zipfile import ZipFile

from tools.verify_build import verify_jar


_ASSETS = Path(__file__).with_name("worldgen_probe_assets")
_MARKER = "minecraft:emerald_block"
_SAMPLE = dict(version="26.3", dimension="minecraft:overworld", noise="minecraft:overworld",
               seed=62231, min_y=-32, max_y=-16)
_COORDS = {(x, z) for x in range(32, 36) for z in range(32, 36)}
_TIMEOUT = 180


def _count(path, marker):
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError) as error:
        raise ValueError(f"{path.name}: missing or invalid JSON") from error
    if not isinstance(report, dict):
        raise ValueError(f"{path.name}: missing or invalid JSON")
    for field, value in dict(_SAMPLE, marker=marker).items():
        if type(report.get(field)) is not type(value) or report[field] != value:
            raise ValueError(f"{path.name}: unexpected {field}")
    chunks = report.get("chunks")
    maximum = 256 * (_SAMPLE["max_y"] - _SAMPLE["min_y"] + 1)
    pending = set(_COORDS)
    total = 0
    if isinstance(chunks, list):
        for chunk in chunks:
            if (not isinstance(chunk, dict) or chunk.get("full") is not True
                    or any(type(chunk.get(k)) is not int for k in ("x", "z", "count"))
                    or (chunk["x"], chunk["z"]) not in pending
                    or not 0 <= chunk["count"] <= maximum):
                break
            pending.remove((chunk["x"], chunk["z"]))
            total += chunk["count"]
        else:
            if not pending:
                return total
    raise ValueError(f"{path.name}: invalid full chunk sample")


def check(output, marker):
    candidate = _count(output / "candidate.json", marker)
    control = _count(output / "control.json", marker)
    if not candidate:
        raise ValueError("candidate has no marker blocks")
    if control:
        raise ValueError("control contains marker blocks")
    print(f"worldgen probe: {len(_COORDS)} chunks per world; candidate={candidate}; control={control}")


def _gradle(command, log, env):
    # Kill the Gradle process tree, not just its launcher, on timeout/interruption.
    options = {} if os.name == "nt" else {"start_new_session": True}
    with log.open("xb") as stream, subprocess.Popen(
            command, stdout=stream, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            env=env, **options) as process:
        try:
            status = process.wait(timeout=_TIMEOUT)
        except (subprocess.TimeoutExpired, KeyboardInterrupt) as error:
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)],
                               stdout=stream, stderr=subprocess.STDOUT, check=False, timeout=10)
            else:
                os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=10)
            if isinstance(error, KeyboardInterrupt):
                raise
            raise ValueError(f"Gradle timed out after {_TIMEOUT}s; see {log}") from error
    if status:
        raise ValueError(f"Gradle exited {status}; see {log}")


def run(candidate, control, output, gradle, cache, marker):
    if output.exists():
        raise ValueError("output directory must not already exist")
    roots = [candidate, control, output, cache]
    if any(a.is_relative_to(b) or b.is_relative_to(a)
           for i, a in enumerate(roots) for b in roots[i + 1:]):
        raise ValueError("candidate, control, output and cache must be separate directory trees")
    for project in (candidate, control):
        for name in ("build.gradle", "settings.gradle"):
            if not (project / name).is_file():
                raise ValueError(f"missing generated project file: {project / name}")
    if not (cache / "caches").is_dir():
        raise ValueError("--cache must be a prewarmed disposable Gradle user home")
    executable = shutil.which(gradle)
    if executable is None:
        raise ValueError(f"Gradle executable not found: {gradle}")
    output.mkdir(parents=True)
    for label, source in (("candidate", candidate), ("control", control)):
        project = output / label
        project.mkdir()
        for name in ("build.gradle", "settings.gradle"):
            shutil.copy2(source / name, project / name)
        shutil.copytree(source / "src", project / "src")
        env = dict(os.environ, GRADLE_USER_HOME=str(cache), WORLDGEN_PROBE_MARKER=marker,
                   WORLDGEN_PROBE_ASSETS=str(_ASSETS.resolve()))
        command = [str(Path(executable).resolve()), "--offline", "--no-daemon", "--max-workers=2",
                   "--console=plain", "-p", str(project), "-I", str(_ASSETS / "overlay.gradle"),
                   "-Dorg.gradle.jvmargs=-Xmx1g", "-Pfabric.loom.disableObfuscation=true",
                   "-Porg.gradle.java.installations.auto-download=false",
                   "-Porg.gradle.java.installations.auto-detect=false", "jar", "runWorldgenProbe"]
        _gradle(command, output / f"{label}.log", env)
        verify_jar(project)
        with ZipFile(project / "build/libs/bedrock-port-generated-1.0.0.jar") as jar:
            if any(name.startswith("bedrockport/worldgenprobe/") for name in jar.namelist()):
                raise ValueError(f"{label}: production JAR contains the probe")
        report = project / "probe-run" / "sample.json"
        if not report.is_file():
            raise ValueError(f"{label}: server produced no evidence; see {output / f'{label}.log'}")
        shutil.copy2(report, output / f"{label}.json")
    check(output, marker)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    run_mode = modes.add_parser("run", help="run both trusted generated projects in new directories")
    run_mode.add_argument("candidate", type=Path, help="generated project with biome attachment")
    run_mode.add_argument("control", type=Path, help="same generated project without biome attachment")
    run_mode.add_argument("--gradle", default="gradle", help="Gradle 9.8.2 executable")
    run_mode.add_argument("--cache", type=Path, required=True, help="prewarmed disposable Gradle user home")
    check_mode = modes.add_parser("check", help="recheck retained candidate.json and control.json")
    for mode in (run_mode, check_mode):
        mode.add_argument("output", type=Path, help="directory for the two JSON reports")
        mode.add_argument("--marker", default=_MARKER, help=f"marker block ID (default: {_MARKER})")
    args = parser.parse_args()
    try:
        if not re.fullmatch(r"[a-z0-9_.-]+:[a-z0-9_./-]+", args.marker):
            raise ValueError("marker must be a namespaced block ID")
        if args.mode == "run":
            run(args.candidate.resolve(), args.control.resolve(), args.output.resolve(),
                args.gradle, args.cache.resolve(), args.marker)
        else:
            check(args.output, args.marker)
    except (OSError, ValueError) as error:
        sys.exit(f"worldgen probe: {error}")


if __name__ == "__main__":
    main()
