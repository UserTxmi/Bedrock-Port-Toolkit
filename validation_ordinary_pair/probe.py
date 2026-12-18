"""Reject cross-wired product and incomplete native receipts before claiming the paired gate."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import shutil
import struct
import xml.etree.ElementTree as ET
from zipfile import ZipFile

from bedrock_port.structure_codec import JavaState, encode_java_structure
from tests.mob_pair_fixture import build

PRODUCT = Path("src/generated/main/resources")
GAME = Path("src/generated/gametest")
ENTRY = "bedrockport.generated."
OBSERVER = "bedrockport.pairprobe."
CASES = {"entity/behavior_probe/hinge", "entity/trail_lab/finch", "static_pair/shared_jar_behavior"}
TARGETS = {
    "hinge": ("behavior_probe:hinge", "35f7c241741a3e6caeca2caff8b4cfd4f27036e71fc8a879ec802ed45301ab47",
              "96bde6f233a3fc1ea524825b3c22ecf11b4a63818a81070c2c3f96b8062331b2", "hinge/rp/models/entity/hinge.geo.json",
              "hinge/rp/textures/entity/hinge.png", (64,32), (-.5,-60,.5), (-1,-8,0,0,0,0), (-5,-3,2,0,0,math.radians(36.86989765))),
    "finch": ("trail_lab:finch", "8cf400239e848a0959c7c759294a2f1a90fc66a8bb992f626285aaf947194f42",
              "403cf05907fcc8666e003d3180c8ff8ba8a964268fc6f0a3cef709a70358f7d9", "finch/resources/models/entity/finch.geo.json",
              "finch/resources/textures/entity/atlas_finch.png", (32,32), (1.5,-60,.5), (0,-8,0,0,0,0), (-3,-1,0,0,0,math.radians(10))),
}
WINDOWS = ((4,8),(12,17),(22,29))
ARENA = (14, 6, 23)

def need(value, rule):
    if not value:
        raise ValueError("PAIR-PROBE " + rule)

def load(path):
    def strict(pairs):
        items=dict(pairs)
        need(len(items)==len(pairs),"duplicate-json")
        return items
    return json.loads(path.read_bytes(), object_pairs_hook=strict)

def sha(contents):
    return hashlib.sha256(contents).hexdigest()

def model_pkg(k):
    return f"{ENTRY}mobpair.e{k}"

def asset_ns(k):
    return f"bedrock_port_mob_{k}"

def product(source, project, report):
    doc=load(report)
    need(doc["counts"]=={"emitted":2,"planned":2,"unsupported":6},"report-count")
    need({(x["type"],x["id"]) for x in doc["emitted"]}=={("entity",t[0]) for t in TARGETS.values()},
         "report-original-ids")
    original_rows=[r for r in doc["inventory"]["entries"] if r["type"]=="entity"]
    need(len(original_rows)==2,"report-extra-entities")
    rows={r["id"]:r for r in original_rows}
    manifest=load(project/PRODUCT/"fabric.mod.json")
    need(manifest["id"]=="bedrock_port_generated" and manifest["depends"]["minecraft"]=="26.3", "product-loader")
    ep=manifest["entrypoints"]
    need(ep=={"main":[ENTRY+"GeneratedMod"],"client":[model_pkg(t[1])+".PreviewClient" for t in TARGETS.values()]},
         "product-entrypoints")
    for id,k,digest,geo_path,png_path,dims,_,first,second in TARGETS.values():
        r=rows[id]; data=r["data"]; link=data["client_binding"]
        need(r["status"]=="planned" and r["compatibility"]=="manual" and
             data["animation_policy"]=="static" and data["runtime_validation"]=="not_run" and
             data["composition"]=="two_independent_static_mobs" and not link["animate"],"product-claim")
        need(data["geometry"]["source_sha256"]==sha((source/geo_path).read_bytes()) and
             data["texture"]["source_sha256"]==digest,"source-provenance")
        tex=project/PRODUCT/"assets"/asset_ns(k)/"textures/entity/preview.png"
        b=tex.read_bytes()
        need(b==(source/png_path).read_bytes() and sha(b)==digest and struct.unpack(">II",b[16:24])==dims,
             "product-texture")
        model=load(project/PRODUCT/"assets"/asset_ns(k)/"entity/preview.json")
        need(model["clip"] is None and
             [bone["pivot"] for bone in model["model"]["bones"]]==[list(first[:3]),list(second[:3])],
             "product-static-pose")
        need(all(len(bone["cubes"])==1 for bone in model["model"]["bones"]),"product-authored-cubes")
    need({p.name for p in (project/PRODUCT/"assets").iterdir()}=={asset_ns(t[1]) for t in TARGETS.values()},
         "product-asset-namespace")

def artifact(project,jar):
    with ZipFile(jar) as zipped:
        names=zipped.namelist()
        need(len(names)==len(set(names)),"artifact-duplicate-path")
        root=project/PRODUCT
        for f in root.rglob("*"):
            if f.is_file():
                need(zipped.read(f.relative_to(root).as_posix())==f.read_bytes(),"artifact-resource-bytes")
        need("bedrockport/generated/GeneratedMod.class" in names and
             not any(x.startswith(("bedrockport/pairprobe/","bedrockport/gametest/")) for x in names),
             "artifact-observer-or-missing-main")
        for _,k,*_ in TARGETS.values():
            base=model_pkg(k).replace(".","/")+"/"
            for typ in ("PreviewMod$PreviewEntity","PreviewModel","PreviewClient","ExactTargetGoal"):
                need(base+typ+".class" in names,"artifact-mob-classes")
    return sha(jar.read_bytes())

def launcher(project, scaffold, d):
    d.mkdir()
    for filename in ("build.gradle","settings.gradle"):
        shutil.copyfile(project/filename,d/filename)
    out=d.parent/(d.name+"-test-resources")
    shutil.copytree(project/GAME/"resources",out)
    file=out/"fabric.mod.json"
    meta=load(file)
    need(meta["id"]=="bedrock_port_gametest" and meta["entrypoints"]=={"main":["bedrockport.gametest.GeneratedGameTests"]},
         "launcher-generated-gametest")
    meta["entrypoints"]["main"].append(OBSERVER+"PairBehavior")
    file.write_text(json.dumps(meta)+"\n")
    target=out/"data/bedrock_port_gametest/test_instance/static_pair/shared_jar_behavior.json"
    target.parent.mkdir()
    shutil.copyfile(scaffold,target)
    test = load(target)
    need(test["structure"] == "bedrock_port_gametest:static_pair_arena", "launcher-pinned-arena")
    width, height, depth = ARENA
    arena = out/"data/bedrock_port_gametest/structure/static_pair_arena.nbt"
    arena.parent.mkdir()
    # Reproduce the original support footprint, now *inside* the declared
    # structure instead of placing it after the GameTest encloses an 8^3 box.
    arena.write_bytes(encode_java_structure(ARENA, [JavaState("minecraft:stone"), JavaState("minecraft:air")],
        (((x, y, z), int(y != 0)) for x in range(width) for y in range(height) for z in range(depth))))

def native_server(xml,text,digest):
    b=xml.read_bytes()
    need(0<len(b)<65536 and b"<!DOCTYPE" not in b.upper(),"server-xml-envelope")
    root=ET.fromstring(b)
    entries=root.findall("./testsuite/testcase")
    need(root.tag=="testsuite" and entries==list(root.iter("testcase")) and
         sorted(x.get("name","") for x in entries)==sorted("bedrock_port_gametest:"+x for x in CASES),"server-exact-cases")
    need(not any(x.tag in {"failure","error","skipped","disabled"} or
        any(k in x.attrib and x.get(k)!="0" for k in ("failures","errors","skipped","disabled")) for x in root.iter()),
         "server-rejected-case")
    parts=text.read_text(encoding="ascii").splitlines()
    need(len(parts)==6 and parts[:4]==["schema=1","jar="+digest,"hinge=original-authored-pursuit","finch=bounded-authored-pursuit"] and
         parts[4] in [f"finch-far-ticks={x}" for x in range(3,10)] and parts[-1]=="controls=two-unwounded-pigs",
         "server-native-controls")

def close(a,b):
    return type(a) in (float,int) and math.isfinite(a) and abs(a-b)<=.0001

def native_client(path,digest):
    doc=load(path)
    need(set(doc)=={"jar_sha256","measurement","hinge","finch"} and doc["jar_sha256"]==digest and
         doc["measurement"]=="real-submitted-baked-model-no-framebuffer","client-claim-or-jar")
    for name,(id,k,img,_,_,_,pos,p1,p2) in TARGETS.items():
        need(type(doc[name]) is list and len(doc[name])==len(WINDOWS),"client-missing-unique-ages")
        for row,(lo,hi) in zip(doc[name],WINDOWS,strict=True):
            need(set(row)=={"age","id","texture","texture_sha","model","x","y","z","first","second","walk","walk_pos"}
                 and type(row["age"]) in (int,float) and lo<=row["age"]<hi and row["id"]==id and
                 row["texture"]==asset_ns(k)+":textures/entity/preview.png" and row["texture_sha"]==img and
                 row["model"]==model_pkg(k)+".PreviewModel","client-classes-textures-ages")
            need(all(close(row[a],b) for a,b in zip("xyz",pos,strict=True)) and
                 close(row["walk"],0) and close(row["walk_pos"],0),"client-position-or-walk")
            for field,expected in (("first",p1),("second",p2)):
                need(type(row[field]) is list and len(row[field])==6 and
                     all(close(v,e) for v,e in zip(row[field],expected,strict=True)),"client-static-bones")

def main():
    p=argparse.ArgumentParser()
    p.add_argument("action", choices=("build","product","artifact","launcher","server","result"))
    p.add_argument("args", nargs="+", type=Path)
    a=p.parse_args()
    if a.action=="build":
        need(not a.args[0].exists(),"reused-source")
        build(*a.args)
    elif a.action=="product": product(*a.args)
    elif a.action=="artifact": print(artifact(*a.args))
    elif a.action=="launcher": launcher(*a.args)
    elif a.action=="server": native_server(*a.args[:2],str(a.args[2]))
    else:
        project,jar,xml,server,client=a.args
        digest=artifact(project,jar)
        native_server(xml,server,digest); native_client(client,digest)
        print(json.dumps({"ordinary_static_pair_server":"verified","ordinary_static_pair_native_draw":"verified",
             "same_ordinary_jar_sha256":digest,"server_cases":len(CASES),"client_draws_per_id":3,
             "framebuffer":"not_measured","original_ids":[v[0] for v in TARGETS.values()],"runtime":"Minecraft Java 26.3"},
            sort_keys=True))
if __name__=="__main__":main()
