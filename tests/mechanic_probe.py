"""Stage the Star Cracker fixture and independent Minecraft Java 26.3 oracle."""
import argparse
import json
from pathlib import Path
import re
import shutil
import sys
from xml.etree import ElementTree

from bedrock_port.structure_codec import JavaState, encode_java_structure


_ASSETS = Path(__file__).resolve().with_name("mechanic_probe_assets")
_MOD = "bedrock_port_gametest"
_CASES = ("completion", "cancelled", "other_food")
_EXPECTATIONS = {"item": "mechanic_probe:star_cracker", "effect": "minecraft:night_vision",
                 "duration": 137, "amplifier": 1, "particles": True, "use_ticks": 25, "nutrition": 3}
_ID = re.compile(r"[a-z0-9_.-]+:[a-z0-9_./-]+")


def _new(output):
    if output.exists() or output.is_symlink():
        raise ValueError("destination already exists")


def build(output):
    _new(output)
    shutil.copytree(_ASSETS / "fixture", output)


def _json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _expectations(path):
    if path is None:
        return _EXPECTATIONS
    try:
        data = json.loads(path.read_bytes())
    except (OSError, UnicodeError, ValueError) as error:
        raise ValueError("invalid oracle expectations") from error
    if (not isinstance(data, dict) or data.keys() - {"tag"} != _EXPECTATIONS.keys()
            or any(type(data[k]) is not type(v) for k, v in _EXPECTATIONS.items())
            or any(not _ID.fullmatch(data[k]) for k in ("item", "effect"))
            or not 1 <= data["duration"] <= 2**31 - 1 or not 0 <= data["amplifier"] <= 255
            or not 3 <= data["use_ticks"] <= 1200 or not 0 <= data["nutrition"] <= 20
            or ("tag" in data and (not isinstance(data["tag"], str) or not data["tag"]))):
        raise ValueError("invalid oracle expectations")
    return data


def _cases(tagged):
    return (*_CASES, "untagged") if tagged else _CASES


def prepare(candidate, output, expectations):
    if not all((candidate / name).is_file() for name in ("build.gradle", "settings.gradle")) or not (
            candidate / "src").is_dir():
        raise ValueError("generated Fabric project is not ready")
    if output.is_relative_to(candidate) or candidate.is_relative_to(output):
        raise ValueError("project and output must be separate directory trees")
    _new(output)
    data = _expectations(expectations)
    project = output / "project"
    project.mkdir(parents=True)
    for name in ("build.gradle", "settings.gradle", "gradle.properties"):
        if (candidate / name).is_file():
            shutil.copy2(candidate / name, project / name)
    shutil.copytree(candidate / "src", project / "src")
    overlay = output / "overlay"
    shutil.copytree(_ASSETS / "gametest", overlay)
    resources = overlay / "resources"
    _json(resources / "mechanic-probe-expectations.json", data)
    tests = resources / "data" / _MOD
    for name in _cases("tag" in data):
        _json(tests / f"test_instance/{name}.json", {"type": "minecraft:function", "function": f"{_MOD}:{name}",
            "environment": "minecraft:default", "structure": f"{_MOD}:arena",
            "max_ticks": max(data["use_ticks"], 32) + 30})
    arena = tests / "structure/arena.nbt"
    arena.parent.mkdir()
    arena.write_bytes(encode_java_structure((5, 4, 5), [JavaState("minecraft:stone")],
        [((x, 0, z), 0) for x in range(5) for z in range(5)]))


def check(path, tagged):
    try:
        report = ElementTree.parse(path).getroot()
    except (OSError, ElementTree.ParseError) as error:
        raise ValueError("missing or invalid GameTest results") from error
    rows = report.findall("./testsuite/testcase") if report.tag == "testsuite" else []
    if sorted(row.get("name", "") for row in rows) != sorted(f"{_MOD}:{case}" for case in _cases(tagged)):
        raise ValueError("expected exactly the named GameTest results")
    for row in rows:
        if any(child.tag in {"failure", "error", "skipped"} for child in row):
            raise ValueError(f"GameTest did not pass: {row.attrib['name'].split(':', 1)[1]}")
    print(f"mechanic probe: {len(rows)} native GameTests passed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("build", help="write the original Bedrock fixture without executing its script").add_argument(
        "output", type=Path)
    stage = commands.add_parser("prepare", help="copy a trusted generated project and stage an independent GameTest")
    stage.add_argument("candidate", type=Path)
    stage.add_argument("output", type=Path)
    stage.add_argument("--expectations", type=Path, help="source-derived JSON oracle for a private run")
    report = commands.add_parser("check", help="require every named native result to pass")
    report.add_argument("report", type=Path)
    report.add_argument("--tagged", action="store_true", help="also require the untagged negative control")
    args = parser.parse_args()
    try:
        if args.command == "build":
            build(args.output)
        elif args.command == "prepare":
            prepare(args.candidate.resolve(), args.output.parent.resolve() / args.output.name, args.expectations)
        else:
            check(args.report, args.tagged)
    except (OSError, ValueError) as error:
        print(f"mechanic probe: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
