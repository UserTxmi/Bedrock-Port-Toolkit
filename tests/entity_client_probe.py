"""Build the original Hinge RP, run the native Fabric client, or check its evidence."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import struct
import sys
import zlib

from tests.worldgen_probe import _gradle


_ASSETS = Path(__file__).resolve().with_name("entity_client_assets")


def _texture():
    # Nonoverlapping box-UV nets: the body is red and the off-center tip cyan.
    def pixel(x, y):
        if 2 <= x < 22 and 3 <= y < 17:
            return b"\xff\x10\x10\xff"
        if 30 <= x < 46 and 6 <= y < 15:
            return b"\x10\xff\xff\xff"
        return b"\x00\x00\x00\x00"

    return rgba_png(64, 32, pixel)


def rgba_png(width, height, pixel):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    raw = b"".join(b"\0" + b"".join(pixel(x, y) for x in range(width)) for y in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">2I5B", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def build(output):
    if output.exists():
        raise ValueError("destination already exists")
    shutil.copytree(_ASSETS / "rp", output)
    texture = output / "textures/entity/hinge.png"
    texture.parent.mkdir(parents=True)
    texture.write_bytes(_texture())


def check(path):
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError("missing or invalid client evidence") from error
    if not isinstance(report, dict):
        raise ValueError("missing or invalid client evidence")
    samples = report.get("samples")
    if not isinstance(samples, list) or len(samples) != 3:
        raise ValueError("expected three draw samples")
    for nominal, sample in zip((2, 10, 18), samples):
        age = sample.get("age") if isinstance(sample, dict) else None
        if type(age) not in (float, int) or not nominal <= age < nominal + 2:
            raise ValueError("unexpected draw sample age")
        # Direct arithmetic from hand-authored RP; do not import the converters.
        # Model-space basis (-x,-y,z), root pivot (1,8,0), tip delta (5,3,2).
        root = (-1 - 4 * age / 20, -8 - 2 * age / 20, 3 * age / 20)
        tip = (root[0] - 5, root[1] - 3, root[2] + 2)
        for name, expected in (("root", root), ("tip", tip), ("tip_axis", (0.8, 0.6, 0))):
            actual = sample.get(name)
            if not isinstance(actual, list) or len(actual) != len(expected) or not all(
                type(a) in (int, float) and abs(a - b) <= 0.002 for a, b in zip(actual, expected)
            ):
                raise ValueError(f"{name} pose differs at age {age}")
    frame = report.get("frame")
    if not isinstance(frame, dict) or any(type(frame.get(k)) is not int or frame[k] < 0
            for k in ("before_red", "before_cyan", "red", "cyan", "red_x", "cyan_x")):
        raise ValueError("missing or invalid framebuffer evidence")
    if frame["before_red"] or frame["before_cyan"]:
        raise ValueError("framebuffer control contains marker pixels")
    if min(frame["red"], frame["cyan"]) < 24:
        raise ValueError("framebuffer is missing marker pixels")
    if frame["red_x"] - frame["cyan_x"] < 6:
        raise ValueError("framebuffer marker order differs")
    print("entity client probe: poses and framebuffer verified")


def run(candidate, output, cache, gradle, entity, *, verify=check, prism=False):
    if not all((candidate / name).is_file() for name in ("build.gradle", "settings.gradle")) or not (
            candidate / "src").is_dir():
        raise ValueError("generated Fabric project is not ready")
    if output.exists():
        raise ValueError("destination already exists")
    roots = (candidate, output, cache)
    if any(a.is_relative_to(b) or b.is_relative_to(a) for i, a in enumerate(roots) for b in roots[i + 1:]):
        raise ValueError("project, output and cache must be separate directory trees")
    if not (cache / "caches").is_dir():
        raise ValueError("--cache must be a prewarmed disposable Gradle user home")
    if not re.fullmatch(r"[a-z0-9_.-]+:[a-z0-9_./-]+", entity):
        raise ValueError("--entity must be a namespaced entity identifier")
    executable = shutil.which(gradle)
    if executable is None:
        raise ValueError(f"Gradle executable not found: {gradle}")
    project = output / "project"
    project.mkdir(parents=True)
    for name in ("build.gradle", "settings.gradle", "gradle.properties"):
        if (candidate / name).is_file():
            shutil.copy2(candidate / name, project / name)
    shutil.copytree(candidate / "src", project / "src")
    report = output / "observed.json"
    command = [str(Path(executable).resolve()), "--offline", "--no-daemon", "--max-workers=2",
               "--console=plain", "-p", str(project), "-I", str(_ASSETS / "overlay.gradle"),
               "-Dorg.gradle.jvmargs=-Xmx1g", "-Pfabric.loom.disableObfuscation=true",
               "-Porg.gradle.java.installations.auto-download=false",
               "-Porg.gradle.java.installations.auto-detect=false", "runClient"]
    env = dict(os.environ, GRADLE_USER_HOME=str(cache), ENTITY_PROBE_ASSETS=str(_ASSETS),
               ENTITY_PROBE_REPORT=str(report), ENTITY_PROBE_ID=entity)
    env["ENTITY_PROBE_PRISM"] = "true" if prism else "false"
    _gradle(command, output / "client.log", env)
    if not report.is_file():
        raise ValueError(f"client produced no evidence; see {output / 'client.log'}")
    verify(report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("build", help="write the original resource pack to a new directory").add_argument(
        "output", type=Path)
    modes.add_parser("check", help="check the client report without launching Minecraft").add_argument(
        "report", type=Path)
    runner = modes.add_parser("run", help="copy a trusted generated project and run the client offline")
    runner.add_argument("candidate", type=Path)
    runner.add_argument("output", type=Path)
    runner.add_argument("--cache", type=Path, required=True)
    runner.add_argument("--gradle", default="gradle")
    runner.add_argument("--entity", required=True, help="generated entity's namespaced registry ID")
    args = parser.parse_args()
    try:
        if args.mode == "build":
            build(args.output.resolve())
        elif args.mode == "check":
            check(args.report.resolve())
        else:
            run(args.candidate.resolve(), args.output.resolve(), args.cache.resolve(), args.gradle, args.entity)
    except (OSError, ValueError) as error:
        print(f"entity client probe: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
