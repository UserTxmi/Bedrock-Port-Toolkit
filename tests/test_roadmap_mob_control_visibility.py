"""Offline guardrails for the Java visibility probe; no Minecraft run."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

from tests import behavior_probe
from tests.roadmap_mob_control_assets import visibility


def cli(module, *args):
    return subprocess.run([sys.executable, "-B", "-m", module, *map(str, args)],
                          text=True, capture_output=True, check=True)


def snapshot(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


class MobControlStagingTests(unittest.TestCase):
    def test_generated_goal_variant_is_read_only_and_both_cases_are_staged(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, candidate, out = [root / x for x in ("input", "candidate", "staged")]
            cli("tests.behavior_probe", "build", source, "--goals")
            cli("bedrock_port", "generate-mob", source, candidate, "--entity", "behavior_probe:hinge")
            before = snapshot(candidate)
            cli("tests.roadmap_mob_control_assets.visibility", "prepare", candidate, out)
            self.assertEqual(snapshot(candidate), before)
            self.assertEqual(snapshot(out / "project"), {
                k: v for k, v in before.items() if k.startswith("src/") or k in visibility.BUILD_FILES})
            meta = out / "overlay/resources/fabric.mod.json"
            self.assertIn("bedrockport.mobcontrol.TargetVisibility", json.loads(meta.read_bytes())["entrypoints"]["main"])
            case_dir = meta.parent / "data" / visibility.MOD / "test_instance"
            self.assertEqual({p.stem for p in case_dir.glob("*.json")}, set(visibility.CASES))
            for case in visibility.CASES:
                self.assertEqual(json.loads((case_dir / (case + ".json")).read_bytes())["function"],
                                 f"{visibility.MOD}:{case}")

    def test_result_checker_never_passes_when_a_control_is_missing_or_did_not_pass(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "results.xml"
            names = visibility.CASES
            for err in (None, "skip", "failure", "error", "missing", "duplicate"):
                with self.subTest(err=err):
                    root = ElementTree.Element("testsuite")
                    suite = ElementTree.SubElement(root, "testsuite")
                    cases = names[:1] if err == "missing" else names + names[-1:] if err == "duplicate" else names
                    for name in cases:
                        node = ElementTree.SubElement(suite, "testcase", name=f"{visibility.MOD}:{name}")
                        if err in ("skip", "failure", "error") and name == names[-1]:
                            ElementTree.SubElement(node, "skipped" if err == "skip" else err)
                    ElementTree.ElementTree(root).write(path)
                    if err is None:
                        visibility.check(path)
                    else:
                        with self.assertRaises(ValueError):
                            visibility.check(path)

    def test_combined_overlay_retains_the_original_goals_content_and_adds_only_two(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, candidate, original, combined, cache = [
                root / x for x in ("input", "candidate", "original", "combined", "cache")]
            cli("tests.behavior_probe", "build", source, "--goals")
            cli("bedrock_port", "generate-mob", source, candidate, "--entity", "behavior_probe:hinge")
            (cache / "caches").mkdir(parents=True)
            # Exercise the existing staging path as comparison, never invoke Gradle or parse fake native results.
            with patch.object(behavior_probe, "_gradle") as launcher, patch.object(behavior_probe, "check"):
                behavior_probe.run(candidate, original, cache, sys.executable, goals=True)
            launcher.assert_called_once()
            cli("tests.roadmap_mob_control_assets.visibility", "prepare", candidate, combined, "--combined")
            before, after = (p / "overlay" for p in (original, combined))
            self.assertEqual(
                (before / "java/bedrockport/behaviorprobe/BehaviorTests.java").read_bytes(),
                (after / "java/BehaviorTests.java").read_bytes())
            cases = f"resources/data/{visibility.MOD}/test_instance"
            old_cases = {"retaliation", "player_look", "idle_look"}
            self.assertEqual({p.stem for p in (before / cases).glob("*.json")}, old_cases)
            self.assertEqual({p.stem for p in (after / cases).glob("*.json")}, old_cases | set(visibility.CASES))
            for name in old_cases:
                rel = Path(cases) / f"{name}.json"
                self.assertEqual((before / rel).read_bytes(), (after / rel).read_bytes())
            nbt = f"resources/data/{visibility.MOD}/structure/arena.nbt"
            self.assertEqual((before / nbt).read_bytes(), (after / nbt).read_bytes())
            data = json.loads((after / "resources/fabric.mod.json").read_bytes())
            self.assertEqual(data["entrypoints"]["main"], ["bedrockport.behaviorprobe.BehaviorTests",
                                                           "bedrockport.mobcontrol.TargetVisibility"])

    def test_combined_gate_rejects_invalid_original_and_new_results(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "results.xml"
            names = ["retaliation", "player_look", "idle_look", *visibility.CASES]
            for suspect in ("retaliation", "never_acquire_behind_wall"):
                for mode in ("ok", "missing", "duplicate", "skipped", "failure", "error"):
                    with self.subTest(suspect=suspect, mode=mode):
                        root = ElementTree.Element("testsuite")
                        suite = ElementTree.SubElement(root, "testsuite")
                        cases = [name for name in names if name != suspect] if mode == "missing" else names.copy()
                        if mode == "duplicate":
                            cases.append(suspect)
                        for name in cases:
                            node = ElementTree.SubElement(suite, "testcase", name=f"{visibility.MOD}:{name}")
                            if name == suspect and mode in {"skipped", "failure", "error"}:
                                ElementTree.SubElement(node, mode)
                        ElementTree.ElementTree(root).write(path)
                        if mode == "ok":
                            cli("tests.roadmap_mob_control_assets.visibility", "check", path, "--combined")
                            with self.assertRaises(ValueError):
                                visibility.check(path)
                        else:
                            with self.assertRaises(ValueError):
                                visibility.check(path, combined=True)
