"""Public CLI evidence for the #16 stair near-miss and its controls."""
import copy
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tests.fixtures import _bytes, _pack, _uuid


class ShapeEvidenceTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.source = self.root / "addon"
        self.behavior, self.resources = _pack("lab", "Shape Lab", 100, extra=False)
        self.block_path = "blocks/step.json"
        self.model_path = "models/blocks/step.geo.json"
        definition = self.behavior[self.block_path] = copy.deepcopy(self.behavior["blocks/tile.json"])
        self.block = definition["minecraft:block"]
        self.block["description"] = {"identifier": "lab:step", "traits": {
            "minecraft:placement_position": {"enabled_states": ["minecraft:vertical_half"]},
            "minecraft:placement_direction": {"enabled_states": ["minecraft:cardinal_direction"]},
        }}
        self.box = {"origin": [-8, 0, -8], "size": [16, 8, 16]}
        self.block["components"].update({"minecraft:geometry": {"identifier": "geometry.lab.step"},
            "minecraft:collision_box": self.box,
            "minecraft:selection_box": {"origin": [-8, 0, -8], "size": [16, 16, 16]}})
        self.cubes = [{"origin": [-8, 0, -8], "size": [16, 8, 16], "uv": [0, 0]},
                      {"origin": [-8, 8, 0], "size": [16, 8, 8], "uv": [0, 24]}]
        self.resources[self.model_path] = {"format_version": "1.21.0", "minecraft:geometry": [{
            "description": {"identifier": "geometry.lab.step", "texture_width": 64, "texture_height": 64},
            "bones": [{"name": "step", "cubes": self.cubes}],
        }]}

    def put(self, pack, path, data):
        target = self.source / pack / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(_bytes(data))

    def write_pack(self):
        for prefix, files in (("Logic", self.behavior), ("Art", self.resources)):
            for path, data in files.items():
                self.put(prefix, path, data)

    def cli(self, *args, project=None):
        def snapshot(path):
            return {p.relative_to(path): p.read_bytes() for p in path.rglob("*") if p.is_file()}
        before = snapshot(self.source)
        host = snapshot(project) if project else None
        run = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", *map(str, args)],
                             capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(snapshot(self.source), before)
        if project:
            self.assertEqual(snapshot(project), host)
        self.assertEqual((run.returncode, run.stderr), (0, ""), run.stderr)
        report = json.loads(run.stdout)
        self.assertEqual(run.stdout, json.dumps(report, indent=2, sort_keys=True) + "\n")
        return report

    def inspect(self, *args):
        return self.cli("inspect", self.source, "--unified", *args)

    def test_compact_inspect_and_plan_separate_candidate_from_emission(self):
        self.write_pack()
        report = self.inspect()
        candidate, = report.get("shape_candidates", [])
        self.assertEqual(candidate, {
            "id": "lab:step", "source": "Logic/blocks/step.json", "family": "stairs",
            "candidate_class": "StairBlock", "parity": "not_verified",
            "geometry": {"id": "geometry.lab.step", "source": "Art/models/blocks/step.geo.json",
                         "entry": "minecraft:geometry[0]", "pack_uuid": _uuid(102),
                         "basis": "two axis-aligned cuboids form a straight stair profile"},
            "traits": ["minecraft:cardinal_direction", "minecraft:vertical_half"],
            "collision": {"status": "conflict", "field": "minecraft:collision_box", "value": self.box,
                          "reason": "Base collision box omits the visible tread"},
            "blockers": ["Waterlogging behavior is unverified"],
            "validation": ["Compare source and Java placement, facing, half and neighbor-driven corners",
                           "Compare occupied collision and selection shapes for resolved states against vanilla stairs",
                           "Test jump-free player traversal up and down against vanilla stairs",
                           "Verify waterlogging and any callback effects before choosing a native implementation"],
        })
        self.assertEqual(self.inspect("--details")["shape_candidates"], [candidate])
        self.assertNotIn("shape_candidates", self.inspect("--family", "item"))
        output = self.root / "fabric"
        converted = self.cli("convert", self.source, output)
        self.assertEqual({row["id"] for row in converted["emitted"]}, {"lab:tile", "lab:chip", "lab:tile_recipe"})
        self.assertFalse(any(b"lab:step" in p.read_bytes() for p in (output / "src").rglob("*.*") if p.is_file()))
        registry = output / "src/main/java/host/Existing.java"
        registry.parent.mkdir(parents=True)
        registry.write_text('''package host;
import net.minecraft.core.Registry;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.resources.Identifier;
class Existing {
    static void register(net.minecraft.world.level.block.Block block) {
        Registry.register(BuiltInRegistries.BLOCK, Identifier.parse("lab:step"), block);
    }
}
''', encoding="utf-8")
        plan = self.cli("plan-port", self.source, "--project", output, "--family", "block", project=output)
        self.assertEqual(plan["shape_candidates"], [candidate])
        detailed = self.inspect("--details", "--family", "block")
        node, = [row for row in detailed["nodes"] if row.get("id") == "lab:step"]
        self.assertEqual((node["status"], node["emission"], node["reason"]), ("manual", "not_planned",
            "stair traits do not establish native corner, geometry, collision or waterlogging behavior"))
        planned = self.cli("plan-port", self.source, "--details", "--family", "block")
        self.assertEqual(planned["work"][node["key"]]["status"], "manual")
        hosted = self.cli("plan-port", self.source, "--project", output, "--details", "--family", "block", project=output)
        self.assertEqual(hosted["work"][node["key"]]["action"], "review_validate_existing")

    def test_permutation_callback_and_unverified_collision_remain_distinct(self):
        del self.block["components"]["minecraft:collision_box"]
        self.block["permutations"] = [{"condition": "q.block_state('minecraft:vertical_half') == 'top'",
            "components": {"minecraft:collision_box": True, "lab:unknown_callback": {}}}]
        manifest = self.behavior["manifest.json"]
        manifest["modules"].append({"type": "script", "entry": "scripts/main.js", "language": "javascript"})
        self.behavior["scripts/main.js"] = "unverifiedOperation();\n"
        self.write_pack()
        candidate, = self.inspect().get("shape_candidates", [])
        self.assertEqual(candidate["collision"], {"status": "unverified", "field": "minecraft:collision_box",
                                                 "reason": "No supported explicit base collision box"})
        self.assertEqual(candidate["blockers"], ["Waterlogging behavior is unverified",
            "Geometry and collision overrides in permutations are unverified", "Script effects are unverified"])
        self.assertEqual(candidate["callback"], {"component": "lab:unknown_callback",
            "pointer": ["minecraft:block", "permutations", 0, "components", "lab:unknown_callback"], "count": 1})

    def test_explicit_full_box_conflicts_by_filling_the_recess(self):
        self.block["components"]["minecraft:collision_box"] = True
        self.write_pack()
        candidate, = self.inspect()["shape_candidates"]
        self.assertEqual(candidate["collision"], {"status": "conflict", "field": "minecraft:collision_box", "value": True,
                                                 "reason": "Base collision box fills space outside the visible step"})

    def test_stair_hint_uses_visible_dependencies_not_global_export_collisions(self):
        self.write_pack()
        candidate, = self.inspect()["shape_candidates"]
        _, other = _pack("other", "Other Art", 200, extra=False)
        self.put("Other", "manifest.json", other["manifest.json"])
        self.put("Other", self.model_path, self.resources[self.model_path])

        unlinked = self.inspect("--details")
        self.assertEqual(unlinked.get("shape_candidates"), [candidate])
        models = [node for node in unlinked["nodes"] if node.get("id") == "geometry.lab.step"]
        self.assertEqual([(node["source"], node["status"], node["reason"]) for node in models], [
            (f"Art/{self.model_path}", "blocked", "Conflicting visual export identifier"),
            (f"Other/{self.model_path}", "blocked", "Conflicting visual export identifier"),
        ])
        plan = self.cli("plan-port", self.source, "--family", "block")
        self.assertEqual(plan.get("shape_candidates"), [candidate])

        manifest = self.behavior["manifest.json"]
        header = other["manifest.json"]["header"]
        manifest["dependencies"].append({"uuid": header["uuid"], "version": header["version"]})
        self.put("Logic", "manifest.json", manifest)
        linked = self.inspect("--details")
        self.assertNotIn("shape_candidates", linked)
        self.assertTrue(any(row["target"] == "geometry.lab.step" and row["resolution"] == "ambiguous"
                            for row in linked["requirements"]))
        self.assertNotIn("shape_candidates", self.cli("plan-port", self.source, "--family", "block"))

    def test_missing_or_wrong_version_geometry_dependency_remains_closed(self):
        self.write_pack()
        manifest = self.behavior["manifest.json"]
        for uuid, version in ((_uuid(102), [9, 9, 9]), (_uuid(999), [1, 0, 0])):
            with self.subTest(uuid=uuid, version=version):
                manifest["dependencies"] = [{"uuid": uuid, "version": version}]
                self.put("Logic", "manifest.json", manifest)
                report = self.inspect("--details")
                self.assertNotIn("shape_candidates", report)
                self.assertTrue(any(row["target"] == uuid and row["resolution"] in {"missing", "unresolved"}
                                    for row in report["requirements"]))
                self.assertNotIn("shape_candidates", self.cli("plan-port", self.source, "--family", "block"))

    def test_no_candidate_from_name_texture_traits_or_unlinked_geometry_alone(self):
        self.write_pack()
        definition = self.behavior[self.block_path]
        for case in ("name and texture", "geometry without placement traits", "wrong dependency version",
                     "traits with slab geometry", "duplicate model declaration"):
            with self.subTest(case=case):
                self.write_pack()
                block = copy.deepcopy(definition)
                body = block["minecraft:block"]
                if case == "name and texture":
                    body["description"]["identifier"] = "lab:stair"
                    body["components"]["minecraft:geometry"] = "minecraft:geometry.full_block"
                    del body["description"]["traits"]
                    del body["components"]["minecraft:collision_box"]
                    del body["components"]["minecraft:selection_box"]
                elif case == "geometry without placement traits":
                    del body["description"]["traits"]
                elif case == "wrong dependency version":
                    manifest = copy.deepcopy(self.behavior["manifest.json"])
                    manifest["dependencies"][0]["version"] = [9, 9, 9]
                    self.put("Logic", "manifest.json", manifest)
                elif case == "traits with slab geometry":
                    model = copy.deepcopy(self.resources[self.model_path])
                    model["minecraft:geometry"][0]["bones"][0]["cubes"].pop()
                    self.put("Art", self.model_path, model)
                else:
                    model = copy.deepcopy(self.resources[self.model_path])
                    model["minecraft:geometry"] *= 2
                    self.put("Art", self.model_path, model)
                self.put("Logic", self.block_path, block)
                report = self.inspect("--details", "--family", "block")
                self.assertNotIn("shape_candidates", report)
                if case == "name and texture":
                    self.assertEqual({node["status"] for node in report["nodes"]}, {"automatic"})
