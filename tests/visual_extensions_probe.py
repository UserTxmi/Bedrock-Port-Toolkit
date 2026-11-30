"""Build the original Prism RP, run the native Fabric client, or check its evidence."""
import argparse
import json
import math
from pathlib import Path
import shutil
import sys

from tests.entity_client_probe import rgba_png, run


_ASSETS = Path(__file__).resolve().with_name("visual_extensions_assets")


def build(output):
    if output.exists():
        raise ValueError("destination already exists")
    shutil.copytree(_ASSETS / "rp", output)

    def pixel(x, y):
        if 8 <= x < 14 and 7 <= y < 12:
            return b"\xff\x10\x10\xff"
        if 24 <= x < 32 and 17 <= y < 23:
            return b"\x10\xff\xff\xff"
        return b"\x00\x00\x00\x00"

    texture = output / "textures/entity/prism.png"
    texture.parent.mkdir(parents=True)
    texture.write_bytes(rgba_png(64, 32, pixel))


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
        # One 10-tick wrap in the later two windows. Interpolating 4*S to 8*S
        # over ten ticks gives (4 + 8t)*S, with S evaluated at the current t.
        t = (age - (10 if nominal >= 10 else 0)) / 20
        x = -1 - (4 + 8 * t) * math.sin(2 * math.pi * t)
        y = -8 - 2 * math.cos(math.pi * age / 10)
        for name, expected in (("root", (x, y, 0)), ("tip", (x - 4, y - 2, 0)),
                               ("tip_axis", (0.8, 0.6, 0))):
            actual = sample.get(name)
            if not isinstance(actual, list) or len(actual) != len(expected) or not all(
                type(a) in (int, float) and abs(a - b) <= 0.002 for a, b in zip(actual, expected)
            ):
                raise ValueError(f"{name} pose differs at age {age}")
    frame = report.get("frame")
    if not isinstance(frame, dict) or any(type(frame.get(k)) is not int or frame[k] < 0
            for k in ("before_red", "before_cyan", "red", "cyan", "red_x", "cyan_x", "red_y", "cyan_y")):
        raise ValueError("missing or invalid framebuffer evidence")
    if frame["before_red"] or frame["before_cyan"]:
        raise ValueError("framebuffer control contains marker pixels")
    if min(frame["red"], frame["cyan"]) < 24:
        raise ValueError("framebuffer is missing marker pixels")
    # On the visible north quad, negative spans put low atlas U at screen
    # right and low atlas V at screen bottom for the fixed camera.
    if frame["red_x"] - frame["cyan_x"] < 6:
        raise ValueError("framebuffer signed U marker order differs")
    if frame["red_y"] - frame["cyan_y"] < 6:
        raise ValueError("framebuffer signed V marker order differs")
    print("visual extensions probe: two-clock poses and signed UVs verified")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("build", help="write Prism's resource pack to a new directory").add_argument("output", type=Path)
    modes.add_parser("check", help="check the client report without launching Minecraft").add_argument("report", type=Path)
    runner = modes.add_parser("run", help="copy a trusted generated Prism project and run the client offline")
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
            run(args.candidate.resolve(), args.output.resolve(), args.cache.resolve(), args.gradle, args.entity,
                verify=check, prism=True)
    except (OSError, ValueError) as error:
        print(f"visual extensions probe: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
