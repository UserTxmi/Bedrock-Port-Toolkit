"""Preflight and receipt contract for Pattern Lab symmetric black-dye crafting."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import xml.etree.ElementTree as ET
from zipfile import ZipFile

from tests.fixtures import _bytes, _pack

NS = "pattern_lab"
MOD = "bedrock_port_generated"
CHIP, TILE = f"{NS}:chip", f"{NS}:tile"
DYE = "minecraft:black_dye"
ROOT = Path("src/generated/main/resources")
TEST = Path("src/generated/gametest/resources")
RECIPES = Path("data") / NS / "recipe"
NATIVE_CASE = "pattern_dye/independent_recipe_manager"
ORDINARY = {
    f"block/{NS}/tile", f"item/{NS}/chip", f"recipe_shaped/{NS}/checker",
    f"recipe_shaped/{NS}/column", f"recipe_shaped/{NS}/tile_recipe",
    f"recipe_shapeless/{NS}/blend",
}
EXPECTED = {
    "checker": {"pattern": ["CC", "DD"], "key": {"C": CHIP, "D": DYE}, "type": "minecraft:crafting_shaped",
                "result": {"id": TILE, "count": 2}},
    "column": {"pattern": ["DCD", " C ", " C "], "key": {"C": CHIP, "D": DYE}, "type": "minecraft:crafting_shaped",
               "result": {"id": TILE, "count": 3}},
    "tile_recipe": {"pattern": ["CC", "CC"], "key": {"C": CHIP}, "type": "minecraft:crafting_shaped",
                    "result": {"id": TILE, "count": 1}},
    "blend": {"ingredients": [CHIP, DYE], "type": "minecraft:crafting_shapeless",
              "result": {"id": TILE, "count": 2}},
}
XML_LIMIT = 64 * 1024


def need(ok, code):
    if not ok:
        raise ValueError("PATTERN-GATE " + code)


def load(path):
    def strict(pairs):
        d = dict(pairs)
        need(len(d) == len(pairs), "duplicate-json")
        return d
    return json.loads(path.read_bytes(), object_pairs_hook=strict)


def build(out, diagnostic=False):
    """Exact fixture from tests.test_shaped_vanilla_ingredients, in a disposable directory."""
    need(not out.exists(), "reused-authored-source")
    bp, rp = _pack(NS, "Pattern Lab", 861, extra=False)
    ordered = {"D": {"item": DYE}, "C": {"item": CHIP}}

    def recipe(kind, name, **body):
        bp[f"recipes/{name}.json"] = {"format_version": "1.26.0", f"minecraft:recipe_{kind}":
            {"description": {"identifier": f"{NS}:{name}"}, "tags": ["crafting_table"], **body}}

    recipe("shaped", "checker", pattern=["CC", "DD"], key=ordered,
           result={"item": TILE, "count": 2}, unlock=[{"item": DYE}])
    recipe("shaped", "column", pattern=["DCD", " C ", " C "], key=ordered,
           result={"item": TILE, "count": 3})
    recipe("shapeless", "blend", ingredients=[{"item": CHIP}, {"item": DYE}],
           result={"item": TILE, "count": 2})
    if diagnostic:
        # Separate negative pack only; the production positive is unchanged.
        recipe("shaped", "former_checker", pattern=["CD", "DC"], key=ordered,
               result={"item": TILE, "count": 2})
        recipe("shaped", "former_checker_mirror", pattern=["DC", "CD"], key=ordered,
               result={"item": TILE, "count": 2})
    for prefix, files in (("BP", bp), ("RP", rp)):
        for name, value in files.items():
            dest = out / prefix / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(_bytes(value))


def verify_product(source, project, report):
    got = load(report)
    need(got["counts"] == {"planned": 6, "emitted": 6, "unsupported": 0}, "ordinary-counts")
    emitted = [(r["type"], r["id"]) for r in got["emitted"]]
    nd = {(key.split(":", 1)[1], val["type"].split("crafting_", 1)[1]) for key, val in
          ((f"{NS}:{short}", val) for short, val in EXPECTED.items())}
    need(len(emitted) == 6 and set(emitted) == {("block", TILE), ("item", CHIP),
         *{("recipe_" + shape, f"{NS}:{name}") for name, shape in nd}}, "ordinary-original-ids")
    root = project / ROOT
    manifest = load(root / "fabric.mod.json")
    need(manifest["id"] == MOD and manifest["depends"]["minecraft"] == "26.3" and
         manifest["entrypoints"] == {"main": ["bedrockport.generated.GeneratedMod"]}, "ordinary-manifest")
    need({p.name for p in (root / RECIPES).glob("*.json")} == {s + ".json" for s in EXPECTED},
         "ordinary-exact-recipe-files")
    for name, expected in EXPECTED.items():
        need(load(root / RECIPES / (name + ".json")) == expected, "ordinary-exact-recipe-data")
        if name in ("checker", "column"):
            raw = load(source / f"BP/recipes/{name}.json")["minecraft:recipe_shaped"]
            need(raw["pattern"] == expected["pattern"] and
                 all(row == row[::-1] for row in raw["pattern"]) and "assume_symmetry" not in raw,
                 "authored-self-reflecting-shape")
    adv = load(root / f"data/{NS}/advancement/recipes/checker.json")
    need(adv["rewards"]["recipes"] == [f"{NS}:checker"] and
         adv["criteria"]["has_item"]["conditions"]["items"] == [{"items": [DYE]}], "ordinary-unlock-identity")
    got_tests = {p.relative_to(project/TEST/"data/bedrock_port_gametest/test_instance").with_suffix("").as_posix()
                 for p in (project/TEST/"data/bedrock_port_gametest/test_instance").rglob("*.json")}
    need(got_tests == ORDINARY, "ordinary-gametest-set")


def verify_unsupported(project, report):
    got = load(report)
    for name in ("former_checker", "former_checker_mirror"):
        row, = [r for r in got["inventory"]["entries"] if r["id"] == f"{NS}:{name}"]
        need(row["status"] == "unsupported" and not (project / ROOT / RECIPES / (name+".json")).exists(),
             "non-symmetric-converter-control")
    need(got["counts"] == {"planned": 6, "emitted": 6, "unsupported": 2}, "non-symmetric-count")


def artifact(project, jar):
    with ZipFile(jar) as package:
        names = package.namelist()
        need(len(names) == len(set(names)), "jar-duplicates")
        root = project / ROOT
        for f in root.rglob("*"):
            if f.is_file():
                need(package.read(f.relative_to(root).as_posix()) == f.read_bytes(), "jar-resource-mutation")
        need("bedrockport/generated/GeneratedMod.class" in names and
             not any(n.startswith(("bedrockport/patterndye/", "bedrockport/gametest/")) for n in names),
             "jar-test-leak")
    return sha256(jar.read_bytes()).hexdigest()


def launcher(project, assets, output):
    output.mkdir()
    for n in ("settings.gradle", "build.gradle"):
        shutil.copyfile(project/n, output/n)
    res = output.parent/(output.name+"-resources")
    original = project / TEST
    shutil.copytree(original, res)
    doc = load(res / "fabric.mod.json")
    need(doc["id"] == "bedrock_port_gametest" and doc["entrypoints"] == {"main": ["bedrockport.gametest.GeneratedGameTests"]},
         "launcher-generated-entry")
    doc["entrypoints"]["main"].append("bedrockport.patterndye.PatternDyeOracle")
    (res / "fabric.mod.json").write_text(json.dumps(doc,sort_keys=True)+"\n")
    case = res/("data/bedrock_port_gametest/test_instance/"+NATIVE_CASE+".json")
    case.parent.mkdir()
    shutil.copyfile(assets/"test_case.json",case)
    for f in original.rglob("*"):
        if f.is_file() and f.name != "fabric.mod.json":
            need(f.read_bytes()==(res/f.relative_to(original)).read_bytes(),"launcher-generated-test-mutated")


def verify_xml(path):
    raw = path.read_bytes()
    need(0 < len(raw) < XML_LIMIT and b"<!DOCTYPE" not in raw.upper(), "native-xml-envelope")
    root=ET.fromstring(raw)
    cases=root.findall("./testsuite/testcase")
    expected=sorted("bedrock_port_gametest:"+name for name in ORDINARY | {NATIVE_CASE})
    need(root.tag == "testsuite" and cases == list(root.iter("testcase")) and
         sorted(c.get("name","") for c in cases) == expected, "native-xml-exact-cases")
    need(not any(n.tag in {"failure","error","skipped","disabled"} or
                 any(k in n.attrib and n.get(k)!="0" for k in ("failures","errors","skipped","disabled"))
                 for n in root.iter()), "native-xml-rejected-case")


def verify_notes(path, digest):
    expected = ("schema=1\njar="+digest+"\nchecker=pattern_lab:tile*2\ncolumn=pattern_lab:tile*3\n"+
                "ink_sac=2-rejected\nwrong_layout=5-rejected\nmissing_slot=1-rejected\n")
    need(path.read_bytes() == expected.encode("ascii"), "native-case-or-artifact-identity")


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("action",choices=("build","build-negative","product","unsupported","artifact","launcher","verify"))
    parser.add_argument("path",nargs="+",type=Path)
    a=parser.parse_args()
    if a.action in ("build","build-negative"): build(*a.path,diagnostic=a.action=="build-negative")
    elif a.action=="product": verify_product(*a.path)
    elif a.action=="unsupported": verify_unsupported(*a.path)
    elif a.action=="artifact": print(artifact(*a.path))
    elif a.action=="launcher": launcher(*a.path)
    else:
        project,jar,xml,notes=a.path
        digest=artifact(project,jar)
        verify_xml(xml)
        verify_notes(notes,digest)
        print(json.dumps({"pattern_lab_java_recipe_manager":"verified","runtime":"Minecraft Java 26.3",
            "ordinary_jar_sha256":digest,"ordinary_game_tests":len(ORDINARY),"independent_game_tests":1,
            "outputs":{"pattern_lab:checker":2,"pattern_lab:column":3},"negative_inputs":8,
            "horizontal_symmetry":"self_reflecting_only","bedrock_mirroring":"not_measured"},sort_keys=True))

if __name__=="__main__":
    main()
