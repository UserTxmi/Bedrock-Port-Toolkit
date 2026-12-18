"""Independent authored-axis position, texture and visible-frame oracle for two Java clients."""
import argparse
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import subprocess
from zipfile import ZipFile

WINDOWS = ((4, 8), (9, 13), (14, 19), (24, 28))
ENTITY = "behavior_probe:hinge"
GEO_ID = "geometry.hinge_probe"
CLIP_ID = "animation.hinge_probe.age"
TEX_ID = "bedrock_port_generated:textures/entity/preview.png"
GEO = "rp/models/entity/hinge.geo.json"
TEX = "rp/textures/entity/hinge.png"
CLIP = "rp/animations/age.animation.json"
CLIENT = "rp/entity/hinge.entity.json"
VISUAL = "assets/bedrock_port_generated/entity/preview.json"
TEXTURE = "assets/bedrock_port_generated/textures/entity/preview.png"
MOD_CLASS = "bedrockport/generated/GeneratedMod.class"
PREVIEW = "bedrockport/generated/singlemob/"
REST_WORLD = (0.5, -60.0, 0.5)


def need(ok, message):
    if not ok:
        raise ValueError(message)


def read(path):
    return json.loads(path.read_bytes())


def digest(raw):
    return sha256(raw).hexdigest()


def files(root):
    return {p.relative_to(root).as_posix(): digest(p.read_bytes()) for p in root.rglob("*") if p.is_file()}


def source_proof(root):
    active, static = (root / "input" / v for v in ("animated", "static"))
    maps = [files(active), files(static)]
    need(maps[0].keys() == maps[1].keys() and {k for k in maps[0] if maps[0][k] != maps[1][k]} == {CLIENT},
         "paired inputs differ outside the one active clip binding")
    descriptions = [read(d / CLIENT)["minecraft:client_entity"]["description"] for d in (active, static)]
    need(descriptions[0].pop("scripts") == {"animate": ["idle_age"]} and "scripts" not in descriptions[1]
         and descriptions[0] == descriptions[1], "active/control binding is not single clip versus none")
    binding = descriptions[0]
    need(binding.get("identifier") == ENTITY and binding.get("animations", {}).get("idle_age") == CLIP_ID
         and binding.get("geometry", {}).get("default") == GEO_ID
         and binding.get("textures", {}).get("default") == "textures/entity/hinge", "wrong authored binding")
    m, = read(active / GEO)["minecraft:geometry"]
    need(m["description"]["identifier"] == GEO_ID, "wrong authored geometry")
    stems = [bone for bone in m["bones"] if bone.get("name") == "stem"]
    need(len(stems) == 1 and stems[0].get("pivot") == [1, 8, 0] and "parent" not in stems[0],
         "unexpected authored root bone")
    animations = read(active / CLIP)["animations"]
    need(set(animations) == {CLIP_ID}, "unexpected authored clip")
    animation = animations[CLIP_ID]
    need(set(animation) == {"animation_length", "loop", "bones"} and animation["loop"] is True,
         "only the authored single loop is inside this study")
    period = animation["animation_length"]
    bones = animation["bones"]
    need(type(period) is int and period == 1 and set(bones) == {"stem"} and set(bones["stem"]) == {"position"},
         "unexpected duration or wider animation channels")
    keys = bones["stem"]["position"]
    need(set(keys) == {"0", "1"} and keys["0"] == [0, 0, 0] and keys["1"] == [8, -4, -2],
         "unexpected authored endpoint data")
    return stems[0]["pivot"], keys["0"], keys["1"], period


def check_product(root, mode, source):
    src = root / "input" / mode
    project = root / mode
    animated = mode == "animated"
    report = read(root / f"{mode}-conversion.json")
    need(report.get("counts") == {"emitted": 1, "planned": 1, "unsupported": 4}
         and [(r.get("type"), r.get("id")) for r in report["emitted"]] == [("entity", ENTITY)],
         "ordinary convert must emit exactly the original Hinge")
    row, = (r for r in report["inventory"]["entries"] if r.get("type") == "entity")
    data = row["data"]
    need(row.get("compatibility") == "manual"
         and data.get("animation_policy") == ("entity_age" if animated else "static")
         and data.get("runtime_validation") == "not_run", "wrong ordinary route or unsupported general runtime claim")
    client = data["client_binding"]
    need(client.get("animate") == (["idle_age"] if animated else []) and client.get("geometry_id") == GEO_ID
         and client.get("texture_path") == "textures/entity/hinge.png"
         and client.get("source_sha256") == digest((src / CLIENT).read_bytes()), "wrong selected authored client binding")
    need(data["geometry"]["id"] == GEO_ID and data["geometry"]["source_sha256"] == digest((src / GEO).read_bytes())
         and data["texture"]["source_sha256"] == digest((src / TEX).read_bytes()), "wrong source geometry or texture")
    if animated:
        need(data["clip"]["id"] == CLIP_ID and data["clip"]["source_sha256"] == digest((src / CLIP).read_bytes()),
             "wrong linked active clip")
    else:
        need(data.get("clip") is None, "static output invented a clip")
    need(not (project / ".bedrock-port-entity-preview").exists(), "specialist output cannot satisfy this ordinary gate")
    main = project / "src/generated/main/resources"
    manifest = read(main / "fabric.mod.json")
    need(manifest["id"] == "bedrock_port_generated" and manifest.get("depends", {}).get("minecraft") == "26.3"
         and manifest["entrypoints"] == {"main": ["bedrockport.generated.GeneratedMod"],
             "client": ["bedrockport.generated.singlemob.PreviewClient"]}, "not the ordinary Fabric 26.3 manifest")
    need((main / TEXTURE).read_bytes() == (src / TEX).read_bytes(), "ordinary generated texture differed from source")
    _, p0, p1, period = source
    packaged = {"duration_seconds": period, "loop": True, "bones": {"stem": {"position": {
        "interpolation": "linear", "keyframes": [
            {"time_seconds": 0, "pre": p0, "post": p0}, {"time_seconds": period, "pre": p1, "post": p1}]}}}}
    definition = read(main / VISUAL)
    need(definition["clip"] == (packaged if animated else None), "ordinary generated active/static clip differs")
    return definition["model"]


def artifact(root, mode):
    project = root / mode
    jar, = (project / "build/libs").glob("*.jar")
    assets = (VISUAL, TEXTURE, "fabric.mod.json")
    with ZipFile(jar) as archive:
        names = archive.namelist()
        for name in (*assets, MOD_CLASS, *(PREVIEW + k + ".class" for k in (
                "PreviewMod", "PreviewClient", "PreviewModel", "PreviewFaces"))):
            need(names.count(name) == 1, "missing or duplicated ordinary packed class/resource")
        need(not any(x.startswith(("bedrockport/ageprobe/", "bedrockport/gametest/")) for x in names),
             "native oracle classes leaked into production")
        need(all(archive.read(name) == (project / "src/generated/main/resources" / name).read_bytes() for name in assets),
             "production jar contents differed from convert")
    return digest(jar.read_bytes())


def number(v):
    return type(v) in (int, float) and math.isfinite(v)


def check_frame(baseline, rendered):
    keys = {"red", "cyan", "red_x", "cyan_x", "width", "height"}
    for marker in (baseline, rendered):
        need(type(marker) is dict and marker.keys() == keys and all(type(v) is int and v >= 0 for v in marker.values())
             and marker["width"] >= 300 and marker["height"] >= 200, "missing valid native framebuffer observation")
    w, h = baseline["width"], baseline["height"]
    need((rendered["width"], rendered["height"]) == (w, h)
         and all(baseline[k] == 0 for k in ("red", "cyan", "red_x", "cyan_x")), "bad native background control")
    need(min(rendered["red"], rendered["cyan"]) >= 24 and rendered["red"] + rendered["cyan"] <= w * h // 4
         and w // 4 <= rendered["cyan_x"] < rendered["red_x"] < w * 3 // 4
         and rendered["red_x"] - rendered["cyan_x"] >= 6,
         "entity did not visibly draw two ordered authored texture markers")


def observation(root, mode, source):
    row = read(root / f"{mode}-draws.json")
    need(isinstance(row, dict) and row.keys() == {"draws", "baseline", "rendered"}, "malformed native report")
    check_frame(row["baseline"], row["rendered"])
    draws = row["draws"]
    need(isinstance(draws, list) and len(draws) == len(WINDOWS), "expected exactly four prepared native observations")
    pivot, p0, p1, period = source
    loop_ticks = 20 * period
    ordinary = root / "input" / mode
    texture_sha = digest((ordinary / TEX).read_bytes())
    is_active = mode == "animated"
    numeric = {"age", "speed", "walk", "x", "y", "z", "world_x", "world_y", "world_z"}
    for draw, (low, high) in zip(draws, WINDOWS, strict=True):
        need(type(draw) is dict and draw.keys() == numeric | {"entity", "texture", "texture_sha256"}
             and all(number(draw[k]) for k in numeric), "malformed native pose")
        need(draw["entity"] == ENTITY and draw["texture"] == TEX_ID and draw["texture_sha256"] == texture_sha,
             "draw did not use original registry identity and authored texture")
        need(low <= draw["age"] < high and draw["speed"] == draw["walk"] == 0,
             "missing distinct age window or nonstationary draw")
        need(all(abs(draw[f"world_{axis}"] - expected) <= 0.02
                 for axis, expected in zip("xyz", REST_WORLD, strict=True)),
             "entity did not remain at the original stationary scene location")
        # Source-space pivot plus interpolated authored track, converted by the renderer's
        # documented Bedrock to Java basis (-x,-y,z). No emitted sampler imported.
        phase = (draw["age"] % loop_ticks) / loop_ticks if is_active else 0.0
        delta = [a + (b - a) * phase for a, b in zip(p0, p1, strict=True)]
        expected = [(bind + change) * sign for bind, change, sign in zip(pivot, delta, (-1, -1, 1), strict=True)]
        need(all(abs(draw[axis] - want) <= 0.002 for axis, want in zip("xyz", expected, strict=True)),
             "native pose differs from authored numeric position")
    if is_active:
        # Fourth sample falls in the first sample's phase interval, after one
        # whole period; ensure it really returns from the late first loop.
        need(all(a["x"] - b["x"] > 0.3 for a, b in zip(draws[:2], draws[1:3], strict=True))
             and draws[3]["x"] - draws[2]["x"] > 2.0
             and WINDOWS[0][0] <= draws[3]["age"] - loop_ticks < WINDOWS[0][1],
             "no observed first-loop progression or rollover")
    return {"draw_ages": [d["age"] for d in draws],
            "marker_pixels": {"red": row["rendered"]["red"], "cyan": row["rendered"]["cyan"]}}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("preflight", "check"))
    p.add_argument("root", type=Path)
    args = p.parse_args()
    src = source_proof(args.root)
    variants = ("animated", "static")
    a, b = [check_product(args.root, variant, src) for variant in variants]
    need(a == b, "native candidate/control converted geometry differs")
    if args.mode == "preflight":
        return
    jars = {variant: artifact(args.root, variant) for variant in variants}
    need(jars["animated"] != jars["static"], "active and static packaged projects are identical")
    frames = {variant: observation(args.root, variant, src) for variant in variants}
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    need(re.fullmatch(r"[0-9a-f]{40}", head), "missing verified workload commit")
    line = json.dumps({"ordinary_age_pose": "verified", "workload": head, "runtime": "Minecraft Java 26.3",
                       "clients": 2, "entity": ENTITY, "active_clip": CLIP_ID, "static_clip": None,
                       "first_loop_samples": 3, "rollover_samples": 1, "period_ticks": src[-1] * 20,
                       "framebuffer": frames, "production_jars_sha256": jars}, sort_keys=True, allow_nan=False)
    print(line)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as stream:
        stream.write("Ordinary convert: one authored position-only age loop and its static control.\\n\\n" + line + "\\n")


if __name__ == "__main__":
    main()
