"""Independent exact ordinary convert oracles for the two authored Star Cracker orders."""
import argparse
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

from bedrock_port.structure_codec import JavaState, encode_java_structure
from tests import mechanic_probe

ORDERS = ("ab", "ba")
CASES = ("cancelled", "completion", "other_food")
ITEM = "mechanic_probe:star_cracker"
COMPONENT = "mechanic_probe:after_cracker"
ENTRY = "bedrockport.generated.GeneratedMod"
HELPER = "bedrockport.generated.consumption.MechanicMod"
MODEL = "assets/mechanic_probe/items/star_cracker.json"
AB = (
    {"effect": "minecraft:night_vision", "duration": 137, "amplifier": 1, "particles": True, "use_tick": 25},
    {"effect": "minecraft:speed", "duration": 149, "amplifier": 2, "particles": True, "use_tick": 25},
)
A = 'eater.addEffect("minecraft:night_vision", 137, { amplifier: 1 });'
B = 'eater.addEffect("speed", 149, { amplifier: 2 });'
SCRIPTS = {"ab": "176ff9ac46950ef89a0d641e57402ed26b07d92e428f24ed3e19312bf70f97aa",
           "ba": "56b2924180c9f419408dbd455d027a488b17353e4a704326262bca3a24030576"}
H0 = {"bystander_use_ticks": 0, "bystander_attempts": 0, "bystander_effects": [],
      "bystander_active_count": 0, "bystander_food_level": 8, "bystander_remaining_count": 2}


def need(value, message):
    if not value:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def order_effects(order):
    need(order in ORDERS, "unknown authored order")
    return AB if order == "ab" else AB[::-1]


def build(root, order):
    effect_order = order_effects(order)
    calls = (A, B) if effect_order == AB else (B, A)
    mechanic_probe.build(root)
    script = root / "scripts/main.js"
    content = script.read_text()
    guard = "eater?.isValid"
    need(content.count(guard) == content.count(A) == 1, "changed authored single-effect fixture")
    script.write_text(content.replace(guard, guard + ' && eater.typeId === "minecraft:player"')
                      .replace(A, "\n".join(calls)))
    check_input(root, order)


def check_input(root, order):
    expected = {"manifest.json": "fbcced38e85748e2f43893037aa6bbb7706a8b1b654b72f2393891783b6a2799",
                "items/star_cracker.json": "c39d32eabf5c355b04ca9b0ec1b561c788edcf98dc84297c1914b6ba047b1309",
                "scripts/main.js": SCRIPTS[order]}
    need({p.relative_to(root).as_posix(): digest(p.read_bytes()) for p in root.rglob("*") if p.is_file()} == expected,
         "source fixture bytes or file list changed")


def check_report(report, order):
    refs = order_effects(order)
    output = read(report)
    need(output.get("counts") == {"emitted": 1, "planned": 1, "unsupported": 1}
         and [(x.get("type"), x.get("id")) for x in output["emitted"]] == [("item", ITEM)],
         "ordinary convert did not emit only original Star Cracker")
    inventory = output["inventory"]
    rows = inventory["entries"]
    item, = (r for r in rows if r["type"] == "item")
    unsupported, = (r for r in rows if r["type"] == "scripts")
    need(len(rows) == 2 and (item["id"], item["source"], item["status"], item["compatibility"])
         == (ITEM, "items/star_cracker.json", "planned", "manual"), "wrong ordinary item provenance")
    need((unsupported["source"], unsupported["status"], unsupported["compatibility"])
         == ("scripts/main.js", "unsupported", "unsupported")
         and [p["whole_pack"]["status"] for p in inventory["packs"]] == ["blocked"], "JS source not preserved as unsupported")
    action = {"op": "source_add_status_effect_pair", "actions": [
        {"op": "source_add_status_effect", "effect": x["effect"], "duration_ticks": x["duration"],
         "amplifier": x["amplifier"], "show_particles": None} for x in refs]}
    data = item["data"]
    need(data["component"] == COMPONENT and data["runtime_validation"] == "not_run"
         and data["conversion"] == "strict_consumption" and data["action"] == action
         and data["guards"] == [{"op": "source_valid"}, {"op": "source_is_player"}]
         and data["food"]["use_ticks"] == 25 and data["food"]["nutrition"] == 3, "wrong ordered pair or scope claim")


def check_source(generated, report, order):
    check_report(report, order)
    refs = order_effects(order)
    main = generated / "src/generated/main"
    m = read(main / "resources/fabric.mod.json")
    need(m["id"] == "bedrock_port_generated" and m["entrypoints"] == {"main": [ENTRY]}
         and m["depends"]["minecraft"] == "26.3", "not the original ordinary Java 26.3 entrypoint")
    init, impl = [(main / "java" / (x.replace(".", "/") + ".java")).read_text() for x in (ENTRY, HELPER)]
    need(init.count(f"new {HELPER}().onInitialize();") == 1
         and 'registerItem("mechanic_probe", "star_cracker"' not in init
         and impl.count("Registry.register(") == 1
         and impl.count('Identifier.fromNamespaceAndPath("mechanic_probe", "star_cracker")') == 1
         and impl.count("player.addEffect(") == 2, "unexpected ordinary registrations or native callbacks")
    offsets = [impl.index("super.finishUsingItem("), impl.index("instanceof ServerPlayer")]
    for effect in refs:
        name = effect["effect"].split(":")[1].upper()
        offsets.append(impl.index(f'MobEffects.{name}, {effect["duration"]}, {effect["amplifier"]}'))
    offsets.append(impl.index("return remaining;"))
    need(offsets == sorted(offsets) and len(set(offsets)) == len(offsets), "wrong ordinary packaged effect order")
    need((main / "resources" / MODEL).is_file() and not list(generated.rglob("*.js"))
         and not (generated / "mechanic-report.json").exists(), "specialist or JS content leaked into ordinary output")


def prepare(generated, out):
    need(not out.exists(), "fresh jar-only launcher required")
    project = out / "project"
    project.mkdir(parents=True)
    for name in ("build.gradle", "settings.gradle", "gradle.properties"):
        if (generated / name).is_file():
            shutil.copy2(generated / name, project / name)
    overlay = out / "overlay"
    shutil.copytree(Path(__file__).with_name("overlay"), overlay)
    data = overlay / "resources/data/bedrock_port_gametest"
    instances = data / "test_instance"
    instances.mkdir(parents=True)
    for case in CASES:
        (instances / f"{case}.json").write_text(json.dumps({"type": "minecraft:function",
            "function": "bedrock_port_gametest:" + case, "environment": "minecraft:default",
            "structure": "bedrock_port_gametest:arena", "max_ticks": 62}) + "\n")
    arena = data / "structure/arena.nbt"
    arena.parent.mkdir()
    arena.write_bytes(encode_java_structure((5, 4, 5), [JavaState("minecraft:stone")],
        [((x, 0, z), 0) for x in range(5) for z in range(5)]))
    (out / "observations").mkdir()
    need(not (project / "src").exists(), "jar-only launcher had product source")


def check_jar(generated, jar, order):
    refs = order_effects(order)
    main = generated / "src/generated/main/resources"
    rel = [k.replace(".", "/") + ".class" for k in (ENTRY, HELPER, HELPER + "$1")]
    with ZipFile(jar) as archive:
        names = archive.namelist()
        for p in ("fabric.mod.json", MODEL, *rel):
            need(names.count(p) == 1, "missing/duplicate ordinary JAR member")
        need(all(archive.read(p) == (main / p).read_bytes() for p in ("fabric.mod.json", MODEL)),
             "artifact resources differed from ordinary conversion")
        need(not any(n.startswith(("bedrockport/ordinarydualprobe/", "bedrockport/gametest/",
                                   "data/bedrock_port_gametest/")) or n.endswith(".js") for n in names),
             "test or JS asset leaked into production jar")
        for p in rel:
            cls = archive.read(p)
            need(cls[:4] == b"\xca\xfe\xba\xbe" and int.from_bytes(cls[6:8], "big") == 69, "not Java 25 bytecode")
    cmd = ["javap", "-p", "-c", "-classpath", str(jar)]
    init, helper, code = [subprocess.check_output([*cmd, c], text=True) for c in (ENTRY, HELPER, HELPER + "$1")]
    need(init.count("consumption/MechanicMod.onInitialize:") == 1 and helper.count("Registry.register:") == 1
         and "String mechanic_probe" in helper and "String star_cracker" in helper,
         "wrong packaged ordinary registration")
    names = ["MobEffects." + e["effect"].split(":")[1].upper() for e in refs]
    need(code.count("ServerPlayer.addEffect:") == 2
         and code.index("Item.finishUsingItem:") < code.index(names[0]) < code.index(names[1]),
         "ordinary item bytecode lacks both ordered effect calls")
    return digest(jar.read_bytes())


def check_xml(xml):
    root = ElementTree.parse(xml).getroot()
    located = root.findall("./testsuite/testcase")
    need(root.tag == "testsuite" and located == list(root.iter("testcase"))
         and sorted(row.get("name", "") for row in located) == ["bedrock_port_gametest:" + x for x in CASES],
         "expected three unique original GameTest controls")
    need(not any(row.tag in {"failure", "error", "skipped", "disabled"} for row in root.iter()),
         "at least one expected GameTest failed/skipped")


def identical(a, b):
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(identical(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(identical(x, y) for x, y in zip(a, b, strict=True))
    return a == b


def check_native(root, order, jar_sha, participants):
    need({p.name for p in root.iterdir()} == {n + ".json" for n in CASES}, "expected three fresh native records")
    for name in CASES:
        row = read(root / (name + ".json"))
        for key in ("eater", "bystander"):
            value = row.pop(key)
            need(type(value) is str and str(UUID(value)) == value and value not in participants, "reused live participant")
            participants.add(value)
        ticks = row.pop("use_ticks")
        need(type(ticks) is int and (0 < ticks < 25 if name == "cancelled" else ticks == (25 if name == "completion" else 32)),
             "no active cancel or wrong real completion tick")
        complete = name == "completion"
        expected = {"case": name, "order": order, "jar_sha256": jar_sha, "original_item": ITEM,
                    "started_using": True, "attempts": 2 if complete else 0,
                    "effects": list(order_effects(order)) if complete else [],
                    "active_effects": [e["effect"] for e in AB] if complete else [],
                    "remaining_count": 2 if name == "cancelled" else 1,
                    "food_level": {"cancelled": 8, "completion": 11, "other_food": 12}[name], **H0}
        need(identical(row, expected), "wrong ordered effect, jar, recipient, or control")


def workload():
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    need(re.fullmatch(r"[0-9a-f]{40}", head), "missing checked-out workload commit")
    return head


def check_order(root, order, participants):
    base = root / order
    jar, = (base / "generated/build/libs").glob("*.jar")
    check_input(base / "source", order)
    check_source(base / "generated", base / "report.json", order)
    jar_sha = check_jar(base / "generated", jar, order)
    check_xml(base / "native/results.xml")
    check_native(base / "native/observations", order, jar_sha, participants)
    return {"order": order, "cases": list(CASES), "effects_at_native_completion": list(order_effects(order)),
            "jar_sha256": jar_sha, "source_script_sha256": SCRIPTS[order]}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    s = p.add_subparsers(dest="mode", required=True)
    for command, names in (("build", ("root", "order")), ("source", ("generated", "report", "order")),
                           ("prepare", ("generated", "output")), ("artifact", ("generated", "jar", "order")),
                           ("result", ("root", "order")), ("check", ("root",))):
        sub = s.add_parser(command)
        for key in names:
            sub.add_argument(key, choices=ORDERS) if key == "order" else sub.add_argument(key, type=Path)
    a = p.parse_args()
    if a.mode == "build":
        build(a.root, a.order)
    elif a.mode == "source":
        check_source(a.generated, a.report, a.order)
    elif a.mode == "prepare":
        prepare(a.generated, a.output)
    elif a.mode == "artifact":
        check_jar(a.generated, a.jar, a.order)
    elif a.mode == "result":
        result = check_order(a.root, a.order, set())
        print(json.dumps({"ordinary_dual_effect_order": "verified", "workload": workload(), **result}, sort_keys=True))
    else:
        actors = set()
        results = [check_order(a.root, order, actors) for order in ORDERS]
        need(len({x["jar_sha256"] for x in results}) == 2 and len(actors) == 12,
             "variant package or surviving players were not fresh")
        notice = json.dumps({"ordinary_dual_effect_java": "verified", "workload": workload(),
                             "runtime": "Minecraft Java 26.3", "original_item": ITEM, "orders": results,
                             "scope": "ordinary convert, one fixture and two orders; no JavaScript runtime"},
                            sort_keys=True, allow_nan=False)
        print(notice)
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as stream:
            stream.write("Ordinary convert; each fresh server loaded its exact ordinary JAR.\n\n" + notice + "\n")


if __name__ == "__main__":
    main()
