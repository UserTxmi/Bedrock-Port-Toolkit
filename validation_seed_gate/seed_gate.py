"""From an isolated checkout with PYTHONPATH pointed at its root. Never modifies checkout."""
import argparse
import json
from pathlib import Path
import shutil
from xml.etree import ElementTree

from bedrock_port.structure_codec import JavaState, encode_java_structure
from tests import behavior_probe

CASES = ("seed_wheat", "seed_beet", "seed_melon", "seed_pumpkin", "seed_pitcher", "seed_torch", "plain_wheat", "empty")
SEEDS = ["wheat_seeds", "beetroot_seeds", "melon_seeds", "pumpkin_seeds", "pitcher_pod", "torchflower_seeds"]
MOD = "bedrock_port_gametest"

def dump(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2) + "\n")

def build(output):
    behavior_probe.build(output)
    path = output / "bp/entities/hinge.json"
    doc = json.loads(path.read_bytes())
    comps = doc["minecraft:entity"]["components"]
    del comps["minecraft:behavior.nearest_attackable_target"], comps["minecraft:behavior.melee_attack"]
    comps["minecraft:behavior.tempt"]["items"] = SEEDS
    dump(path, doc)

def prepare(output):
    output.mkdir()
    src = Path(behavior_probe.__file__).parent / "behavior_probe_assets/gametest"
    (output / "java").mkdir()
    shutil.copy2(Path(__file__).with_name("SeedTemptTests.java"), output / "java")
    shutil.copy2(src / "overlay.gradle", output)
    mod = json.loads((src / "resources/fabric.mod.json").read_bytes())
    mod["entrypoints"]["main"] = ["bedrockport.behaviorprobe.SeedTemptTests"]
    dump(output / "resources/fabric.mod.json", mod)
    data = output / "resources/data" / MOD
    for name in CASES:
        dump(data / f"test_instance/{name}.json", dict(type="minecraft:function",function=f"{MOD}:{name}",
             environment="minecraft:default",structure=f"{MOD}:arena",max_ticks=110))
    path=data / "structure/arena.nbt"
    path.parent.mkdir()
    path.write_bytes(encode_java_structure((15, 6, 13), [JavaState("minecraft:stone")],
        [((x, 0, z), 0) for x in range(15) for z in range(13)]))

def check(path):
    root = ElementTree.parse(path).getroot()
    rows = root.findall("./testsuite/testcase")
    if root.tag != "testsuite" or sorted(r.get("name","") for r in rows) != sorted(f"{MOD}:{x}" for x in CASES):
        raise ValueError("expected all eight named cases exactly once")
    if any(c.tag in ("failure","error","skipped") for r in rows for c in r):
        raise ValueError("failed/skipped cases")
    print("8 named Java behavior tests passed")

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=("build","prepare","check")); p.add_argument("path", type=Path)
    args=p.parse_args(); {"build":build,"prepare":prepare,"check":check}[args.mode](args.path)
