"""Extend the Moon Biscuit test-only overlay. Run from the repository root."""
import argparse
import json
from pathlib import Path
import shutil
from xml.etree import ElementTree as ET

from tests import mechanic_probe

NAMESPACE = "bedrock_port_gametest"
NAMES = ("offhand_completion", "offhand_cancelled")
ASSETS = Path(__file__).resolve().parent


def prepare(project, output):
    expectations = ASSETS.parent / "callback_probe_assets" / "expectations.json"
    mechanic_probe.prepare(project.resolve(), output.resolve(), expectations)
    overlay = output / "overlay"
    shutil.copy2(ASSETS / "OffhandConsumption.java", overlay / "java")
    resources = overlay / "resources"
    meta = resources / "fabric.mod.json"
    data = json.loads(meta.read_bytes())
    data["entrypoints"]["main"].append("bedrockport.mechanicprobe.OffhandConsumption")
    meta.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    instances = resources / "data" / NAMESPACE / "test_instance"
    template = json.loads((instances / "completion.json").read_bytes())
    for name in NAMES:
        (instances / f"{name}.json").write_text(
            json.dumps(dict(template, function=f"{NAMESPACE}:{name}"), indent=2) + "\n",
            encoding="utf-8")


def check(path):
    root = ET.parse(path).getroot()
    rows = root.findall("./testsuite/testcase")
    expected = {f"{NAMESPACE}:{n}" for n in ("completion", "cancelled", "other_food", *NAMES)}
    if root.tag != "testsuite" or len(rows) != len(expected) or {r.get("name") for r in rows} != expected:
        raise ValueError("expected the three original and two offhand GameTests, once each")
    for row in rows:
        if any(row.find(tag) is not None for tag in ("failure", "skipped", "error")):
            raise ValueError(f"GameTest did not pass: {row.get('name')}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    cmds = parser.add_subparsers(dest="cmd", required=True)
    stage = cmds.add_parser("prepare")
    stage.add_argument("candidate", type=Path)
    stage.add_argument("output", type=Path)
    cmds.add_parser("check").add_argument("results_xml", type=Path)
    args = parser.parse_args()
    if args.cmd == "prepare":
        prepare(args.candidate, args.output)
    else:
        check(args.results_xml)


if __name__ == "__main__":
    main()
