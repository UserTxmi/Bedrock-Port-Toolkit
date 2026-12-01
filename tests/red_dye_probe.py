"""Build the authored red-dye issue fixture or prepare its independent GameTests."""
import argparse
import json
from pathlib import Path
import shutil
import xml.etree.ElementTree as ET
from zipfile import ZipFile

from tests.fixtures import _pack, _zip
from tools.verify_build import verify_jar


_ASSETS = Path(__file__).with_name("red_dye_probe_assets")
_MOD = "bedrock_port_gametest"
_NAMESPACE = "red_dye_probe"
_PLAIN = {f"{_MOD}:recipe_shapeless/{_NAMESPACE}/{name}" for name in ("modern", "legacy", "black")}
_ORACLE = {f"{_MOD}:red_dye_oracle/{name}" for name in (
    "modern_result", "legacy_count", "black_control", "nonmatching_input", "invalid_metadata_absent",
)}


def build(output):
    bp, _ = _pack(_NAMESPACE, "Red Dye Probe", 850, extra=False)
    manifest = bp["manifest.json"]
    del manifest["dependencies"]
    files = {"manifest.json": manifest}
    for name, slots, result in (
        ("modern", 1, {"item": "minecraft:red_dye"}),
        ("legacy", 2, {"item": "minecraft:dye", "data": 1, "count": 2}),
        ("black", 3, {"item": "minecraft:black_dye"}),
        ("invalid_metadata", 4, {"item": "minecraft:dye", "data": True}),
    ):
        files[f"recipes/{name}.json"] = {"format_version": "1.20.0", "minecraft:recipe_shapeless": {
            "description": {"identifier": f"{_NAMESPACE}:{name}"}, "tags": ["crafting_table"],
            "ingredients": [{"item": "minecraft:black_dye"}] * slots, "result": result,
        }}
    # The fixture builder must never overwrite an input archive.
    with output.open("xb") as stream:
        _zip(files, stream)


def prepare(project, destination):
    project, destination = project.resolve(), destination.resolve()
    if destination.is_relative_to(project) or project.is_relative_to(destination):
        raise ValueError("oracle overlay must be outside the converted project")
    source = project / "src/generated/gametest"
    metadata = json.loads((source / "resources/fabric.mod.json").read_bytes())
    instances = Path("resources/data") / _MOD / "test_instance"
    template = json.loads((source / instances / "recipe_shapeless/red_dye_probe/black.json").read_bytes())
    metadata["entrypoints"]["main"].append("bedrockport.oracle.RedDyeOracle")
    destination.mkdir(parents=True)
    for folder in ("java", "resources"):
        shutil.copytree(source / folder, destination / folder)
    (destination / "resources/fabric.mod.json").write_text(json.dumps(metadata), encoding="utf-8")
    shutil.copytree(_ASSETS / "java", destination / "java", dirs_exist_ok=True)
    folder = destination / instances / "red_dye_oracle"
    folder.mkdir()
    for identifier in sorted(_ORACLE):
        path = folder / (identifier.rsplit("/", 1)[1] + ".json")
        path.write_text(json.dumps(dict(template, function=identifier)), encoding="utf-8")
    (destination / "overlay.gradle").write_text(f"""gradle.projectsEvaluated {{
    def project = gradle.rootProject
    def overlay = new File(java.net.URI.create('{destination.as_uri()}'))
    project.sourceSets.gametest.java.setSrcDirs([new File(overlay, 'java')])
    project.sourceSets.gametest.resources.setSrcDirs([new File(overlay, 'resources')])
}}
""", encoding="utf-8")


def check(project, oracle):
    report = ET.parse(project / "build/test-results/gameTest/results.xml").getroot()
    cases = report.findall("testcase") + report.findall("testsuite/testcase")
    expected = _PLAIN | (_ORACLE if oracle else set())
    if len(cases) != len(expected) or {case.get("name") for case in cases} != expected:
        raise ValueError(f"expected exactly these named GameTests: {', '.join(sorted(expected))}")
    for case in cases:
        if any(case.find(tag) is not None for tag in ("failure", "error", "skipped")):
            raise ValueError(f"GameTest did not pass: {case.get('name')}")
    verify_jar(project)
    prefix = f"data/{_NAMESPACE}/recipe/"
    with ZipFile(project / "build/libs/bedrock-port-generated-1.0.0.jar") as jar:
        names = jar.namelist()
        recipes = [name for name in names if name.startswith(prefix) and not name.endswith("/")]
        if sorted(recipes) != [f"{prefix}{name}.json" for name in ("black", "legacy", "modern")]:
            raise ValueError("production JAR must contain exactly the three authored recipes")
        if any(name.startswith("bedrockport/oracle/") for name in names):
            raise ValueError("production JAR contains the independent GameTest oracle")
    print(f"Verified {len(cases)} named GameTests and production JAR.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("build").add_argument("output", type=Path)
    overlay = commands.add_parser("prepare")
    overlay.add_argument("project", type=Path)
    overlay.add_argument("destination", type=Path)
    verifier = commands.add_parser("check")
    verifier.add_argument("project", type=Path)
    verifier.add_argument("--oracle", action="store_true")
    args = parser.parse_args()
    if args.command == "build":
        build(args.output)
    elif args.command == "prepare":
        prepare(args.project, args.destination)
    else:
        check(args.project, args.oracle)


if __name__ == "__main__":
    main()
