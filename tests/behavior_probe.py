"""Build original Hinge mob packs or run/check their Minecraft Java GameTests."""
import argparse
import json
import os
from pathlib import Path
import shutil
import sys
from xml.etree import ElementTree

from bedrock_port.structure_codec import JavaState, encode_java_structure
from tests.entity_client_probe import build as build_visuals
from tests.worldgen_probe import _gradle


_ASSETS = Path(__file__).resolve().with_name("behavior_probe_assets")
_MOD = "bedrock_port_gametest"
_CASES = {"physical": 20, "pursuit": 180, "player_excluded": 80, "wheat": 100, "empty_hand": 100}
_GOAL_CASES = {"retaliation": 80, "player_look": 140, "idle_look": 600}
_PACK_UUID = "c2869bc5-0689-47df-9aa6-3978bec32d1b"


def _json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def build(output, goals=False):
    if output.exists() or output.is_symlink():
        raise ValueError("destination already exists")
    build_visuals(output / "rp")
    # Hinge's authored slide interpolates the same poses as the preview fixture,
    # but the functional converter only binds a positive-duration locomotion loop.
    animation = output / "rp/animations/hinge.animation.json"
    document = json.loads(animation.read_bytes())
    document["animations"]["animation.hinge_probe.slide"]["loop"] = True
    _json(animation, document)
    version = [1, 0, 0]
    for kind, header_id, module_id, module_type in (
        ("rp", _PACK_UUID, "09167439-20d4-4684-9ef2-b57cd0de76f8", "resources"),
        ("bp", "eda65918-968a-4c28-8aec-0e6a891f4a97", "235e4efd-7ae6-4ada-9d9a-bd7f086890de", "data"),
    ):
        manifest = {"format_version": 2, "header": {"name": f"Hinge behavior probe {kind}",
            "description": "Original synthetic test fixture", "uuid": header_id, "version": version,
            "min_engine_version": [1, 21, 110]},
            "modules": [{"type": module_type, "uuid": module_id, "version": version}]}
        if kind == "bp":
            manifest["dependencies"] = [{"uuid": _PACK_UUID, "version": version}]
        _json(output / kind / "manifest.json", manifest)
    for relative in ("bp/entities/hinge.json", "rp/entity/hinge.entity.json"):
        dest = output / relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        source = _ASSETS / relative
        if goals and relative.startswith("bp/"):
            source = _ASSETS / "bp/goals.json"
        shutil.copy2(source, dest)


def check(path, goals=False):
    try:
        report = ElementTree.parse(path).getroot()
    except (OSError, ElementTree.ParseError) as error:
        raise ValueError("missing or invalid GameTest results") from error
    # 26.3's JUnitLikeTestReporter uses an outer testsuite (singular).
    rows = report.findall("./testsuite/testcase") if report.tag == "testsuite" else []
    cases, count = (_GOAL_CASES, "three") if goals else (_CASES, "five")
    if sorted(row.get("name", "") for row in rows) != sorted(f"{_MOD}:{case}" for case in cases):
        raise ValueError(f"expected exactly {count} named GameTest results")
    for row in rows:
        if any(child.tag in {"failure", "error", "skipped"} for child in row):
            raise ValueError(f"GameTest did not pass: {row.attrib['name'].split(':', 1)[1]}")
    print(f"behavior probe: {count} native GameTests passed")


def run(candidate, output, cache, gradle, goals=False):
    if not all((candidate / name).is_file() for name in ("build.gradle", "settings.gradle")) or not (
            candidate / "src").is_dir():
        raise ValueError("generated Fabric project is not ready")
    if output.exists() or output.is_symlink():
        raise ValueError("destination already exists")
    roots = (candidate, output, cache)
    if any(a.is_relative_to(b) or b.is_relative_to(a) for i, a in enumerate(roots) for b in roots[i + 1:]):
        raise ValueError("project, output and cache must be separate directory trees")
    if not (cache / "caches").is_dir():
        raise ValueError("--cache must be a prewarmed disposable Gradle user home")
    executable = shutil.which(gradle)
    if executable is None:
        raise ValueError(f"Gradle executable not found: {gradle}")
    project = output / "project"
    project.mkdir(parents=True)
    for name in ("build.gradle", "settings.gradle", "gradle.properties"):
        if (candidate / name).is_file():
            shutil.copy2(candidate / name, project / name)
    shutil.copytree(candidate / "src", project / "src")
    overlay = output / "overlay"
    shutil.copytree(_ASSETS / "gametest", overlay)
    resources = overlay / "resources"
    data = resources / "data" / _MOD
    for name, ticks in (_GOAL_CASES if goals else _CASES).items():
        _json(data / f"test_instance/{name}.json", {"type": "minecraft:function", "function": f"{_MOD}:{name}",
            "environment": "minecraft:default", "structure": f"{_MOD}:arena", "max_ticks": ticks})
    arena = data / "structure/arena.nbt"
    arena.parent.mkdir(parents=True)
    arena.write_bytes(encode_java_structure((15, 6, 13), [JavaState("minecraft:stone")],
        [((x, 0, z), 0) for x in range(15) for z in range(13)]))
    report = output / "results.xml"
    command = [str(Path(executable).resolve()), "--offline", "--no-daemon", "--max-workers=2",
               "--console=plain", "-p", str(project), "-I", str(overlay / "overlay.gradle"),
               "-Dorg.gradle.jvmargs=-Xmx1g", "-Pfabric.loom.disableObfuscation=true",
               "-Porg.gradle.java.installations.auto-download=false",
               "-Porg.gradle.java.installations.auto-detect=false", "runGameTest"]
    env = dict(os.environ, GRADLE_USER_HOME=str(cache), BEHAVIOR_PROBE_ASSETS=str(overlay),
               BEHAVIOR_PROBE_REPORT=str(report))
    _gradle(command, output / "server.log", env)
    check(report, goals)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    builder = modes.add_parser("build", help="write the linked original Bedrock pack pair")
    builder.add_argument("output", type=Path)
    checker = modes.add_parser("check", help="check named GameTest results without launching Minecraft")
    checker.add_argument("report", type=Path)
    runner = modes.add_parser("run", help="run server GameTests on a trusted generated mob project offline")
    for command in (builder, checker, runner):
        command.add_argument("--goals", action="store_true", help="select the observation and retaliation fixture")
    runner.add_argument("candidate", type=Path)
    runner.add_argument("output", type=Path)
    runner.add_argument("--cache", type=Path, required=True)
    runner.add_argument("--gradle", default="gradle")
    args = parser.parse_args()
    try:
        if args.mode == "build":
            build(args.output.resolve(), args.goals)
        elif args.mode == "check":
            check(args.report.resolve(), args.goals)
        else:
            run(args.candidate.resolve(), args.output.resolve(), args.cache.resolve(), args.gradle, args.goals)
    except (OSError, ValueError) as error:
        print(f"behavior probe: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
