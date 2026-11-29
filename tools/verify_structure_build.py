"""Verify the exact Structure Lab GameTests and the isolated production JAR."""
import argparse
from pathlib import Path
import sys
import xml.etree.ElementTree as ET
from zipfile import ZipFile

from .verify_build import _JAR, _REPORT, verify_jar


# Fixed expectations from tests.structure_fixture and tests.structure_oracle,
# not from the generated manifest, test instances, or conversion report.
_TEMPLATES = ("axis_sample", "nested/stone_sample")
_CASES = {f"bedrock_port_gametest:{test}" for name in _TEMPLATES
          for test in (f"structure/structure_lab/{name}/-place", f"oracle/{name}")}


def verify(project):
    try:
        report = ET.parse(project / _REPORT).getroot()
    except FileNotFoundError:
        raise ValueError(f"{_REPORT}: report is missing") from None
    except ET.ParseError:
        raise ValueError(f"{_REPORT}: invalid XML") from None

    cases = report.findall(".//testcase") if report.tag in ("testsuite", "testsuites") else []
    if len(cases) != len(_CASES) or {case.get("name") for case in cases} != _CASES:
        raise ValueError(f"{_REPORT}: expected exactly four named Structure Lab GameTests")
    for case in cases:
        if any(case.find(tag) is not None for tag in ("failure", "error", "skipped")):
            raise ValueError(f"{_REPORT}: {case.get('name')} did not pass")

    verify_jar(project)
    expected = sorted(f"data/structure_lab/structure/{name}.nbt" for name in _TEMPLATES)
    with ZipFile(project / _JAR) as jar:
        templates = []
        for entry in jar.namelist():
            if entry.startswith("bedrockport/oracle/"):
                raise ValueError(f"{_JAR}: contains GameTest entry {entry}")
            parts = entry.split("/", 3)
            if len(parts) == 4 and parts[0] == "data" and parts[2] == "structure" and entry.endswith(".nbt"):
                templates.append(entry)
        if sorted(templates) != expected:
            raise ValueError(f"{_JAR}: expected exactly the two Structure Lab templates")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, help="built Structure Lab project directory")
    args = parser.parse_args()
    try:
        verify(args.project)
    except (OSError, ValueError) as error:
        sys.exit(str(error))
    print(f"structure_lab: verified {len(_CASES)} GameTests and the production JAR.")


if __name__ == "__main__":
    main()
