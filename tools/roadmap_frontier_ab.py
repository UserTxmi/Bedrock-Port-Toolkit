"""Optional Linux-only screening of Gradle daemon reuse in the Frontier probe.

Default: print the unexecuted plan. An explicit --execute and an already-prepared,
quiescent dependency snapshot are required to run. No downloads or CI dispatch.
See tools/roadmap_frontier_ab.md for prerequisites and interpretation.
"""
import argparse
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import subprocess
import sys
from time import perf_counter, sleep

VARIANTS = ("random", "omitted")
LABELS = ("candidate", "control")
VERSION = "9.8.2"
ROOT = Path(__file__).resolve().parents[1]
SEED_DIRS = ("modules-2", "fabric-loom")
_DRIVER = "tools.roadmap_frontier_ab"
_EXTERNAL = ("GRADLE_RO_DEP_CACHE", "GRADLE_HOME", "CLASSPATH")
_JVM_OPTIONS = ("GRADLE_OPTS", "JAVA_OPTS", "JAVA_TOOL_OPTIONS", "JDK_JAVA_OPTIONS", "_JAVA_OPTIONS")
_OVERLAYS = tuple(str(ROOT / "tests" / folder / "overlay.gradle")
                  for folder in ("worldgen_probe_assets", "frontier_probe_assets"))
_LOG_NAME = re.compile(r"daemon-([1-9][0-9]*)\.out\.log")
_UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
_RECEIVED = re.compile(r"(?m)^\S+ \[INFO\] \[org\.gradle\.launcher\.daemon\.server\."
                       r"DefaultIncomingConnectionHandler\] Received command: Build\{id=(" + _UUID + r"), currentDir=")
_EXECUTING = re.compile(r"(?m)^\S+ \[DEBUG\] \[org\.gradle\.launcher\.daemon\.server\."
                        r"exec\.ExecuteBuild\] Executing build with daemon context: "
                        r"DefaultDaemonContext\[uid=(" + _UUID + r"),([^\n]+)\]")
_STOPPED = re.compile(r"(?m)^\S+ \[DEBUG\] \[org\.gradle\.launcher\.daemon\.server\."
                      r"DaemonStateCoordinator\] daemon has stopped\.$")


def _disjoint(a, b):
    return not (a.is_relative_to(b) or b.is_relative_to(a))


def plan(output, order):
    result = []
    for arm in order:
        root = output / arm
        home = root / "gradle-home"
        wrapper = root / "gradle-probe"
        argv = []
        for variant in VARIANTS:
            scratch = root / variant
            seed, candidate, evidence = (scratch / n for n in ("bedrock", "candidate", "evidence"))
            probe = [sys.executable, "-B", "-m", "tests.frontier_probe"]
            suffix = ["--variant", variant]
            argv.extend([
                [*probe, "build", str(seed), *suffix],
                [sys.executable, "-B", "-m", "bedrock_port", "convert", str(seed), str(candidate)],
                [*probe, "source", str(candidate), *suffix],
                [*probe, "run", str(candidate), str(evidence), "--cache", str(home),
                 "--gradle", str(wrapper), *suffix],
                [*probe, "check", str(evidence), *suffix],
            ])
        result.append(dict(arm=arm, home=str(home), wrapper=str(wrapper),
                           daemon=arm == "B", commands=argv))
    return result


def _snapshot(source, snapshot):
    """Seed only dependency/runtime resolution, not tasks, worlds, daemons or global init scripts."""
    for name in SEED_DIRS:
        directory = source / "caches" / name
        for node in (source / "caches", directory):
            if node.is_symlink() or not node.is_dir():
                raise ValueError(f"missing or non-ordinary seed directory: {node}")
        for node in directory.rglob("*"):
            if node.is_symlink() or not (node.is_file() or node.is_dir()):
                raise ValueError(f"non-ordinary dependency cache path: {node}")
            if node.name.endswith((".lock", ".lck")):
                raise ValueError(f"remove locks from the exported, quiescent seed: {node}")
        shutil.copytree(directory, snapshot / name)
    return _digest(snapshot)


def _digest(snapshot):
    result = sha256()
    for file in sorted(snapshot.rglob("*")):
        if file.is_file():
            path = file.relative_to(snapshot).as_posix().encode()
            with file.open("rb") as content:
                result.update(len(path).to_bytes(8, "big") + path + file_digest(content, "sha256").digest())
    return result.hexdigest()


def _expected_argv(project):
    return ["--offline", "--no-daemon", "--max-workers=2", "--console=plain",
            "-p", str(project), "-I", _OVERLAYS[0], "-I", _OVERLAYS[1],
            "-Dorg.gradle.jvmargs=-Xmx1g", "-Pfabric.loom.disableObfuscation=true",
            "-Porg.gradle.java.installations.auto-download=false",
            "-Porg.gradle.java.installations.auto-detect=false", "jar", "runWorldgenProbe"]


def _gradle_argv(args, arm_root, cache, variant, reuse):
    expected_root = arm_root / variant / "evidence"
    if cache != arm_root / "gradle-home" or variant not in VARIANTS:
        raise ValueError("unexpected probe home or variant")
    for label in LABELS:
        project = expected_root / label
        if args == _expected_argv(project) and project.resolve() == project:
            return ["--daemon" if reuse and arg == "--no-daemon" else arg for arg in args], label
    raise ValueError("unexpected Frontier Gradle command: only the daemon flag may differ")


def _external_keys(env):
    return sorted(k for k, v in env.items()
                  if v and (k in _EXTERNAL + _JVM_OPTIONS or k.startswith("ORG_GRADLE_PROJECT_")))


def _arm_env(source, home, root, gradle):
    invalid = [k for k in _external_keys(source) if k not in _EXTERNAL]
    if invalid:
        raise ValueError("remove custom Gradle/JVM inputs before comparing: " + ", ".join(invalid))
    env = {k: v for k, v in source.items() if k not in _EXTERNAL}
    return dict(env, GRADLE_USER_HOME=str(home), FRONTIER_AB_ROOT=str(root),
                FRONTIER_AB_GRADLE=str(gradle))


def _check_gradle_dist(gradle):
    binary = Path(gradle)
    if binary.name != "gradle" or binary.parent.name != "bin":
        raise ValueError("use the absolute executable from a trusted Gradle distribution (bin/gradle)")
    init_dir = binary.parent.parent / "init.d"
    if any(p.name.endswith((".gradle", ".gradle.kts")) for p in init_dir.glob("*")):
        raise ValueError("Gradle distribution contains an external init script")


def _daemon_snapshot(home):
    files = {}
    for path in (home / "daemon" / VERSION).glob("daemon-*.out.log"):
        if not _LOG_NAME.fullmatch(path.name) or path.is_symlink() or not path.is_file():
            raise ValueError("unexpected daemon log in the isolated Gradle home")
        state = path.stat()
        files[path] = (state.st_dev, state.st_ino, state.st_size)
    return files


def _daemon_delta(home, before):
    now = _daemon_snapshot(home)
    if before.keys() - now.keys():
        raise ValueError("a daemon log disappeared during the launch")
    found = []
    build_count = exec_count = 0
    for path, state in now.items():
        old = before.get(path, (*state[:2], 0))
        if old[:2] != state[:2] or old[2] > state[2]:
            raise ValueError("a daemon log was replaced or truncated")
        with path.open("rb") as stream:
            stream.seek(old[2])
            tail = stream.read().decode("utf-8", errors="replace")
        received, executing = list(_RECEIVED.finditer(tail)), list(_EXECUTING.finditer(tail))
        build_count += len(received)
        exec_count += len(executing)
        if len(received) == len(executing) == 1:
            start, execute = received[0], executing[0]
            pid = int(_LOG_NAME.fullmatch(path.name)[1])
            if execute.start() < start.end() or (
                    f",daemonRegistryDir={home / 'daemon'},pid={pid}," not in execute[2]):
                raise ValueError("daemon event does not match its private registry, PID or build order")
            stopped = _STOPPED.search(tail, execute.end()) is not None
            found.append(dict(build_id=start[1], daemon_uid=execute[1], daemon_pid=pid,
                              daemon_stopped=stopped))
    if build_count > 1 or exec_count > 1 or (build_count == exec_count == 1 and not found):
        raise ValueError("could not attribute exactly one build to one daemon")
    return found[0] if found else None


def _alive(pid):
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().rpartition(") ")[2].split()
    except FileNotFoundError:
        return False
    if not fields:
        raise ValueError("cannot read daemon process state")
    return fields[0] not in ("Z", "X")


def _wait_evidence(home, before, reuse):
    deadline = perf_counter() + 3
    while True:
        evidence = _daemon_delta(home, before)
        if evidence:
            running = _alive(evidence["daemon_pid"])
            if reuse and evidence["daemon_stopped"]:
                raise ValueError("B daemon stopped before reuse could be verified")
            if ((reuse and running) or
                    (not reuse and evidence["daemon_stopped"] and not running)):
                return evidence
        if perf_counter() >= deadline:
            raise ValueError("missing build/PID/lifecycle evidence for this launch")
        sleep(0.025)


def _invoke(args):
    root = Path(os.environ["FRONTIER_AB_ROOT"]).resolve()
    cache = Path(os.environ["GRADLE_USER_HOME"]).resolve()
    variant = os.environ["WORLDGEN_FRONTIER_VARIANT"]
    if root.name not in ("A", "B"):
        raise ValueError("missing isolated A or B treatment directory")
    reuse = root.name == "B"
    if _external_keys(os.environ):
        raise ValueError("unsanitized external Gradle/JVM input reached the launcher")
    argv, label = _gradle_argv(args, root, cache, variant, reuse)
    before = _daemon_snapshot(cache)
    start = perf_counter()
    status = subprocess.run([os.environ["FRONTIER_AB_GRADLE"], *argv]).returncode
    verified = perf_counter()
    row = dict(variant=variant, label=label, exit_code=status, seconds=verified - start,
               argv_sha256=sha256(json.dumps(_expected_argv(Path("<PROJECT>"))).encode()).hexdigest())
    try:
        if status == 0:
            try:
                row.update(_wait_evidence(cache, before, reuse))
            except (OSError, ValueError) as error:
                row["evidence_error"] = str(error)
                raise
    finally:
        row["evidence_seconds"] = perf_counter() - verified
        with (root / "launches.jsonl").open("a", encoding="utf-8") as out:
            out.write(json.dumps(row) + "\n")
    return status


def _log(argv, log, env=None, timeout=None):
    started = perf_counter()
    with log.open("xb") as out:
        subprocess.run(argv, cwd=ROOT, env=env, stdout=out, stderr=subprocess.STDOUT, check=True, timeout=timeout)
    return perf_counter() - started


def _check_launches(rows, reuse):
    expected = [(variant, label, 0) for variant in VARIANTS for label in LABELS]
    if [(r["variant"], r["label"], r["exit_code"]) for r in rows] != expected:
        raise ValueError("not exactly four successful Frontier launches in the expected order")
    if (any("evidence_error" in r for r in rows) or
            len({r.get("build_id") for r in rows}) != 4 or any(not r.get("build_id") for r in rows) or
            any(not r.get("daemon_pid") or not r.get("daemon_uid") or not r.get("argv_sha256") for r in rows) or
            len({r["argv_sha256"] for r in rows}) != 1 or
            any(r.get("daemon_stopped") is not (not reuse) for r in rows)):
        raise ValueError("missing or inconsistent command, build or lifecycle evidence")
    expected_pids = 1 if reuse else 4
    if (len({r["daemon_pid"] for r in rows}) != expected_pids or
            len({r["daemon_uid"] for r in rows}) != expected_pids):
        raise ValueError("daemon reuse/isolation not verified")


def _samples(root):
    return {(variant, label): json.dumps(json.loads((root / variant / "evidence" / f"{label}.json").read_text()), sort_keys=True)
            for variant in VARIANTS for label in LABELS}


def _write_wrapper(wrapper):
    wrapper.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} -B -m {_DRIVER} __invoke "$@"\n')
    wrapper.chmod(0o700)


def _cleanup(gradle, home, root, env):
    if not (home / "daemon" / VERSION).is_dir():
        return 0
    started = perf_counter()
    _log([gradle, "--offline", "--stop"], root / "daemon-stop.log", env, timeout=60)
    deadline = perf_counter() + 3
    pids = [int(_LOG_NAME.fullmatch(path.name)[1]) for path in _daemon_snapshot(home)]
    while any(_alive(pid) for pid in pids):
        if perf_counter() >= deadline:
            raise ValueError("an isolated daemon still runs after --stop")
        sleep(0.025)
    return perf_counter() - started


def _run_phases(commands, root, env, gradle, home, reuse):
    started, cleanup, primary = perf_counter(), 0, None
    try:
        phases = [_log(argv, root / f"phase-{i:02d}.log", env) for i, argv in enumerate(commands)]
    except BaseException as error:
        primary = error
        raise
    finally:
        if reuse:
            try:
                cleanup = _cleanup(gradle, home, root, env)
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                if primary is None:
                    raise
                detail = f"Additionally, daemon cleanup failed: {error}"
                primary.add_note(detail)
                try:
                    (root / "cleanup-error.log").write_text(detail + "\n")
                except OSError as detail_error:
                    primary.add_note(f"Could not log cleanup separately: {detail_error}")
    return perf_counter() - started, cleanup, phases


def _arm(spec, gradle, seed, digest):
    home, wrapper = Path(spec["home"]), Path(spec["wrapper"])
    root = wrapper.parent
    root.mkdir()
    started = perf_counter()
    shutil.copytree(seed, home / "caches")
    if _digest(home / "caches") != digest:
        raise ValueError("copied dependency seed differs")
    prep = perf_counter() - started
    env = _arm_env(os.environ, home, root, gradle)
    _write_wrapper(wrapper)
    _log([gradle, "--version"], root / "version.log", env, timeout=60)
    if not re.search(rf"(?m)^Gradle {re.escape(VERSION)}\s*$", (root / "version.log").read_text()):
        raise ValueError(f"expected Gradle {VERSION}; see {root / 'version.log'}")
    elapsed, cleanup, phases = _run_phases(spec["commands"], root, env, gradle, home, spec["daemon"])
    launches = [json.loads(line) for line in (root / "launches.jsonl").read_text().splitlines()]
    _check_launches(launches, spec["daemon"])
    return dict(arm=spec["arm"], elapsed_seconds=elapsed, cleanup_seconds=cleanup,
                dependency_copy_verify_seconds=prep, phase_seconds=phases, launches=launches,
                daemon_log_count=len(_daemon_snapshot(home)))


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["__invoke"]:
        try:
            return _invoke(argv[1:])
        except (KeyError, OSError, ValueError) as error:
            print(f"Frontier launcher error: {error}", file=sys.stderr)
            return 2
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new directory outside the repository")
    parser.add_argument("--order", choices=("AB", "BA"), default="AB")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--seed-home", type=Path, help="trusted, static dependency-only Gradle snapshot")
    parser.add_argument("--gradle", default="gradle", help=f"local Gradle {VERSION} executable")
    args = parser.parse_args(argv)
    output = args.output.resolve()
    try:
        if not _disjoint(output, ROOT):
            raise ValueError("output must be separate from the checkout")
        specs = plan(output, args.order)
        if not args.execute:
            print(json.dumps({"executed": False, "order": args.order, "arms": specs}, indent=2))
            return 0
        if sys.platform != "linux" or Path.cwd().resolve() != ROOT:
            raise ValueError("execute only on Linux from the trusted checkout root")
        if args.seed_home is None:
            raise ValueError("--execute requires a preprepared local --seed-home")
        seed = args.seed_home.resolve()
        if not _disjoint(output, seed):
            raise ValueError("seed and output must be separate")
        gradle = shutil.which(args.gradle)
        if not gradle:
            raise ValueError("local Gradle executable not found")
        gradle = str(Path(gradle).resolve())
        _check_gradle_dist(gradle)
        _arm_env(os.environ, output, output, gradle)
        output.mkdir()
        started = perf_counter()
        digest = _snapshot(seed, output / "seed")
        snapshot_seconds = perf_counter() - started
        arms = [_arm(spec, gradle, output / "seed", digest) for spec in specs]
        if len({row["argv_sha256"] for arm in arms for row in arm["launches"]}) != 1:
            raise ValueError("arguments differ between arms after normalization")
        if _samples(output / "A") != _samples(output / "B"):
            raise ValueError("candidate/control evidence differs between arms; screening is inconclusive")
        result = dict(executed=True, evidence_equal=True, order=args.order, dependency_seed_sha256=digest,
                      seed_snapshot_seconds=snapshot_seconds,
                      removed_external_inputs=[key for key in _EXTERNAL if os.environ.get(key)],
                      platform=platform.platform(),
                      image={key: os.environ.get(key) for key in ("ImageOS", "ImageVersion")}, arms=arms)
        (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
        print(json.dumps(result, indent=2))
        return 0
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        notes = "".join(f"\n{note}" for note in getattr(error, "__notes__", ()))
        parser.exit(2, f"Frontier comparison not validated: {error}; see {output}{notes}\n")


if __name__ == "__main__":
    sys.exit(main())
