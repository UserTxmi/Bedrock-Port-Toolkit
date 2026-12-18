"""Verify the ordinary Moon Biscuit artifact and its unchanged survival oracle."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from xml.etree import ElementTree
from zipfile import ZipFile

ITEM = "callback_probe:moon_biscuit"
COMPONENT = "callback_probe:after_biscuit"
ENTRY = "bedrockport.generated.GeneratedMod"
HELPER = "bedrockport.generated.consumption.MechanicMod"
MODEL = "assets/callback_probe/items/moon_biscuit.json"
CASES = ("cancelled", "completion", "other_food")
MOD = "bedrock_port_gametest:"
EXPECT = {"item": ITEM, "effect": "minecraft:speed", "duration": 149, "amplifier": 2,
          "particles": True, "use_ticks": 31, "nutrition": 5}
ACTION = {"op": "source_add_status_effect", "effect": "minecraft:speed",
          "duration_ticks": 149, "amplifier": 2, "show_particles": None}
FIXTURE = {
    "manifest.json": "ab3a99e6daa74953944db918019146236311dad1f6deabb6f7d6cbb9acfed2d1",
    "items/moon_biscuit.json": "21263e6d40eb55291a266501270bc1ca7e7024433b7f21a22b537ed2a57cb0c2",
    "scripts/bootstrap.js": "494ac01864bcf39c9c1cce76598d96af6ddd7872bab618d6554e592c1f47ddc1",
    "scripts/consumption.js": "bbcb1d3c1fd99a45f34c3ed7bab6b494ac0baf4b70ee261fae87cd0407aaaf7e",
    "scripts/main.js": "8d34a370779f8ad3e0f4704f04924b7226dd47ab462e33530cd685e4af91a29f",
}
SCRIPT_ROWS = [(name, "unsupported", "unsupported") for name in FIXTURE if name.endswith(".js")]
ORACLE = {
    "overlay.gradle": "6b9f2c1cf336a35515c2ea8fc4008cfade25a417a3f0752d7e95b1e0f7ae6324",
    "resources/fabric.mod.json": "fcc4726c0d739bc8b0154e04cb45d776baca476658239c9534cb88be428a39c1",
    "java/bedrockport/mechanicprobe/ConsumptionTests.java":
        "abafd4cbea4d31e1514ae4e50f49e21904a0f9207d26b70e4965925c9bb89e66",
}


def require(value, message):
    if not value:
        raise ValueError(message)


def tree_files(path):
    return {p.relative_to(path).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in path.rglob("*") if p.is_file()}


def read(path):
    return json.loads(path.read_bytes())


def check_fixture(fixture):
    require(tree_files(fixture) == FIXTURE, "source fixture not the original authored Moon Biscuit")


def check_report(report):
    output = read(report)
    require(output.get("counts") == {"emitted": 1, "planned": 1, "unsupported": 3},
            "expected one emitted biscuit and three unsupported scripts")
    require([(x.get("type"), x.get("id")) for x in output["emitted"]] == [("item", ITEM)],
            "ordinary convert changed or omitted the Moon Biscuit ID")
    inventory = output["inventory"]
    rows = inventory["entries"]
    require(len(rows) == 4, "ordinary inventory must preserve all four records exactly once")
    item, = (r for r in rows if r.get("type") == "item")
    require((item.get("id"), item.get("source"), item.get("status"), item.get("compatibility"))
            == (ITEM, "items/moon_biscuit.json", "planned", "manual"), "wrong item identity or inventory status")
    every = sorted((s.get("source"), s.get("status"), s.get("compatibility")) for s in rows
                   if s.get("type") == "scripts")
    require(every == SCRIPT_ROWS, "three source scripts must remain individually unsupported")
    require([p["whole_pack"]["status"] for p in inventory["packs"]] == ["blocked"],
            "linked consumption must not present the whole script pack as supported")
    data = item["data"]
    require(data.get("component") == COMPONENT and data.get("conversion") == "strict_consumption"
            and data.get("runtime_validation") == "not_run" and data.get("action") == ACTION,
            "unexpected conversion or premature runtime claim")
    require(data["food"].get("use_ticks") == 31 and data["food"].get("nutrition") == 5,
            "wrong authored duration or nutrition")


def check_product(project):
    main = project / "src/generated/main"
    m = read(main / "resources/fabric.mod.json")
    require(m.get("id") == "bedrock_port_generated" and m.get("entrypoints") == {"main": [ENTRY]}
            and m.get("depends", {}).get("minecraft") == "26.3", "must use ordinary Fabric 26.3 entrypoint")
    java = main / "java"
    top = (java / (ENTRY.replace(".", "/") + ".java")).read_text()
    effects = (java / (HELPER.replace(".", "/") + ".java")).read_text()
    require(top.count(f"new {HELPER}().onInitialize();") == 1
            and 'registerItem("callback_probe", "moon_biscuit"' not in top,
            "ordinary entrypoint must call the real helper exactly once")
    require(effects.count('Identifier.fromNamespaceAndPath("callback_probe", "moon_biscuit")') == 1
            and effects.count("Registry.register(") == 1 and effects.count("player.addEffect(") == 1,
            "exactly one original-ID registration and one native effect")
    require(effects.index("super.finishUsingItem(") < effects.index("MobEffects.SPEED, 149, 2"),
            "effect must belong to the item's finishUsingItem path")
    require((main / "resources" / MODEL).is_file() and not any(project.rglob("*.js"))
            and not (project / "mechanic-report.json").exists(), "specialized or JS bridge output leaked")


def assert_stage(generated, stage):
    project = stage / "project"
    require(tree_files(generated / "src") == tree_files(project / "src"),
            "oracle modified ordinary candidate source tree")
    for build in ("build.gradle", "settings.gradle", "gradle.properties"):
        before, after = generated / build, project / build
        require(before.exists() == after.exists() and (not before.exists() or before.read_bytes() == after.read_bytes()),
                "oracle replaced an ordinary build input")
    overlay = stage / "overlay"
    prefix = "resources/data/bedrock_port_gametest"
    instances = [f"{prefix}/test_instance/{case}.json" for case in CASES]
    allow = set(ORACLE) | {"resources/mechanic-probe-expectations.json", f"{prefix}/structure/arena.nbt"} | set(instances)
    now = tree_files(overlay)
    require(now.keys() == allow and all(now[n] == digest for n, digest in ORACLE.items()),
            "changed survival oracle, carrier, adapter or other Java files")
    require(read(overlay / "resources/mechanic-probe-expectations.json") == EXPECT,
            "independent native oracle expectations changed")
    for case, name in zip(CASES, instances, strict=True):
        row = read(overlay / name)
        require(row == {"type": "minecraft:function", "function": MOD + case,
                        "environment": "minecraft:default", "structure": MOD + "arena", "max_ticks": 62},
                "unexpected native case config")


def check_jar(generated, jar):
    main = generated / "src/generated/main"
    ep, impl = (x.replace(".", "/") for x in (ENTRY, HELPER))
    with ZipFile(jar) as archive:
        names = archive.namelist()
        paths = ("fabric.mod.json", MODEL, ep + ".class", impl + ".class", impl + "$1.class")
        require(all(names.count(p) == 1 for p in paths), "missing/duplicate ordinary JAR entries")
        for path in paths[:2]:
            require(archive.read(path) == (main / "resources" / path).read_bytes(),
                    "jar resources differ from ordinary generated resources")
        require(not any(n.endswith(".js") or n.startswith(("bedrockport/mechanicprobe/", "bedrockport/gametest/",
                    "data/bedrock_port_gametest/", "integrationprobe/")) or "TestAdapter" in n
                        or "ConsumptionCallback" in n for n in names), "oracle/host/export/JS code leaked into ordinary JAR")
        for name in paths[2:]:
            klass = archive.read(name)
            require(klass[:4] == b"\xca\xfe\xba\xbe" and int.from_bytes(klass[6:8], "big") == 69,
                    "ordinary JAR class is not Java 25")
    command = ["javap", "-p", "-c", "-classpath", str(jar)]
    top = subprocess.check_output([*command, ENTRY], text=True)
    helper = subprocess.check_output([*command, HELPER], text=True)
    effect = subprocess.check_output([*command, HELPER + "$1"], text=True)
    require(top.count("consumption/MechanicMod.onInitialize:") == 1
            and helper.count("Registry.register:") == 1
            and "String callback_probe" in helper and "String moon_biscuit" in helper,
            "wrong packaged item registration")
    require(effect.count("ServerPlayer.addEffect:") == 1
            and effect.index("Item.finishUsingItem:") < effect.index("MobEffects.SPEED"),
            "wrong packaged native consumption method")


def check_xml(path):
    root = ElementTree.parse(path).getroot()
    cases = root.findall("./testsuite/testcase")
    require(root.tag == "testsuite" and cases == list(root.iter("testcase"))
            and sorted(r.get("name", "") for r in cases) == [MOD + n for n in CASES],
            "missing, duplicate, extra or misnamed native GameTest")
    require(not any(x.tag in {"failure", "error", "skipped", "disabled"} for x in root.iter()),
            "failed, skipped or disabled native GameTest")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="mode", required=True)
    for cmd, names in (("source", ("fixture", "generated", "report")), ("stage", ("generated", "oracle")),
                       ("check", ("fixture", "generated", "report", "oracle", "jar", "xml"))):
        cmdp = sub.add_parser(cmd)
        for name in names:
            cmdp.add_argument(name, type=Path)
    arg = p.parse_args()
    if arg.mode in ("source", "check"):
        check_fixture(arg.fixture)
        check_report(arg.report)
        check_product(arg.generated)
    if arg.mode in ("stage", "check"):
        assert_stage(arg.generated, arg.oracle)
    if arg.mode == "check":
        check_jar(arg.generated, arg.jar)
        check_xml(arg.xml)
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
        require(re.fullmatch(r"[0-9a-f]{40}", commit), "invalid evidence workload")
        evidence = {"ordinary_moon_biscuit_java": "verified", "runtime": "Minecraft Java 26.3",
                    "workload": commit, "registration_count": 1, "native_cases": list(CASES),
                    "completion_assertion": EXPECT, "cancelled_other_food_and_bystander": "no_effect",
                    "source_scripts_unsupported": [name for name, _, _ in SCRIPT_ROWS]}
        line = json.dumps(evidence, sort_keys=True, allow_nan=False)
        print(line)
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as out:
            out.write("Ordinary convert, one fixture and one effect; not general JS or Bedrock parity.\n\n" + line + "\n")


if __name__ == "__main__":
    main()
