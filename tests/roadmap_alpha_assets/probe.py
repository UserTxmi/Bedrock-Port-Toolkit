"""Stage an original binary-alpha preview or check native framebuffer captures."""
import argparse
import json
from pathlib import Path
import shutil
import struct
import zlib


SOURCE = "textures/entity/alpha.png"
OUTPUT = "src/generated/main/resources/assets/bedrock_port_generated/textures/entity/preview.png"
SIDE = 64
HEADER = f"P6\n{SIDE} {SIDE}\n255\n".encode()


def texture(opaque=False):
    def chunk(name, data):
        return (struct.pack(">I", len(data)) + name + data
                + struct.pack(">I", zlib.crc32(name + data)))

    scan = bytearray()
    for y in range(16):
        scan.append(0)
        for x in range(16):
            # Same RGB for all texels, including fully transparent ones.
            scan.extend((16, 255, 255, 0 if 4 <= x < 12 and 4 <= y < 12 and not opaque else 255))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">2I5B", 16, 16, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(scan)) + chunk(b"IEND", b""))


def _json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def build(output):
    output.mkdir()
    _json(output / "manifest.json", {
        "format_version": 2, "header": {"name": "Alpha ring probe", "description": "Original test fixture",
            "uuid": "8b04bc1f-10be-4ea5-bda3-0340275479d0", "version": [1, 0, 0],
            "min_engine_version": [1, 21, 0]},
        "modules": [{"type": "resources", "uuid": "f0cc1d2c-844b-448b-a11b-c79cc8bfc53e", "version": [1, 0, 0]}],
    })
    _json(output / "models/entity/alpha.geo.json", {
        "format_version": "1.12.0", "minecraft:geometry": [{
            "description": {"identifier": "geometry.alpha_probe", "texture_width": 16, "texture_height": 16},
            "bones": [{"name": "pane", "pivot": [0, 0, 0], "cubes": [
                {"origin": [-8, -8, 0], "size": [16, 16, 0], "uv": {
                    "north": {"uv": [0, 0], "uv_size": [16, 16]},
                    "south": {"uv": [0, 0], "uv_size": [16, 16]},
                }},
            ]}],
        }],
    })
    path = output / SOURCE
    path.parent.mkdir(parents=True)
    path.write_bytes(texture())


def control(candidate, output):
    candidate, output = candidate.resolve(), output.resolve()
    if candidate.is_relative_to(output) or output.is_relative_to(candidate):
        raise ValueError("candidate and output must be disjoint")
    if not all((candidate / p).is_file() for p in ("build.gradle", "settings.gradle")):
        raise ValueError("expected a trusted generated preview")
    if (candidate / OUTPUT).read_bytes() != texture():
        raise ValueError("candidate texture differs from the source")
    output.mkdir()
    for p in ("build.gradle", "settings.gradle", "gradle.properties"):
        if (candidate / p).is_file():
            shutil.copyfile(candidate / p, output / p)
    shutil.copytree(candidate / "src", output / "src")
    (output / OUTPUT).write_bytes(texture(opaque=True))


def _frame(path):
    raw = path.read_bytes()
    if not raw.startswith(HEADER) or len(raw) != len(HEADER) + SIDE * SIDE * 3:
        raise ValueError(f"invalid framebuffer: {path.name}")
    rgb = raw[len(HEADER):]
    return tuple(zip(rgb[0::3], rgb[1::3], rgb[2::3]))


def cyan(pixel):
    r, g, b = pixel
    return g > 70 and b > 70 and r * 3 < min(g, b)


def _distance(a, b):
    return max(abs(x - y) for x, y in zip(a, b))


def _one_scene(candidate, opaque):
    c0, c1, c2 = (_frame(candidate / f"{k}.ppm") for k in ("before", "drawn", "after"))
    o0, o1, o2 = (_frame(opaque / f"{k}.ppm") for k in ("before", "drawn", "after"))
    if any(cyan(pixel) for image in (c0, c2, o0, o2) for pixel in image):
        raise ValueError("empty framebuffer contains cyan")
    if any(_distance(a, b) > 8 for a, b in zip(c0, c2)) or any(_distance(a, b) > 8 for a, b in zip(o0, o2)):
        raise ValueError("empty frame drifted within a run")
    p = [(idx % SIDE, idx // SIDE) for idx, rgb in enumerate(o1) if cyan(rgb)]
    if not p:
        raise ValueError("opaque mutation did not draw")
    xs, ys = zip(*p)
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    w, h = x1 - x0 + 1, y1 - y0 + 1
    if min(w, h) < 15 or min(x0, y0, SIDE - 1 - x1, SIDE - 1 - y1) < 3:
        raise ValueError("opaque mutation is too small or clipped")
    core, rails, guard = [], [], []
    for iy in range(SIDE):
        for ix in range(SIDE):
            rx, ry = (ix - x0 + .5) / w, (iy - y0 + .5) / h
            i = iy * SIDE + ix
            if .35 < rx < .65 and .35 < ry < .65:
                core.append(i)
            if (0.09 < rx < .17 or .83 < rx < .91) and .15 < ry < .85:
                rails.append(i)
            if (0.09 < ry < .17 or .83 < ry < .91) and .15 < rx < .85:
                rails.append(i)
            if ix < x0 - 2 or ix > x1 + 2 or iy < y0 - 2 or iy > y1 + 2:
                guard.append(i)
    if not core or not rails or not guard:
        raise ValueError("missing control masks")
    if any(not cyan(o1[i]) for i in core + rails) or len(p) < .9 * w * h:
        raise ValueError("opaque control did not fill the pane")
    if any(_distance(c0[i], c1[i]) > 8 or _distance(o0[i], o1[i]) > 8 for i in guard):
        raise ValueError("background changed outside the pane")
    if any(not cyan(c1[i]) for i in rails):
        raise ValueError("candidate ring did not align with the opaque control")
    if any(_distance(c0[i], c1[i]) > 8 for i in core):
        raise ValueError("candidate hole did not preserve its background")

    return core, c0, o0


def check(candidate, opaque):
    dark, light = (_one_scene(candidate / name, opaque / name) for name in ("dark", "light"))
    core = set(dark[0]) & set(light[0])
    if len(core) < 12 or len(core) < .90 * max(len(dark[0]), len(light[0])):
        raise ValueError("control position changed between backdrops")
    for frames in ((dark[1], light[1]), (dark[2], light[2])):
        if any(min(b-a for a, b in zip(frames[0][i], frames[1][i])) < 48 for i in core):
            raise ValueError("insufficient contrast between backdrops")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    cmds = parser.add_subparsers(dest="cmd", required=True)
    cmds.add_parser("build").add_argument("output", type=Path)
    clone = cmds.add_parser("control")
    clone.add_argument("candidate", type=Path)
    clone.add_argument("output", type=Path)
    verify = cmds.add_parser("check")
    verify.add_argument("candidate", type=Path)
    verify.add_argument("opaque", type=Path)
    args = parser.parse_args()
    if args.cmd == "build":
        build(args.output)
    elif args.cmd == "control":
        control(args.candidate, args.output)
    else:
        check(args.candidate, args.opaque)


if __name__ == "__main__":
    main()
