"""A file present in a target project does not complete plan-port work."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tests.port_workflow_fixture import build, write


class PlanPortHostContractTests(unittest.TestCase):
    def cli(self, *args):
        result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", *map(str, args)],
                                capture_output=True, check=True)
        self.assertEqual(result.stderr, b"")
        return json.loads(result.stdout)

    def test_generated_resources_and_a_manual_path_do_not_satisfy_dependencies(self):
        with TemporaryDirectory() as directory:
            addon, _ = build(Path(directory))
            project = Path(directory) / "generated"
            inventory = self.cli("inspect", addon, "--unified", "--details")
            before = self.cli("plan-port", addon, "--details", "--priority", "lexical")

            prefix = "grove_circuit:"
            nodes = {row["id"].removeprefix(prefix): row for row in inventory["nodes"]
                     if row.get("id", "").startswith(prefix)}
            keys = {name: row["key"] for name, row in nodes.items()}
            diamond = ("anchor", "left", "right", "diamond")
            cycle = ("cycle_a", "cycle_b")
            withheld = (*cycle, "cycle_follow")
            self.assertEqual(nodes["anchor"]["status"], "automatic")
            self.assertEqual(nodes["diamond"]["status"], "partial")
            for name in withheld:
                self.assertEqual((nodes[name]["status"], nodes[name]["emission"]),
                                 ("manual", "not_planned"))

            conversion = self.cli("convert", addon, project)
            emitted = {row["id"] for row in conversion["emitted"]}
            self.assertTrue({prefix + name for name in diamond} <= emitted)
            self.assertTrue({prefix + name for name in withheld}.isdisjoint(emitted))

            # A plausible host resource path can match without being tested or
            # coming from convert. It must not discharge the source cycle.
            write(project, "src/main/resources/data/grove_circuit/worldgen/feature/cycle_a.json", {})
            observed = self.cli("compare-project", addon, project, "--details")
            evidence = {row["key"]: row for row in observed["observations"]}
            after = self.cli("plan-port", addon, "--project", project, "--details", "--priority", "lexical")

            for name in (*diamond, "cycle_a"):
                with self.subTest(name=name):
                    key = keys[name]
                    self.assertEqual((evidence[key]["status"], evidence[key]["verification"]),
                                     ("present_resource", "not_run"))
                    self.assertEqual((before["work"][key]["action"], after["work"][key]["action"]),
                                     ("implement", "review_validate_existing"))
                    self.assertEqual(after["work"][key]["status"], nodes[name]["status"])
            for field in ("constraints", "cycles", "held", "frontiers"):
                self.assertEqual(before[field], after[field], field)
            waves = {key: i for i, wave in enumerate(after["frontiers"]) for key in wave}
            self.assertEqual([waves[keys[name]] for name in diamond], [0, 1, 1, 2])
            cycle_members = sorted(keys[name] for name in cycle)
            head = cycle_members[0]
            self.assertEqual(after["cycles"][head], cycle_members)
            self.assertEqual(after["held"][head], {"reason": "cycle", "waiting_on": []})
            self.assertEqual(after["held"][keys["cycle_follow"]],
                             {"reason": "upstream", "waiting_on": [head]})
            self.assertTrue(all(keys[name] not in waves for name in withheld))
