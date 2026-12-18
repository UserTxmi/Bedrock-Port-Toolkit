"""Support the isolated specialized two-effect Java GameTest.

This uses the source fixture, never candidate report values as the behavioral
oracle. It does not execute the Bedrock script.
"""
from argparse import ArgumentParser
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from uuid import UUID
from xml.etree import ElementTree
from zipfile import ZipFile

from tests import mechanic_probe

CASES = ("cancelled", "completion", "other_food")
ITEM = "mechanic_probe:star_cracker"
COMPONENT = "mechanic_probe:after_cracker"
MANIFEST = "fabric.mod.json"
SOURCE_HASHES = {
    "manifest.json": "fbcced38e85748e2f43893037aa6bbb7706a8b1b654b72f2393891783b6a2799",
    "items/star_cracker.json": "c39d32eabf5c355b04ca9b0ec1b561c788edcf98dc84297c1914b6ba047b1309",
    "scripts/main.js": "d0b6e57cb8f6035c21c518d9028da10c58a128e3e8f42677bd3e29c359349578",
}
EFFECTS = (
    {"effect": "minecraft:night_vision", "duration": 137, "amplifier": 1, "particles": True, "use_tick": 25},
    {"effect": "minecraft:speed", "duration": 149, "amplifier": 2, "particles": True, "use_tick": 25},
)
H0 = {"bystander_use_ticks": 0, "bystander_attempts": 0, "bystander_effects": [],
      "bystander_active_count": 0, "bystander_food_level": 8, "bystander_remaining_count": 2}


def require(value, message):
    if not value:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def build(root):
    mechanic_probe.build(root)
    script = root / "scripts/main.js"
    text = script.read_text()
    guard = "if (eater?.isValid) {"
    first = '                eater.addEffect("minecraft:night_vision", 137, { amplifier: 1 });'
    second = '                eater.addEffect("speed", 149, { amplifier: 2 });'
    require(text.count(guard) == text.count(first) == 1, "upstream fixture changed")
    script.write_text(text.replace(guard, 'if (eater?.isValid && eater.typeId === "minecraft:player") {')
                      .replace(first, first + "\n" + second))
    require({name: digest((root / name).read_bytes()) for name in SOURCE_HASHES} == SOURCE_HASHES,
            "fixture bytes differ from verified source")


def entrypoint(generated):
    path = generated / "src/generated/main/resources" / MANIFEST
    m = read(path)
    mod_id = m.get("id", "")
    require(re.fullmatch(r"bpt_mechanic_[0-9a-f]{32}", mod_id) is not None, "not a specialized mechanic manifest")
    main = f"bedrockport.{mod_id}.MechanicMod"
    require(m.get("entrypoints") == {"main": [main]} and m.get("depends", {}).get("minecraft") == "26.3",
            "unexpected specialized entrypoint or game version")
    return main


def check_source(generated, report):
    output = read(report)
    require(output == read(generated / "mechanic-report.json"), "specialized report mismatch")
    require((output.get("generated_item"), output.get("component"), output.get("runtime_validation"))
            == (ITEM, COMPONENT, "not_run"), "unexpected generation claim or selector")
    actual_input = output.get("input", {})
    require({name: actual_input.get(key) for name, key in zip(SOURCE_HASHES,
             ("manifest_sha256", "item_sha256", "script_sha256"), strict=True)} == SOURCE_HASHES,
            "specialized project lacks the expected source hashes")
    action = output["mechanic"]["action"]
    require(action.get("op") == "source_add_status_effect_pair", "pair was not emitted as such")
    operands = action.get("actions")
    require(operands == [{"op": "source_add_status_effect", "effect": e["effect"],
                          "duration_ticks": e["duration"], "amplifier": e["amplifier"],
                          "show_particles": None} for e in EFFECTS], "wrong specialized operands")
    main = entrypoint(generated)
    java = (generated / "src/generated/main/java" / (main.replace(".", "/") + ".java")).read_text()
    expected_order = ("super.finishUsingItem(", "instanceof ServerPlayer",
                      "MobEffects.NIGHT_VISION, 137, 1", "MobEffects.SPEED, 149, 2", "return remaining;")
    offsets = [java.index(witness) for witness in expected_order]
    require(offsets == sorted(offsets) and java.count("player.addEffect(") == 2,
            "unexpected specialized finish implementation")
    return main


def prepare(generated, out):
    # Existing known probe stages three GameTest registration resources and an
    # exact copy of the generated project. Replace only EXTERNAL test assets.
    mechanic_probe.prepare(generated, out, None)
    overlay = out / "overlay"
    ours = Path(__file__).with_name("overlay")
    shutil.rmtree(overlay / "java")
    shutil.copytree(ours / "java", overlay / "java")
    for name in ("fabric.mod.json", "double-effect-probe.mixins.json"):
        shutil.copyfile(ours / "resources" / name, overlay / "resources" / name)
    (overlay / "resources/mechanic-probe-expectations.json").unlink()
    # Add absolute path to externally generated evidence to the disposable
    # init script. Never edit production java, resource files or build scripts.
    script = overlay / "overlay.gradle"
    gradle = script.read_text()
    marker = "    project.loom.runs.named('gameTest') {\n"
    require(gradle.count(marker) == 1, "upstream overlay changed")
    script.write_text(gradle.replace(marker, marker +
        "        systemProperties.put('bedrockport.pair.evidence', System.getenv('PAIR_EVIDENCE'))\n"))
    require(sorted(p.stem for p in (overlay / "resources/data/bedrock_port_gametest/test_instance").glob("*.json"))
            == list(CASES), "unexpected prepared GameTest registrations")


def check_jar(generated, jar):
    main = entrypoint(generated)
    rel = main.replace(".", "/")
    with ZipFile(jar) as archive:
        names = archive.namelist()
        for p in (MANIFEST, rel + ".class", rel + "$1.class", "assets/mechanic_probe/items/star_cracker.json"):
            require(names.count(p) == 1, f"missing/duplicate production jar record: {p}")
        require(archive.read(MANIFEST) == (generated / "src/generated/main/resources" / MANIFEST).read_bytes(),
                "jar entrypoint differs from generated production manifest")
        require(not any(n.startswith(("bedrockport/doubleeffectprobe/", "bedrockport/mechanicprobe/",
                                     "data/bedrock_port_gametest/")) or "double-effect-probe.mixins" in n for n in names),
                "test overlay leaked into production jar")
        klass = archive.read(rel + "$1.class")
        require(klass[:4] == b"\xca\xfe\xba\xbe" and int.from_bytes(klass[6:8], "big") == 69,
                "unexpected production item class or Java target")
    bytecode = subprocess.check_output(["javap", "-p", "-c", "-classpath", str(jar), main + "$1"], text=True)
    require(bytecode.count("ServerPlayer.addEffect:") == 2 and
            bytecode.index("MobEffects.NIGHT_VISION") < bytecode.index("MobEffects.SPEED"),
            "packaged native finish method did not contain both effect calls in source order")


def check_xml(xml):
    root = ElementTree.parse(xml).getroot()
    located = root.findall("./testsuite/testcase")
    all_cases = list(root.iter("testcase"))
    expect = ["bedrock_port_gametest:" + name for name in CASES]
    require(root.tag == "testsuite" and located == all_cases and sorted(q.get("name", "") for q in located) == expect,
            "expected exactly three unique named server GameTests")
    require(not any(node.tag in {"failure", "error", "skipped", "disabled"} for node in root.iter()),
            "server did not pass an expected GameTest")


def identical(a, b):
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(identical(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(identical(x, y) for x, y in zip(a, b, strict=True))
    return a == b


def check_evidence(root):
    require({p.name for p in root.iterdir()} == {name + ".json" for name in CASES},
            "expected exactly three native evidence records")
    participants = set()
    for name in CASES:
        row = read(root / (name + ".json"))
        require(isinstance(row, dict), "malformed native observation")
        for key in ("eater", "bystander"):
            value = row.pop(key)
            require(type(value) is str and str(UUID(value)) == value and value not in participants, "reused participant")
            participants.add(value)
        ticks = row.pop("use_ticks")
        require(type(ticks) is int, "non-integer native ticks")
        if name == "cancelled":
            require(0 < ticks < 25, "control did not cancel an active cracker use")
        else:
            require(ticks == (25 if name == "completion" else 32), "wrong native completion tick")
        completion = name == "completion"
        expected = {"case": name, "started_using": True, "attempts": 2 if completion else 0,
                    "effects": list(EFFECTS) if completion else [],
                    "active_effects": [e["effect"] for e in EFFECTS] if completion else [],
                    "remaining_count": 2 if name == "cancelled" else 1,
                    "food_level": {"cancelled": 8, "completion": 11, "other_food": 12}[name], **H0}
        require(identical(row, expected), "unexpected real effects, recipient or food evidence: " + name)


def main():
    parser = ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    sub.add_parser("build").add_argument("root", type=Path)
    for cmd, names in (("prepare", ("generated", "output")), ("source", ("generated", "report")),
                       ("check", ("generated", "jar", "xml", "observations"))):
        p = sub.add_parser(cmd)
        for name in names:
            p.add_argument(name, type=Path)
    arg = parser.parse_args()
    if arg.mode == "build":
        build(arg.root)
    elif arg.mode == "prepare":
        prepare(arg.generated, arg.output)
    elif arg.mode == "source":
        check_source(arg.generated, arg.report)
    else:
        check_jar(arg.generated, arg.jar)
        check_xml(arg.xml)
        check_evidence(arg.observations)
        sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
        require(re.fullmatch(r"[a-f0-9]{40}", sha), "missing workload id")
        verified = {"workload": sha, "specialized_generate_mechanic_java": "verified",
                    "runtime": "Minecraft Java 26.3", "item": ITEM, "native_cases": list(CASES),
                    "completed_effects": list(EFFECTS), "controls": "no_effects_for_cancelled_other_food_or_bystander"}
        line = json.dumps(verified, sort_keys=True, allow_nan=False)
        print(line)
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as out:
            out.write("Only specialized generate-mechanic; not ordinary convert or Bedrock runtime.\n\n" + line + "\n")


if __name__ == "__main__":
    main()
