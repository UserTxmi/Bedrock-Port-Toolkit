"""Stage or check the Hinge visibility GameTests. Does not start the game."""
import argparse
import json
from pathlib import Path
import shutil
from xml.etree import ElementTree

from bedrock_port.structure_codec import JavaState, encode_java_structure


ASSETS = Path(__file__).resolve().parent
MOD = "bedrock_port_gametest"
CASES = ("reacquire_after_occlusion", "never_acquire_behind_wall")
ORIGINAL_GOALS = {"retaliation": 80, "player_look": 140, "idle_look": 600}
ORIGINAL_JAVA = (ASSETS.parent / "behavior_probe_assets/gametest/java"
                 / "bedrockport/behaviorprobe/BehaviorTests.java")
BUILD_FILES = ("build.gradle", "settings.gradle", "gradle.properties")


def _cases(combined):
    new = dict.fromkeys(CASES, 100)
    return {**ORIGINAL_GOALS, **new} if combined else new


def _json(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")


def prepare(candidate, output, combined=False):
    candidate, output = candidate.resolve(), output.resolve()
    if output.is_relative_to(candidate) or candidate.is_relative_to(output):
        raise ValueError("candidate and output must be disjoint")
    if not all((candidate / p).is_file() for p in BUILD_FILES[:2]) or not (candidate / "src").is_dir():
        raise ValueError("expected a trusted generated Fabric project")
    output.mkdir()
    project = output / "project"
    project.mkdir()
    for name in BUILD_FILES:
        if (candidate / name).exists():
            shutil.copyfile(candidate / name, project / name)
    shutil.copytree(candidate / "src", project / "src")
    overlay = output / "overlay"
    java = overlay / "java"
    java.mkdir(parents=True)
    shutil.copyfile(ASSETS / "TargetVisibility.java", java / "TargetVisibility.java")
    shutil.copyfile(ASSETS / "overlay.gradle", overlay / "overlay.gradle")
    resources = overlay / "resources"
    entrypoints = ["bedrockport.mobcontrol.TargetVisibility"]
    if combined:
        shutil.copyfile(ORIGINAL_JAVA, java / "BehaviorTests.java")
        entrypoints.insert(0, "bedrockport.behaviorprobe.BehaviorTests")
    _json(resources / "fabric.mod.json", {
        "schemaVersion": 1, "id": MOD, "version": "1.0.0", "environment": "server",
        "entrypoints": {"main": entrypoints},
        "depends": {"fabric-gametest-api-v1": "*"},
    })
    data = resources / "data" / MOD
    for case, ticks in _cases(combined).items():
        _json(data / f"test_instance/{case}.json", {
            "type": "minecraft:function", "function": f"{MOD}:{case}",
            "environment": "minecraft:default", "structure": f"{MOD}:arena", "max_ticks": ticks,
        })
    structure = data / "structure/arena.nbt"
    structure.parent.mkdir()
    structure.write_bytes(encode_java_structure(
        (15, 6, 13), [JavaState("minecraft:stone")], [((x, 0, z), 0) for x in range(15) for z in range(13)]))


def check(results_xml, combined=False):
    root = ElementTree.parse(results_xml).getroot()
    rows = root.findall("./testsuite/testcase")
    expected = {f"{MOD}:{name}" for name in _cases(combined)}
    if root.tag != "testsuite" or len(rows) != len(expected) or {r.get("name") for r in rows} != expected:
        raise ValueError(f"expected the {len(expected)} named Hinge results exactly once")
    for row in rows:
        if any(node.tag in {"error", "failure", "skipped"} for node in row):
            raise ValueError(f"GameTest did not pass: {row.get('name')}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    stage = commands.add_parser("prepare")
    stage.add_argument("candidate", type=Path)
    stage.add_argument("output", type=Path)
    report = commands.add_parser("check")
    report.add_argument("results_xml", type=Path)
    for command in (stage, report):
        command.add_argument("--combined", action="store_true",
                             help="also require the three original Hinge observation/retaliation cases")
    args = parser.parse_args()
    if args.command == "prepare":
        prepare(args.candidate, args.output, args.combined)
    else:
        check(args.results_xml, args.combined)


if __name__ == "__main__":
    main()
