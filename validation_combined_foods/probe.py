"""Ordinary combined fixture, jar-only test launcher, and strict native result checks."""
from argparse import ArgumentParser
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from uuid import UUID
from xml.etree import ElementTree as ET
from zipfile import ZipFile, ZipInfo

from bedrock_port.structure_codec import JavaState, encode_java_structure
from tests.behavior_probe import build as hinge
from tests.callback_probe import _ASSETS as CALLBACK_ASSETS
from tests.mechanic_probe import build as star

MOD = "bedrock_port_gametest:"
ENTRY = "bedrockport.generated.GeneratedMod"
HELPER = "bedrockport.generated.consumption.MechanicMod"
HINGE = "behavior_probe:hinge"
MOON = "callback_probe:moon_biscuit"
STAR = "mechanic_probe:star_cracker"
MODELS = ("assets/callback_probe/items/moon_biscuit.json", "assets/mechanic_probe/items/star_cracker.json")
TEXTURE = "assets/bedrock_port_generated/textures/entity/preview.png"
CASES = ("hinge_registry", "moon_cancel", "moon_complete", "other_food", "star_cancel", "star_complete")
FOODS = {"moon": (MOON, 31, 5, "minecraft:speed", 149, 2), "star": (STAR, 25, 3, "minecraft:night_vision", 137, 1),
         "other": ("minecraft:apple", 32, 4, "", 0, 0)}
BYSTANDER = {"bystander_use_ticks": 0, "bystander_attempts": 0, "bystander_effects": [],
             "bystander_active_count": 0, "bystander_food_level": 8, "bystander_remaining_count": 2,
             "bystander_offhand_count": 2}
SCRIPTS = ["Moon/scripts/bootstrap.js", "Moon/scripts/consumption.js", "Moon/scripts/main.js", "Star/scripts/main.js"]
FIXTURE_HASH = "394763ca1d0d0ab7ae1e19d753f303d65cc78b221ab43b52a47652215bb22234"


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def read(path):
    return json.loads(path.read_bytes())


def digest(data):
    return sha256(data).hexdigest()


def build(root, archive):
    require(not root.exists() and not archive.exists(), "fixture destinations must be fresh")
    star(root / "Star")
    hinge(root / "Hinge")
    shutil.copytree(CALLBACK_ASSETS / "fixture", root / "Moon")
    content = {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    checksum = json.dumps({k: digest(v) for k, v in content.items()}, sort_keys=True, separators=(",", ":")).encode()
    require(len(content) == 15 and digest(checksum) == FIXTURE_HASH, "authored fixture changed")
    with ZipFile(archive, "x") as out:
        for name, raw in sorted(content.items()):
            info = ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            info.external_attr = 0o100644 << 16
            out.writestr(info, raw)


def report(path):
    data = read(path)
    require(data.get("counts") == {"emitted": 3, "planned": 3, "unsupported": 7},
            "expected two foods and Hinge with seven unsupported entries")
    require([(r["type"], r["id"]) for r in data["emitted"]] == [("entity", HINGE), ("item", MOON), ("item", STAR)],
            "must preserve all three original IDs exactly once")
    rows = data["inventory"]["entries"]
    require(len(rows) == 10 and sorted(r["source"] for r in rows if r["type"] == "scripts"
        and r["status"] == r["compatibility"] == "unsupported") == SCRIPTS, "source JS not preserved as unsupported")
    foods = sorted((r for r in rows if r["type"] == "item"), key=lambda r: r["id"])
    require(len(foods) == 2, "wrong planned items")
    for row, which, path in zip(foods, ("moon", "star"),
            ("Moon/items/moon_biscuit.json", "Star/items/star_cracker.json"), strict=True):
        item, ticks, nutrition, effect, duration, amp = FOODS[which]
        require((row["id"], row["source"], row["status"], row["compatibility"])
                == (item, path, "planned", "manual"), "wrong item provenance")
        src = row["data"]
        require(src["runtime_validation"] == "not_run" and src["action"] == {
            "op": "source_add_status_effect", "effect": effect, "duration_ticks": duration,
            "amplifier": amp, "show_particles": None} and src["food"]["use_ticks"] == ticks
            and src["food"]["nutrition"] == nutrition, "wrong food, effect or premature proof")


def product(source, generated, json_report):
    report(json_report)
    main = generated / "src/generated/main"
    m = read(main / "resources/fabric.mod.json")
    require(m.get("id") == "bedrock_port_generated" and m.get("entrypoints") == {
            "main": [ENTRY], "client": ["bedrockport.generated.singlemob.PreviewClient"]}
            and m.get("depends", {}).get("minecraft") == "26.3", "not the ordinary Java 26.3 mod with Hinge")
    init, helper = [(main / "java" / (k.replace(".", "/") + ".java")).read_text() for k in (ENTRY, HELPER)]
    require(init.count(f"new {HELPER}().onInitialize();") == 1
            and init.count("new bedrockport.generated.singlemob.PreviewMod().onInitialize();") == 1,
            "ordinary entrypoint must initialize both features once")
    require(helper.count("Registry.register(BuiltInRegistries.ITEM,") == 2, "wrong combined registration count")
    _, moon, star_src = helper.split("    private static void ")
    require('"callback_probe", "moon_biscuit"' in moon and "MobEffects.SPEED, 149, 2" in moon
            and moon.count("player.addEffect(") == 1 and "MobEffects.NIGHT_VISION" not in moon
            and '"mechanic_probe", "star_cracker"' in star_src and "MobEffects.NIGHT_VISION, 137, 1" in star_src
            and star_src.count("player.addEffect(") == 1 and "MobEffects.SPEED" not in star_src, "wrong item-effect binding")
    require(all((main / "resources" / p).is_file() for p in MODELS) and not list(generated.rglob("*.js"))
            and not (generated / "mechanic-report.json").exists(), "not a pure ordinary convert project")
    require((main / "resources" / TEXTURE).read_bytes() == (source / "Hinge/rp/textures/entity/hinge.png").read_bytes()
            and read(main / "resources/assets/bedrock_port_generated/entity/preview.json")["clip"] is None,
            "unrelated Hinge source assets changed")


def launcher(generated, output):
    require(not output.exists(), "fresh launcher only")
    project = output / "project"
    project.mkdir(parents=True)
    for name in ("build.gradle", "settings.gradle", "gradle.properties"):
        if (generated / name).is_file():
            shutil.copy2(generated / name, project / name)
    overlay = output / "overlay"
    shutil.copytree(Path(__file__).with_name("overlay"), overlay)
    data = overlay / "resources/data" / MOD.rstrip(":")
    instances = data / "test_instance"
    instances.mkdir(parents=True)
    for case in CASES:
        (instances / f"{case}.json").write_text(json.dumps({"type": "minecraft:function", "function": MOD + case,
            "environment": "minecraft:default", "structure": MOD + "arena", "max_ticks": 66}) + "\n")
    arena = data / "structure/arena.nbt"
    arena.parent.mkdir()
    arena.write_bytes(encode_java_structure((5, 4, 5), [JavaState("minecraft:stone")],
        [((x, 0, z), 0) for x in range(5) for z in range(5)]))
    (output / "observations").mkdir()
    require(not (project / "src").exists(), "launcher contained product source")


def artifact(generated, jar):
    main = generated / "src/generated/main/resources"
    classes = [k.replace(".", "/") + ".class" for k in (
        ENTRY, HELPER, HELPER + "$1", HELPER + "$2", "bedrockport.generated.singlemob.PreviewMod")]
    with ZipFile(jar) as archive:
        names = archive.namelist()
        resources = ["fabric.mod.json", *MODELS, TEXTURE]
        require(all(names.count(p) == 1 for p in resources + classes), "missing or duplicate ordinary JAR entries")
        require(all(archive.read(p) == (main / p).read_bytes() for p in resources), "artifact differed from source resources")
        require(not any(n.startswith(("bedrockport/combinedfoodprobe/", "bedrockport/gametest/",
                                     "data/bedrock_port_gametest/")) or n.endswith(".js") for n in names),
                "observer or scripts leaked into product JAR")
        for name in classes:
            raw = archive.read(name)
            require(raw[:4] == b"\xca\xfe\xba\xbe" and int.from_bytes(raw[6:8], "big") == 69, "not Java 25 class")
    cmd = ["javap", "-p", "-c", "-classpath", str(jar)]
    init, helper, moon, star_bc = [subprocess.check_output([*cmd, k], text=True)
                                 for k in (ENTRY, HELPER, HELPER + "$1", HELPER + "$2")]
    require(init.count("consumption/MechanicMod.onInitialize:") == 1
            and init.count("singlemob/PreviewMod.onInitialize:") == 1 and helper.count("Registry.register:") == 2,
            "wrong packaged registration count")
    first, second = helper.split("private static void registerSecond()")
    require("String callback_probe" in first and "String moon_biscuit" in first
            and "String mechanic_probe" in second and "String star_cracker" in second, "packaged IDs aliased or crossed")
    for method, wanted, absent in ((moon, "SPEED", "NIGHT_VISION"), (star_bc, "NIGHT_VISION", "SPEED")):
        require(method.count("ServerPlayer.addEffect:") == 1 and "MobEffects." + absent not in method
                and method.index("Item.finishUsingItem:") < method.index("MobEffects." + wanted), "wrong packaged effect")


def xml_result(xml):
    root = ET.parse(xml).getroot()
    rows = root.findall("./testsuite/testcase")
    require(root.tag == "testsuite" and rows == list(root.iter("testcase"))
            and sorted(r.get("name", "") for r in rows) == [MOD + x for x in CASES],
            "missing, duplicated, extra or misnamed native GameTest")
    require(not any(n.tag in {"failure", "error", "skipped", "disabled"} for n in root.iter()),
            "native GameTest failed, skipped or disabled")


def identical(a, b):
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(identical(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(identical(x, y) for x, y in zip(a, b, strict=True))
    return a == b


def native_results(path, jar_sha):
    require({p.name for p in path.iterdir()} == {n + ".json" for n in CASES}, "expected six fresh native records")
    participants = set()
    for name in CASES:
        result = read(path / f"{name}.json")
        if name == "hinge_registry":
            require(identical(result, {"case": name, "jar_sha256": jar_sha, "entity": HINGE,
                                      "registered_and_spawned": True}), "Hinge missing from the loaded ordinary mod")
            continue
        for key in ("eater", "bystander"):
            who = result.pop(key)
            require(type(who) is str and str(UUID(who)) == who and who not in participants, "reused live player")
            participants.add(who)
        food, ticks, nutrition, effect, duration, amp = FOODS[name.split("_", 1)[0]]
        cancelled, complete = name.endswith("_cancel"), name.endswith("_complete")
        actual_ticks = result.pop("use_ticks")
        require(type(actual_ticks) is int and (0 < actual_ticks < ticks if cancelled else actual_ticks == ticks),
                "wrong live food use ticks")
        expect = {"case": name, "jar_sha256": jar_sha, "started_using": True, "original_item": food,
                  "attempts": 1 if complete else 0, "effects": [{"effect": effect, "duration": duration,
                  "amplifier": amp, "particles": True, "use_tick": ticks}] if complete else [],
                  "active_effects": [effect] if complete else [], "remaining_count": 2 if cancelled else 1,
                  "food_level": 8 + (0 if cancelled else nutrition), **BYSTANDER}
        require(identical(result, expect), "wrong native effect, recipient, origin or negative control")


def main():
    parser = ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    for cmd, names in (("build", ("source", "archive")), ("product", ("source", "generated", "report")),
                       ("launcher", ("generated", "output")), ("artifact", ("generated", "jar")),
                       ("check", ("generated", "jar", "xml", "observations"))):
        cmdp = sub.add_parser(cmd)
        for name in names:
            cmdp.add_argument(name, type=Path)
    args = parser.parse_args()
    if args.mode == "build":
        build(args.source, args.archive)
    elif args.mode == "product":
        product(args.source, args.generated, args.report)
    elif args.mode == "launcher":
        launcher(args.generated, args.output)
    else:
        artifact(args.generated, args.jar)
        if args.mode == "artifact":
            return
        xml_result(args.xml)
        jar_sha = digest(args.jar.read_bytes())
        native_results(args.observations, jar_sha)
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
        require(re.fullmatch(r"[a-f0-9]{40}", commit), "invalid verified workload")
        line = json.dumps({"ordinary_combined_foods_java": "verified", "workload": commit,
                           "jar_sha256": jar_sha, "runtime": "Minecraft Java 26.3", "native_cases": list(CASES),
                           "hinge_registered_and_spawned": HINGE, "source_scripts_unsupported": SCRIPTS,
                           "positive_specific_effects": {MOON: FOODS["moon"][1:], STAR: FOODS["star"][1:]}},
                          sort_keys=True, allow_nan=False)
        print(line)
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as out:
            out.write("One ordinary jar. Hinge server registration only; no client/parity claim.\n\n" + line + "\n")


if __name__ == "__main__":
    main()
