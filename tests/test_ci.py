import itertools
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
import zipfile


_REPORT = "build/test-results/gameTest/results.xml"
_JAR = "build/libs/bedrock-port-generated-1.0.0.jar"
_NAMES = ("item/claylab/chip", "block/claylab/tile", "recipe_shaped/claylab/tile_recipe")
_CASES = tuple(f'<testcase name="bedrock_port_gametest:{name}"/>' for name in _NAMES)
_ADVANCED_NAMES = (
    "block/enamelworks/tile", "block_pillar/enamelworks/spindle", "item/enamelworks/chip",
    "item_equipment/enamelworks/stylus", "item_equipment/enamelworks/visor",
    "recipe_shaped/enamelworks/tile_recipe", "recipe_shapeless/enamelworks/press_tile",
    "recipe_furnace/enamelworks/fire_tile",
)
_ADVANCED_CASES = tuple(f'<testcase name="bedrock_port_gametest:{name}"/>' for name in _ADVANCED_NAMES)


class WorkflowTriggerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(__file__).resolve().parents[1] / ".github/workflows/ci.yml"
        cls.workflow = path.read_text(encoding="utf-8")

    def test_full_ci_targets_main_roadmap_tags_and_manual_runs(self):
        # The test suite uses only the standard library; check the small YAML header.
        events = re.search(r"^on:\n((?:^  [^\n]+\n)+)", self.workflow, re.M)
        self.assertIsNotNone(events)
        self.assertEqual(events.group(1).splitlines(), [
            "  push:",
            "    branches: [main, development/roadmap]",
            "    tags: ['**']",
            "  pull_request:",
            "    branches: [main, development/roadmap]",
            "  workflow_dispatch:",
        ])

    def test_only_first_attempts_of_the_same_pr_can_cancel_runs(self):
        block = re.search(r"^concurrency:\n((?:^  [^\n]+\n)+)", self.workflow, re.M)
        self.assertIsNotNone(block)
        self.assertIn(
            "${{ github.workflow }}-${{ github.event_name == 'pull_request' && github.run_attempt == '1' "
            "&& format('pr-{0}', github.event.pull_request.number) "
            "|| format('run-{0}-{1}', github.run_id, github.run_attempt) }}",
            " ".join(block.group(1).split()),
        )
        self.assertIn(
            "  cancel-in-progress: ${{ github.event_name == 'pull_request' && github.run_attempt == '1' }}",
            block.group(1).splitlines(),
        )


class WorkflowJobTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(__file__).resolve().parents[1] / ".github/workflows/ci.yml"
        workflow = path.read_text(encoding="utf-8")
        # Read only the small job envelope; native step scripts are tested separately.
        jobs = workflow.split("\njobs:\n", 1)[1]
        sections = re.split(r"^  ([a-z][a-z0-9_-]*):\n", jobs, flags=re.M)
        cls.jobs = dict(zip(sections[1::2], sections[2::2]))

    def test_workers_run_independently_and_the_suite_runs_once(self):
        self.assertEqual(set(self.jobs), {"python", "fabric", "verify"})
        for job in ("python", "fabric"):
            with self.subTest(job=job):
                worker = self.jobs[job]
                self.assertNotRegex(worker, r"(?m)^    (?:needs|if):")
                self.assertNotIn("continue-on-error:", worker)
                self.assertIn("persist-credentials: false", worker)
                self.assertIn("python-version: '3.11'", worker)
        self.assertEqual(self.jobs["python"].count("- run: python -B -m unittest discover"), 1)
        self.assertNotIn("unittest discover", self.jobs["fabric"])
        self.assertNotIn("setup-gradle", self.jobs["python"])
        for marker in ("setup-gradle", "build runGameTest", "xvfb-run"):
            self.assertIn(marker, self.jobs["fabric"])

    def test_gate_requires_both_jobs_even_after_failure_or_skip(self):
        gate = self.jobs["verify"]
        for line in ("    needs: [python, fabric]", "    if: ${{ always() }}", "    permissions: {}",
                     "          PYTHON_RESULT: ${{ needs.python.result }}",
                     "          FABRIC_RESULT: ${{ needs.fabric.result }}"):
            self.assertIn(line, gate.splitlines())
        self.assertNotIn("continue-on-error:", gate)
        self.assertNotIn("uses:", gate)
        self.assertEqual(gate.count("if:"), 1)

    @unittest.skipUnless(shutil.which("bash"), "the CI gate runs in bash")
    def test_actual_gate_script_fails_closed_for_each_worker_result(self):
        gate = self.jobs["verify"]
        script = re.search(r"^        run: \|\n((?:^          [^\n]*\n)+)", gate, re.M)
        self.assertIsNotNone(script)
        statuses = ("success", "failure", "skipped", "cancelled", "", "unknown")
        for python, fabric in itertools.product(statuses, repeat=2):
            with self.subTest(python=python, fabric=fabric):
                result = subprocess.run(
                    ["bash", "-e", "-o", "pipefail", "-c", textwrap.dedent(script.group(1))],
                    env={**os.environ, "PYTHON_RESULT": python, "FABRIC_RESULT": fabric},
                    capture_output=True, text=True,
                )
                self.assertEqual(result.returncode == 0, python == fabric == "success")


class WorkflowProbeTests(unittest.TestCase):
    def test_added_probe_steps_use_discoverable_commands_and_valid_bash(self):
        root = Path(__file__).resolve().parents[1]
        workflow = (root / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        steps = dict(re.findall(r"^      - name: ([^\n]+)\n(?:(?:^        [^\n]+\n)*?)"
                                r"^        run: \|\n((?:^          [^\n]*\n)+)", workflow, re.M))
        bash = shutil.which("bash")
        for name, module, modes, flag in (
            ("Verify Position Lab block entities and predicates", "structure_position_probe",
             {"build", "prepare", "check"}, None),
            ("Verify red dye crafting with an independent oracle", "red_dye_probe",
             {"build", "prepare", "check"}, "--oracle"),
            ("Verify Hinge observation and retaliation", "behavior_probe",
             {"build", "run", "check"}, "--goals"),
            ("Verify Frontier Survey random and default orientation", "frontier_probe",
             {"build", "source", "run", "check"}, "--variant"),
            ("Verify recipe metadata with an independent oracle", "recipe_metadata_probe",
             {"build", "prepare", "check"}, None),
            ("Verify same-ID block placer with an independent oracle", "test_same_id_placer",
             {"build", "prepare", "check"}, None),
            ("Verify Frontier Survey issue #12 placement boundaries", "frontier_probe",
             {"build", "source", "run", "check"}, "--variant"),
        ):
            with self.subTest(step=name):
                self.assertTrue(name in steps, f"Missing workflow step: {name}")
                script = steps[name]
                if bash:
                    result = subprocess.run([bash, "-n"], input=script, capture_output=True, text=True)
                    self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
                commands = [shlex.split(line) for line in script.replace("\\\n", " ").splitlines()
                            if f"python -B -m tests.{module} " in line]
                self.assertEqual({command[command.index("-m") + 2] for command in commands}, modes)
                for command in commands:
                    module_index = command.index("-m")
                    executable = command[module_index:module_index + 3]
                    result = subprocess.run([sys.executable, "-B", *executable, "--help"], cwd=root,
                                            capture_output=True, text=True)
                    self.assertEqual((result.returncode, result.stderr), (0, ""))
                    self.assertTrue(result.stdout.startswith("usage: "))
                    options = {arg.removesuffix(";") for arg in command[module_index + 3:] if arg.startswith("--")}
                    for option in options:
                        self.assertIn(option, result.stdout)
                    if flag and (flag != "--oracle" or executable[-1] == "check"):
                        self.assertIn(flag, options)
                    if name == "Verify Frontier Survey issue #12 placement boundaries":
                        self.assertEqual(command[command.index("--variant") + 1].removesuffix(";"), "issue12")
                if module == "test_same_id_placer":
                    steps_in_order = ['tests.test_same_id_placer build "$scratch/input"',
                                      'bedrock_port convert "$scratch/input" "$scratch/candidate"',
                                      'tests.test_same_id_placer prepare "$scratch/candidate" "$scratch/overlay"',
                                      'gradle --offline', '-p "$scratch/candidate"',
                                      '-I "$scratch/overlay/overlay.gradle"', 'build runGameTest',
                                      'tests.test_same_id_placer check "$scratch/candidate"']
                    offsets = [script.index(step) for step in steps_in_order]
                    self.assertEqual(offsets, sorted(offsets))
                if module == "recipe_metadata_probe":
                    steps_in_order = ["tests.recipe_metadata_probe build",
                                      "tools.family_benchmark check recipe-source", "bedrock_port convert",
                                      "tools.family_benchmark check recipe-artifacts",
                                      "tests.recipe_metadata_probe prepare", "gradle --offline",
                                      '"$scratch/overlay/overlay.gradle"', "build runGameTest",
                                      "tests.recipe_metadata_probe check"]
                    offsets = [script.index(step) for step in steps_in_order]
                    self.assertEqual(offsets, sorted(offsets))
                    result = subprocess.run([sys.executable, "-B", "-m", "tools.family_benchmark", "check", "--help"],
                                            cwd=root, capture_output=True, text=True)
                    self.assertEqual((result.returncode, result.stderr), (0, ""))
                    for kind in ("recipe-source", "recipe-artifacts"):
                        self.assertIn(kind, result.stdout)


class BuildVerificationTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.project = Path(scratch.name)
        self.report = self.project / _REPORT
        self.jar = self.project / _JAR
        self.report.parent.mkdir(parents=True)
        self.jar.parent.mkdir(parents=True)
        self.write_report(*_CASES)
        self.write_jar()

    def write_report(self, *cases, nested=False):
        body = "".join(cases)
        if nested:
            body = body.replace("<testcase ", '<testcase classname="fabric-gametest-api-v1:empty" time="0.003" ')
            xml = ('<?xml version="1.0" encoding="UTF-8" standalone="no"?>'
                   '<testsuite><testsuite time="3.002" timestamp="2026-11-29T01:44:54Z">'
                   f'{body}</testsuite></testsuite>')
        else:
            xml = f'<testsuite tests="{len(cases)}">{body}</testsuite>'
        self.report.write_text(xml, encoding="utf-8")

    def write_jar(self, *extra_names, mod_id="bedrock_port_generated"):
        with zipfile.ZipFile(self.jar, "w") as jar:
            jar.writestr("fabric.mod.json", json.dumps({"id": mod_id}))
            jar.writestr("bedrockport/generated/GeneratedMod.class", b"")
            for name in extra_names:
                jar.writestr(name, b"")

    def verify(self, error=None, *, namespace="claylab", count=3):
        before = [path.read_bytes() if path.exists() else None for path in (self.report, self.jar)]
        result = subprocess.run(
            [sys.executable, "-B", "-m", "tools.verify_build", str(self.project), namespace],
            cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True,
        )
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (1, "", f"{error}\n") if error else
                         (0, f"{namespace}: verified {count} GameTests and the production JAR.\n", ""))
        self.assertEqual([path.read_bytes() if path.exists() else None for path in (self.report, self.jar)], before)

    def test_valid_report_and_jar_for_each_fixture(self):
        self.verify()
        self.write_report(*(case.replace("claylab", "pixelkiln") for case in reversed(_CASES)))
        self.verify(namespace="pixelkiln")

    def test_advanced_fixture_verifies_eight_games_and_production_jar(self):
        self.write_report(*reversed(_ADVANCED_CASES), nested=True)
        self.verify(namespace="enamelworks", count=8)

    def test_advanced_fixture_requires_exact_named_cases(self):
        for cases in (_ADVANCED_CASES[:-1], (*_ADVANCED_CASES, '<testcase name="other"/>'),
                      (*_ADVANCED_CASES[:-1], _ADVANCED_CASES[0]),
                      (*_ADVANCED_CASES[:-1], _ADVANCED_CASES[-1].replace("enamelworks", "pixelkiln"))):
            with self.subTest(cases=cases):
                self.write_report(*cases, nested=True)
                self.verify(f"{_REPORT}: expected exactly the eight GameTests for enamelworks", namespace="enamelworks")

    def test_advanced_fixture_requires_each_case_to_pass(self):
        for tag in ("failure", "error", "skipped"):
            with self.subTest(tag=tag):
                failed = _ADVANCED_CASES[-1].replace("/>", f"><{tag}/></testcase>")
                self.write_report(*_ADVANCED_CASES[:-1], failed, nested=True)
                self.verify(f"{_REPORT}: bedrock_port_gametest:{_ADVANCED_NAMES[-1]} did not pass",
                            namespace="enamelworks")

    def test_advanced_fixture_jar_excludes_gametest_content(self):
        self.write_report(*_ADVANCED_CASES, nested=True)
        name = "data/bedrock_port_gametest/test_instance/block_pillar/enamelworks/spindle.json"
        self.write_jar(name)
        self.verify(f"{_JAR}: contains GameTest entry {name}", namespace="enamelworks")

    def test_nested_fabric_report_passes(self):
        self.write_report(_CASES[1], _CASES[0], _CASES[2], nested=True)
        self.verify()

    def test_missing_or_invalid_report(self):
        self.report.unlink()
        self.verify(f"{_REPORT}: report is missing")
        self.report.write_text("<testsuite>", encoding="utf-8")
        self.verify(f"{_REPORT}: invalid XML")

    def test_report_requires_exact_named_cases(self):
        for nested in (False, True):
            for cases in ((), (*_CASES[:2], _CASES[1]), (*_CASES, '<testcase name="other"/>'),
                          (*_CASES[:2], _CASES[2].replace("claylab", "pixelkiln"))):
                with self.subTest(cases=cases, nested=nested):
                    self.write_report(*cases, nested=nested)
                    self.verify(f"{_REPORT}: expected exactly the item, block, and recipe GameTests for claylab")

    def test_report_requires_each_case_to_pass(self):
        for nested in (False, True):
            for tag in ("failure", "error", "skipped"):
                with self.subTest(tag=tag, nested=nested):
                    failed = _CASES[2].replace("/>", f"><{tag}/></testcase>")
                    self.write_report(*_CASES[:2], failed, nested=nested)
                    self.verify(f"{_REPORT}: bedrock_port_gametest:{_NAMES[2]} did not pass")

    def test_missing_or_invalid_production_jar(self):
        self.jar.unlink()
        self.verify(f"{_JAR}: production JAR is missing")
        self.jar.write_bytes(b"not a ZIP file")
        self.verify(f"{_JAR}: invalid JAR")

    def test_production_jar_excludes_gametest_content(self):
        for name in ("bedrockport/gametest/GeneratedGameTests.class",
                     "data/bedrock_port_gametest/test_instance/item/claylab/chip.json"):
            with self.subTest(name=name):
                self.write_jar(name)
                self.verify(f"{_JAR}: contains GameTest entry {name}")
        self.write_jar(mod_id="bedrock_port_gametest")
        self.verify(f"{_JAR}: does not contain the production mod")
