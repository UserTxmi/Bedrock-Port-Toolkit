"""Public CLI checks for the original mob probe and its native test report."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tests.test_graph_probe import cli


MODULE = "tests.behavior_probe"
NAMESPACE = "bedrock_port_gametest"
CASES = ("physical", "pursuit", "player_excluded", "wheat", "empty_hand")


class BehaviorProbeTests(unittest.TestCase):
    def test_build_links_two_original_packs_and_preserves_existing_destination(self):
        with TemporaryDirectory() as directory:
            pack = Path(directory) / "input"
            self.assertEqual(cli(MODULE, "build", str(pack)), (0, "", ""))
            files = {path.relative_to(pack).as_posix(): path.read_bytes()
                     for path in pack.rglob("*") if path.is_file()}
            self.assertEqual(set(files), {"bp/manifest.json", "rp/manifest.json", "bp/entities/hinge.json",
                "rp/entity/hinge.entity.json", "rp/models/entity/hinge.geo.json",
                "rp/textures/entity/hinge.png", "rp/animations/hinge.animation.json"})
            bp, rp = (json.loads(files[f"{kind}/manifest.json"]) for kind in ("bp", "rp"))
            self.assertEqual(bp["dependencies"], [{"uuid": rp["header"]["uuid"], "version": [1, 0, 0]}])
            self.assertEqual(len({bp["header"]["uuid"], rp["header"]["uuid"],
                                  bp["modules"][0]["uuid"], rp["modules"][0]["uuid"]}), 4)
            entity = json.loads(files["bp/entities/hinge.json"])["minecraft:entity"]
            client = json.loads(files["rp/entity/hinge.entity.json"])["minecraft:client_entity"]["description"]
            self.assertEqual(entity["description"]["identifier"], "behavior_probe:hinge")
            self.assertEqual(client["identifier"], "behavior_probe:hinge")
            self.assertEqual(client["geometry"], {"default": "geometry.hinge_probe"})
            self.assertEqual(client["textures"], {"default": "textures/entity/hinge"})
            self.assertEqual(cli(MODULE, "build", str(pack)),
                             (1, "", "behavior probe: destination already exists\n"))
            self.assertEqual({path.relative_to(pack).as_posix(): path.read_bytes()
                              for path in pack.rglob("*") if path.is_file()}, files)

    def test_check_requires_each_named_required_native_result(self):
        cases = [f'<testcase name="{NAMESPACE}:{name}" classname="{NAMESPACE}"></testcase>' for name in CASES]
        with TemporaryDirectory() as directory:
            path = Path(directory) / "results.xml"
            for rows, message in (
                (cases, None),
                (cases[:-1], "expected exactly five named GameTest results"),
                (cases[:-1] + cases[:1], "expected exactly five named GameTest results"),
                ([cases[0].replace('</testcase>', '<failure>wrong width</failure></testcase>'), *cases[1:]],
                 "GameTest did not pass: physical"),
                ([*cases[:-1], cases[-1].replace('</testcase>', '<skipped/></testcase>')],
                 "GameTest did not pass: empty_hand"),
            ):
                with self.subTest(message=message):
                    data = ('<testsuite><testsuite>' + ''.join(rows) + '</testsuite></testsuite>').encode()
                    path.write_bytes(data)
                    expected = (0, "behavior probe: five native GameTests passed\n", "")
                    if message:
                        expected = (1, "", f"behavior probe: {message}\n")
                    self.assertEqual(cli(MODULE, "check", str(path)), expected)
                    self.assertEqual(path.read_bytes(), data)
                    self.assertEqual(list(Path(directory).iterdir()), [path])

    def test_run_rejects_missing_project_before_creating_output(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertEqual(cli(MODULE, "run", str(root / "missing"), str(root / "evidence"),
                                 "--cache", str(root / "cache")),
                             (1, "", "behavior probe: generated Fabric project is not ready\n"))
            self.assertEqual(list(root.iterdir()), [])
