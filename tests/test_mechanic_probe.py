"""Public CLI contracts for the original consumption fixture and its native oracle."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tests.test_graph_probe import cli


MODULE = "tests.mechanic_probe"
MOD = "bedrock_port_gametest"
CASES = ("completion", "cancelled", "other_food")


def snapshot(root):
    return {path.relative_to(root).as_posix(): path.read_bytes()
            for path in root.rglob("*") if path.is_file()}


class MechanicProbeTests(unittest.TestCase):
    def test_build_writes_a_bound_scripted_food_without_overwriting_input(self):
        with TemporaryDirectory() as directory:
            root = Path(directory) / "input"
            self.assertEqual(cli(MODULE, "build", str(root)), (0, "", ""))
            files = snapshot(root)
            self.assertEqual(set(files), {"manifest.json", "items/star_cracker.json", "scripts/main.js"})
            manifest = json.loads(files["manifest.json"])
            script, = [module for module in manifest["modules"] if module["type"] == "script"]
            self.assertEqual(script["entry"], "scripts/main.js")
            self.assertEqual(manifest["dependencies"], [{"module_name": "@minecraft/server", "version": "2.0.0"}])
            item = json.loads(files["items/star_cracker.json"])["minecraft:item"]
            self.assertEqual(item["description"]["identifier"], "mechanic_probe:star_cracker")
            self.assertEqual(item["components"], {
                "minecraft:food": {"nutrition": 3, "saturation_modifier": 0.6, "can_always_eat": False},
                "minecraft:use_modifiers": {"use_duration": 1.25, "movement_modifier": 0.5},
                "minecraft:use_animation": "eat",
                "mechanic_probe:after_cracker": {},
            })
            self.assertIn(b'registerCustomComponent("mechanic_probe:after_cracker",', files[script["entry"]])
            self.assertEqual(cli(MODULE, "build", str(root)),
                             (1, "", "mechanic probe: destination already exists\n"))
            self.assertEqual(snapshot(root), files)

    def test_prepare_preserves_project_and_writes_independent_oracle(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            candidate = root / "candidate"
            candidate.mkdir()
            overlay = root / "evidence"
            self.assertEqual(cli(MODULE, "prepare", str(candidate), str(overlay)),
                             (1, "", "mechanic probe: generated Fabric project is not ready\n"))
            self.assertEqual(list(root.iterdir()), [candidate])
            for name in ("build.gradle", "settings.gradle", "src/main/resources/fabric.mod.json"):
                file = candidate / name
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text("untouched", encoding="utf-8")
            original = snapshot(candidate)
            self.assertEqual(cli(MODULE, "prepare", str(candidate), str(candidate / "oracle")),
                             (1, "", "mechanic probe: project and output must be separate directory trees\n"))
            self.assertEqual(snapshot(candidate), original)
            self.assertEqual(cli(MODULE, "prepare", str(candidate), str(overlay)), (0, "", ""))
            self.assertEqual(snapshot(candidate), original)
            files = snapshot(overlay)
            self.assertEqual(json.loads(files["overlay/resources/mechanic-probe-expectations.json"]), {
                "item": "mechanic_probe:star_cracker", "effect": "minecraft:night_vision",
                "duration": 137, "amplifier": 1, "particles": True, "use_ticks": 25, "nutrition": 3,
            })
            prefix = f"overlay/resources/data/{MOD}"
            self.assertEqual({path for path in files if "/test_instance/" in path},
                             {f"{prefix}/test_instance/{case}.json" for case in CASES})
            self.assertEqual(cli(MODULE, "prepare", str(candidate), str(overlay)),
                             (1, "", "mechanic probe: destination already exists\n"))
            self.assertEqual(snapshot(overlay), files)

    def test_private_expectations_enable_tag_control_without_changing_candidate(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            candidate = root / "candidate"
            (candidate / "src").mkdir(parents=True)
            for name in ("build.gradle", "settings.gradle"):
                (candidate / name).write_bytes(b"untouched")
            overlay, contract = root / "evidence", root / "expectations.json"
            data = {"item": "example:other_food", "effect": "minecraft:speed", "duration": 80,
                    "amplifier": 0, "particles": True, "use_ticks": 24, "nutrition": 2, "tag": "example-tag"}
            contract.write_text(json.dumps(dict(data, duration=True)), encoding="utf-8")
            rejected = snapshot(root)
            args = (MODULE, "prepare", str(candidate), str(overlay), "--expectations", str(contract))
            self.assertEqual(cli(*args), (1, "", "mechanic probe: invalid oracle expectations\n"))
            self.assertEqual(snapshot(root), rejected)
            contract.write_text(json.dumps(data), encoding="utf-8")
            self.assertEqual(cli(*args), (0, "", ""))
            resources = overlay / "overlay/resources"
            self.assertEqual(json.loads((resources / "mechanic-probe-expectations.json").read_bytes()), data)
            self.assertTrue((resources / f"data/{MOD}/test_instance/untagged.json").is_file())
            self.assertEqual(snapshot(candidate), {"build.gradle": b"untouched", "settings.gradle": b"untouched"})

    def test_check_requires_named_passes_not_merely_generated_files_or_exit_zero(self):
        cases = [f'<testcase name="{MOD}:{case}"/>' for case in CASES]
        untagged = f'<testcase name="{MOD}:untagged"/>'
        with TemporaryDirectory() as directory:
            path = Path(directory) / "results.xml"
            self.assertEqual(cli(MODULE, "check", str(path)),
                             (1, "", "mechanic probe: missing or invalid GameTest results\n"))
            self.assertFalse(path.exists())
            for rows, tagged, error in (
                (cases, False, None),
                (cases + [untagged], True, None),
                (cases, True, "expected exactly the named GameTest results"),
                (cases[:-1] + cases[:1], False, "expected exactly the named GameTest results"),
                (cases[:-1] + [f'<testcase name="{MOD}:other_food"><skipped/></testcase>'], False,
                 "GameTest did not pass: other_food"),
                ([f'<testcase name="{MOD}:completion"><failure>wrong effect</failure></testcase>', *cases[1:]],
                 False, "GameTest did not pass: completion"),
            ):
                with self.subTest(tagged=tagged, error=error):
                    data = ('<testsuite><testsuite>' + ''.join(rows) + '</testsuite></testsuite>').encode()
                    path.write_bytes(data)
                    args = ("--tagged",) if tagged else ()
                    expected = ((1, "", f"mechanic probe: {error}\n") if error else
                                (0, f"mechanic probe: {len(rows)} native GameTests passed\n", ""))
                    self.assertEqual(cli(MODULE, "check", str(path), *args), expected)
                    self.assertEqual(snapshot(Path(directory)), {"results.xml": data})
