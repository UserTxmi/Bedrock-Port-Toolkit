"""Verify the exact Structure Lab GameTests and the production JAR's generated fixture templates."""
import argparse
import gzip
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import sys
import xml.etree.ElementTree as ET
from zipfile import BadZipFile, ZipFile
from zlib import error as CompressionError

from .verify_build import _JAR, _REPORT, verify_jar


# Fixed expectations from tests.structure_fixture and tests.structure_oracle,
# not from the generated manifest, test instances, or conversion report.
_TEMPLATES = ("axis_sample", "nested/stone_sample")
_CASES = {f"bedrock_port_gametest:{test}" for name in _TEMPLATES
          for test in (f"structure/structure_lab/{name}/-place", f"oracle/{name}")}
_RESOURCES = "src/generated/main/resources"

# SHA-256 of independently authored, uncompressed big-endian NBT for the
# source fixture and its 90-degree placement oracle. Pin DataVersion 5023,
# dimensions, palette, placed cells (including explicit air), and empty entities
# without depending on gzip headers or the converter to supply expected bytes.
_NBT_DIGESTS = {
    "axis_sample": {
        "6483bb5ab9828b1bb231d3d8c201ce4adcb7625f4d77e9717b9469bd1ed4e028": 0,
        "da7b0eb102cc139f16f203c97a15decfb4a993d84229a167b68e285527d3e6b4": 90,
    },
    "nested/stone_sample": {
        "8d27101125c6f149dcc6f8a48351ab7642d0ba4ef2f319ea0eb838d91d49f2a5": 0,
        "1995597dc7d2f57a780aa344d21fcbdd4fa821ca0bb3d552ed400ef90b37de56": 90,
    },
}
_MAX_NBT_BYTES = 331  # Larger of the two uncompressed fixture templates.


def _template_rotation(jar, project, entry, digests):
    resource = f"{_RESOURCES}/{entry}"
    packaged = jar.read(entry)
    try:
        generated = (project / resource).read_bytes()
    except FileNotFoundError:
        raise ValueError(f"{resource}: generated resource is missing") from None
    if packaged != generated:
        raise ValueError(f"{_JAR}: {entry} does not match the generated resource")

    try:
        with gzip.GzipFile(fileobj=BytesIO(packaged)) as template:
            nbt = template.read(_MAX_NBT_BYTES + 1)
    except (OSError, EOFError, CompressionError):
        nbt = b""
    rotation = digests.get(sha256(nbt).hexdigest())
    if rotation is None:
        raise ValueError(f"{_JAR}: {entry} is not expected Structure Lab Java gzip NBT")
    return rotation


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
    expected = {f"data/structure_lab/structure/{name}.nbt": _NBT_DIGESTS[name] for name in _TEMPLATES}
    try:
        with ZipFile(project / _JAR) as jar:
            templates = []
            for entry in jar.namelist():
                if entry.startswith("bedrockport/oracle/"):
                    raise ValueError(f"{_JAR}: contains GameTest entry {entry}")
                parts = entry.split("/", 3)
                if len(parts) == 4 and parts[0] == "data" and parts[2] == "structure" and entry.endswith(".nbt"):
                    templates.append(entry)
            if sorted(templates) != sorted(expected):
                raise ValueError(f"{_JAR}: expected exactly the two Structure Lab templates")
            rotations = {_template_rotation(jar, project, entry, digests) for entry, digests in expected.items()}
            if len(rotations) != 1:
                raise ValueError(f"{_JAR}: Structure Lab templates must be from the same rotation")
    except (BadZipFile, CompressionError):
        raise ValueError(f"{_JAR}: invalid JAR") from None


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
