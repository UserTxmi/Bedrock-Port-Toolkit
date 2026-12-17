"""Verify a built fixture's server GameTests and production Fabric JAR."""
import argparse
import json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET
from zipfile import BadZipFile, ZipFile

from bedrock_port.gametest import GAMETEST_MOD_ID


_REPORT = "build/test-results/gameTest/results.xml"
_JAR = "build/libs/bedrock-port-generated-1.0.0.jar"


def verify_report(project, namespace):
    try:
        report = ET.parse(project / _REPORT).getroot()
    except FileNotFoundError:
        raise ValueError(f"{_REPORT}: report is missing") from None
    except ET.ParseError:
        raise ValueError(f"{_REPORT}: invalid XML") from None

    expected = {f"{GAMETEST_MOD_ID}:item/{namespace}/chip",
                f"{GAMETEST_MOD_ID}:block/{namespace}/tile",
                f"{GAMETEST_MOD_ID}:recipe_shaped/{namespace}/tile_recipe"}
    description = "the item, block, and recipe GameTests"
    if namespace == "pixelkiln":
        expected.update({f"{GAMETEST_MOD_ID}:item/{namespace}/bright",
                         f"{GAMETEST_MOD_ID}:recipe_shapeless/{namespace}/bright_recipe"})
        description = "the five Pixel Kiln GameTests"
    elif namespace == "enamelworks":
        expected.update(f"{GAMETEST_MOD_ID}:{kind}/{namespace}/{name}" for kind, name in (
            ("block_pillar", "spindle"),
            ("item_equipment", "stylus"),
            ("item_equipment", "visor"),
            ("recipe_shapeless", "press_tile"),
            ("recipe_furnace", "fire_tile"),
        ))
        description = "the eight GameTests"
    # Fabric nests a timed suite under a singular testsuite root.
    cases = report.findall("testcase") if report.tag == "testsuite" else []
    if report.tag in ("testsuite", "testsuites"):
        cases.extend(report.findall("testsuite/testcase"))
    if len(cases) != len(expected) or {case.get("name") for case in cases} != expected:
        raise ValueError(f"{_REPORT}: expected exactly {description} for {namespace}")
    for case in cases:
        if any(case.find(tag) is not None for tag in ("failure", "error", "skipped")):
            raise ValueError(f"{_REPORT}: {case.get('name')} did not pass")
    return len(expected)


def verify_jar(project):
    try:
        with ZipFile(project / _JAR) as jar:
            for name in jar.namelist():
                if name.startswith(("bedrockport/gametest/", f"data/{GAMETEST_MOD_ID}/",
                                    f"assets/{GAMETEST_MOD_ID}/")):
                    raise ValueError(f"{_JAR}: contains GameTest entry {name}")
            metadata = json.loads(jar.read("fabric.mod.json"))
            jar.getinfo("bedrockport/generated/GeneratedMod.class")
    except FileNotFoundError:
        raise ValueError(f"{_JAR}: production JAR is missing") from None
    except (BadZipFile, KeyError, UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError(f"{_JAR}: invalid JAR") from None
    if not isinstance(metadata, dict) or metadata.get("id") != "bedrock_port_generated":
        raise ValueError(f"{_JAR}: does not contain the production mod")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, help="built fixture project directory")
    parser.add_argument("namespace", help="fixture namespace (claylab, pixelkiln, or enamelworks)")
    args = parser.parse_args()
    try:
        count = verify_report(args.project, args.namespace)
        verify_jar(args.project)
    except (OSError, ValueError) as error:
        sys.exit(str(error))
    print(f"{args.namespace}: verified {count} GameTests and the production JAR.")


if __name__ == "__main__":
    main()
