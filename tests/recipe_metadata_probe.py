"""Build the authored recipe metadata fixture and verify its native GameTests."""
import argparse
import json
from pathlib import Path
import shutil
import xml.etree.ElementTree as ET
from zipfile import ZipFile

from tests.fixtures import _bytes, _pack
from tools.verify_build import verify_jar


_ASSETS = Path(__file__).with_name("recipe_metadata_probe_assets")
_MOD = "bedrock_port_gametest"
_NAMESPACE = "recipe_metadata_probe"
_FOREIGN = "recipe_metadata_foreign"
_SHAPED = ("single", "alternatives", "control")
_ORACLE = ("unrelated", "custom_alternative_only", "vanilla_alternative_only", "group_and_result")


def build(output):
    output.mkdir(parents=True)
    bp, rp = _pack(_NAMESPACE, "Recipe Metadata Probe", 870, extra=False)
    other, _ = _pack(_FOREIGN, "Unrelated Recipe Metadata Probe", 874, extra=False)
    other["manifest.json"].pop("dependencies")
    for pack in (bp, rp, other):
        pack["manifest.json"]["header"]["min_engine_version"] = [1, 21, 0]

    def recipe(pack, namespace, kind, name, **body):
        pack[f"recipes/{name}.json"] = {"format_version": "1.21.0", f"minecraft:recipe_{kind}": {
            "description": {"identifier": f"{namespace}:{name}"}, "tags": ["crafting_table"], **body,
        }}

    item = bp["items/minerals/chip.json"]["minecraft:item"]["components"]
    bp = {"manifest.json": bp["manifest.json"]}
    for name in ("input", "output"):
        bp[f"items/{name}.json"] = {"format_version": "1.21.0", "minecraft:item": {
            "description": {"identifier": f"{_NAMESPACE}:{name}"}, "components": item,
        }}
    for name in _SHAPED:
        unlock = [{"item": f"{_NAMESPACE}:input"}]
        if name == "alternatives":
            unlock.append({"item": "minecraft:black_dye"})
        recipe(bp, _NAMESPACE, "shaped", name, pattern=["AA"], key={"A": {"item": f"{_NAMESPACE}:input"}},
               result={"item": f"{_NAMESPACE}:output", "count": 1},
               **({} if name == "control" else {"unlock": unlock}))

    other = {"manifest.json": other["manifest.json"]}
    for pack, namespace, name, slots, count in (
        (bp, _NAMESPACE, "grouped", 1, 1), (bp, _NAMESPACE, "grouped_peer", 2, 2),
        (bp, _NAMESPACE, "ungrouped", 1, 1), (other, _FOREIGN, "grouped", 1, 1),
    ):
        recipe(pack, namespace, "shapeless", name, ingredients=[{"item": "minecraft:black_dye"}] * slots,
               result={"item": "minecraft:red_dye", "count": count},
               **({} if name == "ungrouped" else {"group": "probe"}))

    rp = {path: rp[path] for path in ("manifest.json", "textures/item_texture.json", "textures/art/chip.png")}
    for folder, files in (("logic", bp), ("art", rp), ("unrelated", other)):
        for relative, value in files.items():
            path = output / folder / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(_bytes(value))


def prepare(project, overlay):
    project, overlay = project.resolve(), overlay.resolve()
    if project.is_relative_to(overlay) or overlay.is_relative_to(project):
        raise ValueError("oracle overlay must be outside the converted project")
    source = project / "src/generated/gametest"
    shutil.copytree(source, overlay)
    metadata = overlay / "resources/fabric.mod.json"
    payload = json.loads(metadata.read_bytes())
    payload["entrypoints"]["main"].append("bedrockport.oracle.RecipeMetadataOracle")
    metadata.write_bytes(_bytes(payload))
    shutil.copytree(_ASSETS / "java", overlay / "java", dirs_exist_ok=True)
    instances = overlay / "resources/data" / _MOD / "test_instance"
    template = json.loads((instances / f"recipe_shaped/{_NAMESPACE}/control.json").read_bytes())
    folder = instances / "recipe_metadata_oracle"
    folder.mkdir()
    for name in _ORACLE:
        (folder / f"{name}.json").write_bytes(_bytes(dict(template, function=f"{_MOD}:{folder.name}/{name}")))
    (overlay / "overlay.gradle").write_text(f"""gradle.projectsEvaluated {{
    def project = gradle.rootProject
    def overlay = new File(java.net.URI.create('{overlay.as_uri()}'))
    project.sourceSets.gametest.java.setSrcDirs([new File(overlay, 'java')])
    project.sourceSets.gametest.resources.setSrcDirs([new File(overlay, 'resources')])
}}
""", encoding="utf-8")


def check(project):
    report = ET.parse(project / "build/test-results/gameTest/results.xml").getroot()
    cases = report.findall("testcase") + report.findall("testsuite/testcase")
    expected = {
        *(f"{_MOD}:recipe_metadata_oracle/{name}" for name in _ORACLE),
        *(f"{_MOD}:recipe_shaped/{_NAMESPACE}/{name}" for name in _SHAPED),
        *(f"{_MOD}:recipe_shapeless/{_NAMESPACE}/{name}" for name in ("grouped", "grouped_peer", "ungrouped")),
        *(f"{_MOD}:item/{_NAMESPACE}/{name}" for name in ("input", "output")),
        f"{_MOD}:recipe_shapeless/{_FOREIGN}/grouped",
    }
    if len(cases) != len(expected) or {case.get("name") for case in cases} != expected:
        raise ValueError(f"expected exactly these named GameTests: {', '.join(sorted(expected))}")
    for case in cases:
        if any(case.find(tag) is not None for tag in ("failure", "error", "skipped")):
            raise ValueError(f"GameTest did not pass: {case.get('name')}")
    verify_jar(project)
    expected_advancements = {f"data/{_NAMESPACE}/advancement/recipes/{name}.json" for name in ("single", "alternatives")}
    with ZipFile(project / "build/libs/bedrock-port-generated-1.0.0.jar") as jar:
        names = jar.namelist()
        advancements = [name for name in names if "/advancement/" in name and name.endswith(".json")]
        if len(advancements) != len(expected_advancements) or set(advancements) != expected_advancements:
            raise ValueError("production JAR must contain exactly the two recipe advancements")
        if any(name.startswith("bedrockport/oracle/") for name in names):
            raise ValueError("production JAR contains the independent GameTest oracle")
    print(f"Verified {len(cases)} named GameTests and production JAR.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("build", help="create a fresh Bedrock fixture").add_argument("output", type=Path)
    overlay = commands.add_parser("prepare", help="create the independent GameTest overlay")
    overlay.add_argument("project", type=Path)
    overlay.add_argument("overlay", type=Path)
    commands.add_parser("check", help="verify GameTest results and production JAR").add_argument("project", type=Path)
    args = parser.parse_args()
    if args.command == "build":
        build(args.output)
    elif args.command == "prepare":
        prepare(args.project, args.overlay)
    else:
        check(args.project)


if __name__ == "__main__":
    main()
