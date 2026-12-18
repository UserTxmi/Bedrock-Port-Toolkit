"""Additional fail-closed checks for the isolated ordinary Hinge runner."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
from xml.etree import ElementTree
from zipfile import ZipFile

CASES = ("empty_hand", "physical", "player_excluded", "pursuit", "wheat")
MOD = "bedrock_port_gametest:"
ENTITY = "behavior_probe:hinge"
TEXTURE = "bedrock_port_generated:textures/entity/preview.png"
VISUAL = "assets/bedrock_port_generated/entity/preview.json"
ASSET = "assets/bedrock_port_generated/textures/entity/preview.png"
WINDOWS = ((4, 9), (12, 18), (26, 34))


def sha(data):
    return hashlib.sha256(data).hexdigest()


def only_true(condition, message):
    if not condition:
        raise ValueError(message)


def require_artifact(fixture, jar):
    source = fixture / "input/rp/textures/entity/hinge.png"
    expected = sha(source.read_bytes())
    conversion = json.loads((fixture / "conversion.json").read_bytes())
    only_true([(x["type"], x["id"]) for x in conversion["emitted"]] == [("entity", ENTITY)],
              "ordinary convert did not emit only the original Hinge")
    with ZipFile(jar) as archive:
        names = archive.namelist()
        only_true(names.count(ASSET) == 1 and names.count(VISUAL) == 1,
                  "duplicate or missing Hinge production assets")
        only_true(sha(archive.read(ASSET)) == expected, "ordinary jar PNG differs from input")
        only_true(json.loads(archive.read(VISUAL))["clip"] is None, "invented active animation")
        only_true(not any(n.startswith(("bedrockport/ageprobe/", "bedrockport/behaviorprobe/",
                                       "bedrockport/gametest/")) for n in names),
                  "probe classes entered ordinary jar")
    return expected


def check_server(path):
    root = ElementTree.parse(path).getroot()
    located = root.findall("./testsuite/testcase")
    every = list(root.iter("testcase"))
    expected = [MOD + name for name in CASES]
    got = sorted(row.get("name", "") for row in located)
    only_true(root.tag == "testsuite" and located == every and got == expected,
              "expected exactly five unique existing Hinge server tests")
    only_true(not any(node.tag in {"failure", "error", "skipped", "disabled"} for node in root.iter()),
              "at least one Hinge test failed, was skipped or disabled")
    return got


def finite_number(value):
    return type(value) in (float, int) and math.isfinite(value)


def check_client(path, expected_hash):
    draws = json.loads(path.read_bytes())
    only_true(isinstance(draws, list) and len(draws) == len(WINDOWS),
              "expected exactly three rendered static observations")
    ages = []
    for row, (low, high) in zip(draws, WINDOWS, strict=True):
        only_true(isinstance(row, dict), "malformed client observation")
        age = row.get("age")
        only_true(finite_number(age) and low <= age < high, "unexpected or duplicate draw age")
        ages.append(age)
        only_true(row.get("entity") == ENTITY, "unexpected rendered entity")
        only_true(row.get("texture") == TEXTURE and row.get("texture_sha256") == expected_hash,
                  "draw did not use original texture")
        only_true(all(finite_number(row.get(key)) and row[key] == 0 for key in ("speed", "walk")),
                  "Hinge client draw was not at rest")
        only_true(all(finite_number(row.get(key)) and abs(row[key] - expected) <= 0.002
                      for key, expected in zip("xyz", (-1, -8, 0), strict=True)),
                  "prepared draw did not retain static authored pose")
    return ages


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("fixture", "jar", "server", "client"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    digest = require_artifact(args.fixture, args.jar)
    cases = check_server(args.server)
    ages = check_client(args.client, digest)
    workload = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    only_true(re.fullmatch(r"[0-9a-f]{40}", workload) is not None, "unexpected workload identifier")
    evidence = {"ordinary_hinge_java": "verified", "runtime": "Minecraft Java 26.3", "entity": ENTITY,
                "active_clip": None, "texture_sha256": digest, "static_draw_ages": ages,
                "native_server_cases": cases, "workload": workload}
    line = json.dumps(evidence, sort_keys=True, allow_nan=False)
    print(line)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as out:
        out.write("Ordinary Hinge conversion in two separate Java environments; not Bedrock parity.\n\n" + line + "\n")


if __name__ == "__main__":
    main()
