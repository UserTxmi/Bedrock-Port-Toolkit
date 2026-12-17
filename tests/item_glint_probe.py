"""Prepare and check a Pixel Kiln native client capture (see item_glint_assets/README.md)."""
import argparse
import json
from pathlib import Path
import shutil
import sys


SIDE, COUNT = 64, 5
HEADER = f"P6\n{SIDE} {SIDE}\n255\n".encode("ascii")
LABELS = ("chip", "positive", "removed", "bright")


def prepare(candidate, output):
    """Copy a trusted generated project after checking that the models use the same pixels."""
    if candidate.is_relative_to(output) or output.is_relative_to(candidate):
        raise ValueError("project and evidence must be separate directory trees")
    if output.exists():
        raise ValueError("evidence directory already exists")
    assets = candidate / "src/generated/main/resources/assets/pixelkiln"
    pngs = []
    for name in ("chip", "bright"):
        model = f"pixelkiln:item/{name}"
        for folder, expected in (("items", {"model": {"type": "minecraft:model", "model": model}}),
                                 ("models/item", {"parent": "minecraft:item/generated", "textures": {"layer0": model}})):
            if json.loads((assets / folder / f"{name}.json").read_bytes()) != expected:
                raise ValueError(f"unexpected Pixel Kiln model for {name}")
        texture = assets / f"textures/item/{name}.png"
        if texture.with_suffix(".png.mcmeta").exists():
            raise ValueError("animated texture metadata invalidates the static-icon control")
        pngs.append(texture.read_bytes())
    if pngs[0] != pngs[1] or not pngs[0].startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("chip and bright must use byte-identical PNGs")
    for name in ("settings.gradle", "build.gradle"):
        if not (candidate / name).is_file():
            raise ValueError(f"missing {name}")
    project = output / "project"
    project.mkdir(parents=True)
    for name in ("build.gradle", "settings.gradle", "gradle.properties"):
        if (candidate / name).is_file():
            shutil.copy2(candidate / name, project / name)
    shutil.copytree(candidate / "src", project / "src")


def _read(path):
    # Only the capture adapter's canonical, bounded P6 format is accepted.
    with path.open("rb") as stream:
        data = stream.read(len(HEADER) + SIDE * SIDE * 3 + 1)
    if not data.startswith(HEADER) or len(data) != len(HEADER) + SIDE * SIDE * 3:
        raise ValueError(f"invalid framebuffer crop: {path.name}")
    rgb = data[len(HEADER):]
    return list(zip(rgb[0::3], rgb[1::3], rgb[2::3]))


def _distance(p, q):
    return max(abs(a - b) for a, b in zip(p, q))


def _require_stable(frame, base, region, label):
    changed = [i for i in region if _distance(frame[i], base[i]) > 8]
    if len(changed) > len(region) // 100:
        x, y = zip(*((i % SIDE, i // SIDE) for i in changed))
        raise ValueError(
            f"inconclusive: camera or background changed at {label}: "
            f"{len(changed)}/{len(region)} pixels differ (limit {len(region) // 100}); "
            f"bounds x={min(x)}..{max(x)}, y={min(y)}..{max(y)}"
        )


def _scores(frames, base, mask):
    # Blue-minus-green relative to the same ordinary pixel isolates the purple
    # layer from scalar luminance changes on this known orange, static icon.
    shifts = [[(f[i][2] - base[i][2]) - (f[i][1] - base[i][1]) for i in mask] for f in frames]
    lit = sorted(sum(x >= 8 for x in s) / len(mask) for s in shifts)[-2]
    # Require a moving *pattern*, not just a painted tint or a uniformly flashing icon.
    contrast = 0
    for j, s in enumerate(shifts):
        for other in shifts[:j]:
            d = sorted(x - y for x, y in zip(s, other))
            k = len(d) // 10
            contrast = max(contrast, d[-k - 1] - d[k])
    return lit, contrast


def check(directory):
    empty = _read(directory / "empty.ppm")
    frames = {s: [_read(directory / f"{s}-{i}.ppm") for i in range(COUNT)] for s in LABELS}
    base = frames["chip"][0]
    points = range(SIDE * SIDE)
    orange = {i for i, ((r, g, b), e) in enumerate(zip(base, empty))
              if r >= 80 and r > g + 24 and g > b + 12 and _distance((r, g, b), e) >= 28}
    mask = sorted(i for i in orange if 1 <= i % SIDE < SIDE - 1 and 1 <= i // SIDE < SIDE - 1
                  and all(i + delta in orange for delta in (-1, 1, -SIDE, SIDE)))
    if not SIDE * SIDE // 20 <= len(mask) <= SIDE * SIDE * 2 // 3:
        raise ValueError("inconclusive: no isolated Pixel Kiln chip footprint")
    rim = [i for i in points if min(i % SIDE, i // SIDE, SIDE - 1 - i % SIDE, SIDE - 1 - i // SIDE) < 4]
    if orange.intersection(rim):
        raise ValueError("inconclusive: the icon reaches the guard region")
    for label, group in frames.items():
        for idx, f in enumerate(group):
            _require_stable(f, empty, rim, f"{label}-{idx} guard")
    _require_stable(_read(directory / "empty-end.ppm"), empty, points, "empty-end vs empty")
    for label in ("positive", "bright"):
        for f in frames[label]:
            orange_base = sum(f[i][0] >= 65 and f[i][0] > f[i][1] + 12 for i in mask)
            if orange_base < .75 * len(mask):
                raise ValueError(f"inconclusive: {label} does not retain the orange item silhouette")
    for label in ("chip", "removed"):
        for f in frames[label]:
            if sum(_distance(f[i], base[i]) > 8 for i in mask) > len(mask) // 100:
                raise ValueError(f"inconclusive: {label} control differs from the ordinary chip")
    positive = _scores(frames["positive"], base, mask)
    if positive[0] < .08 or positive[1] < 8:
        raise ValueError("inconclusive: forced-positive chip did not show moving glint")
    bright = _scores(frames["bright"], base, mask)
    if bright[0] < max(.08, positive[0] / 4) or bright[1] < max(8, positive[1] / 4):
        raise ValueError("candidate: no comparable moving glint on untouched bright")
    return {"mask_pixels": len(mask), "positive_lit_fraction": positive[0], "positive_contrast": positive[1],
            "bright_lit_fraction": bright[0], "bright_contrast": bright[1]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    prep = sub.add_parser("prepare", help="copy generated Pixel Kiln project to a fresh evidence directory")
    prep.add_argument("candidate", type=Path)
    prep.add_argument("output", type=Path)
    sub.add_parser("check", help="check retained framebuffer crops").add_argument("frames", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.mode == "prepare":
            prepare(args.candidate.resolve(), args.output.resolve())
        else:
            print(json.dumps(check(args.frames), sort_keys=True))
    except (OSError, ValueError) as exc:
        print(f"item glint probe: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
