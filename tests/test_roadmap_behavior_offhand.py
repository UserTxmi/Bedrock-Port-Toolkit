"""Offline staging and fail-closed XML checks; neither executes Minecraft."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree as ET

from tests.roadmap_behavior_assets import offhand
from tests.test_graph_probe import cli
from tests.test_mechanic_probe import snapshot


class OffhandProbeTests(unittest.TestCase):
    def test_generated_project_is_untouched_and_both_controls_are_staged(self):
        with TemporaryDirectory() as temp:
            src, project, output = (Path(temp) / x for x in ("input", "candidate", "native"))
            self.assertEqual(cli("tests.callback_probe", "build", str(src)), (0, "", ""))
            code, report, err = cli("bedrock_port", "generate-mechanic", str(src), str(project),
                                    "--item", "callback_probe:moon_biscuit",
                                    "--component", "callback_probe:after_biscuit")
            self.assertEqual((code, err), (0, ""))
            self.assertEqual(json.loads(report)["status"], "complete")
            before = snapshot(project)
            self.assertEqual(cli("tests.roadmap_behavior_assets.offhand", "prepare",
                                 str(project), str(output)), (0, "", ""))
            self.assertEqual(snapshot(project), before)
            self.assertEqual(snapshot(output / "project"),
                             {k: v for k, v in before.items() if k.startswith("src/")
                              or k in {"settings.gradle", "build.gradle", "gradle.properties"}})
            resources = output / "overlay" / "resources"
            loaders = json.loads((resources / "fabric.mod.json").read_bytes())["entrypoints"]["main"]
            self.assertEqual(loaders, ["bedrockport.mechanicprobe.ConsumptionTests",
                                       "bedrockport.mechanicprobe.OffhandConsumption"])
            instances = resources / "data" / "bedrock_port_gametest" / "test_instance"
            self.assertEqual({p.stem for p in instances.glob("*.json")}, {
                "completion", "cancelled", "other_food", "offhand_completion", "offhand_cancelled"})
            for name in ("offhand_completion", "offhand_cancelled"):
                self.assertEqual(json.loads((instances / f"{name}.json").read_bytes())["function"],
                                 "bedrock_port_gametest:" + name)
            self.assertEqual((output / "overlay/java/OffhandConsumption.java").read_bytes(),
                             (offhand.ASSETS / "OffhandConsumption.java").read_bytes())

    def test_absent_skipped_duplicate_and_failed_offhand_are_not_successes(self):
        names = ["completion", "cancelled", "other_food", "offhand_completion", "offhand_cancelled"]
        with TemporaryDirectory() as temp:
            path = Path(temp) / "results.xml"
            for mode in ("pass", "missing", "duplicate", "skipped", "failure", "error"):
                with self.subTest(mode=mode):
                    root = ET.Element("testsuite")
                    suite = ET.SubElement(root, "testsuite")
                    cases = names[:-1] if mode == "missing" else names + names[-1:] if mode == "duplicate" else names
                    for name in cases:
                        row = ET.SubElement(suite, "testcase", name="bedrock_port_gametest:" + name)
                        if name == "offhand_cancelled" and mode in ("skipped", "failure", "error"):
                            ET.SubElement(row, mode)
                    ET.ElementTree(root).write(path)
                    if mode == "pass":
                        offhand.check(path)
                    else:
                        with self.assertRaises(ValueError):
                            offhand.check(path)
