"""Prepare isolated five-case and static-client probes for ordinary Hinge convert."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
from zipfile import ZipFile

from bedrock_port.mob_fragment import MOB_PACKAGE
from bedrock_port.structure_codec import JavaState, encode_java_structure
from tests import auto_mob_probe, behavior_probe


_ID = "behavior_probe:hinge"
_TEXTURE = "assets/bedrock_port_generated/textures/entity/preview.png"


def prepare(root):
    if root.exists():
        raise ValueError("destination already exists")
    source, project, overlay = (root / part for part in ("input", "converted", "server-overlay"))
    behavior_probe.build(source)
    run = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", "convert", str(source), str(project)],
                          stdout=subprocess.PIPE, check=False)
    if run.returncode:
        raise ValueError(f"ordinary convert failed: {run.returncode}")
    report = json.loads(run.stdout)
    if [(e["type"], e["id"]) for e in report["emitted"]] != [("entity", _ID)]:
        raise ValueError("ordinary convert did not emit exactly the original Hinge entity")
    (root / "conversion.json").write_bytes(run.stdout)
    shutil.copytree(behavior_probe._ASSETS / "gametest", overlay)
    data = overlay / "resources/data" / behavior_probe._MOD
    for name, ticks in behavior_probe._CASES.items():
        identifier = f"{behavior_probe._MOD}:{name}"
        behavior_probe._json(data / f"test_instance/{name}.json", {"type": "minecraft:function",
            "function": identifier, "environment": "minecraft:default", "structure": f"{behavior_probe._MOD}:arena",
            "max_ticks": ticks})
    arena = data / "structure/arena.nbt"
    arena.parent.mkdir(parents=True)
    arena.write_bytes(encode_java_structure((15, 6, 13), [JavaState("minecraft:stone")],
        [((x, 0, z), 0) for x in range(15) for z in range(13)]))


def check_artifact(root, jar):
    with ZipFile(jar) as archive:
        names = archive.namelist()
        for path in (_TEXTURE, "assets/bedrock_port_generated/entity/preview.json", "fabric.mod.json",
                     "bedrockport/generated/GeneratedMod.class",
                     *(f"{MOB_PACKAGE.replace('.', '/')}/{name}.class" for name in
                       ("PreviewMod", "PreviewClient", "PreviewModel", "PreviewFaces", "ExactTargetGoal"))):
            if names.count(path) != 1:
                raise ValueError(f"ordinary artifact must contain exactly one {path}")
        if any(name.startswith("bedrockport/gametest/") for name in names):
            raise ValueError("production jar contains GameTest overlay classes")
        mod = json.loads(archive.read("fabric.mod.json"))
        if (mod.get("id") != "bedrock_port_generated"
                or mod.get("entrypoints") != {"main": ["bedrockport.generated.GeneratedMod"],
                                              "client": [f"{MOB_PACKAGE}.PreviewClient"]}):
            raise ValueError("not the ordinary Hinge artifact")
        if archive.read(_TEXTURE) != (root / "input/rp/textures/entity/hinge.png").read_bytes():
            raise ValueError("packaged texture is not the source texture")
        if json.loads(archive.read("assets/bedrock_port_generated/entity/preview.json"))["clip"] is not None:
            raise ValueError("packaged Hinge isn't static")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("prepare").add_argument("root", type=Path)
    checker = commands.add_parser("check")
    for name in ("root", "jar", "server", "client"):
        checker.add_argument(name, type=Path)
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            prepare(args.root.resolve())
        else:
            check_artifact(args.root, args.jar)
            behavior_probe.check(args.server)
            auto_mob_probe._check_draws(args.client, "static")
            print("ordinary Hinge: exact texture artifact and three static draws verified")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"ordinary Hinge probe: {exc}\n")


if __name__ == "__main__":
    main()
