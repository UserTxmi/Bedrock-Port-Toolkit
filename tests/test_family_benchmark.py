"""Behavior-level checks for the public family benchmark comparator."""
import json
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
import unittest

from tests.recipe_metadata_probe import build
from tests.test_graph_probe import cli


MODULE = "tools.family_benchmark"
MOD = "bedrock_port_gametest"
NS = "recipe_metadata_probe"


def write_json(path, document):
    path.write_text(json.dumps(document), encoding="utf-8")


class FamilyBenchmarkTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.source = self.root / "source"
        build(self.source)

    def snapshot(self):
        return {path.relative_to(self.root): path.read_bytes()
                for path in self.root.rglob("*") if path.is_file()}

    def check(self, kind, *paths, error=None):
        before = self.snapshot()
        result = cli(MODULE, "check", kind, *map(str, paths))
        self.assertEqual(result, (1, "", f"family benchmark: {error}\n") if error else
                         (0, f"family benchmark: {kind} verified\n", ""))
        self.assertEqual(self.snapshot(), before)

    def test_recipe_source_control_rejects_changed_unlock_and_extra_recipe(self):
        self.check("recipe-source", self.source)
        path = self.source / "logic/recipes/alternatives.json"
        original = path.read_bytes()
        changed = json.loads(original)
        changed["minecraft:recipe_shaped"]["unlock"][1]["item"] = "minecraft:ink_sac"
        write_json(path, changed)
        self.check("recipe-source", self.source, error="source declaration differs: logic/recipes/alternatives.json")
        path.write_bytes(original)
        (path.parent / "extra.json").write_bytes(original)
        self.check("recipe-source", self.source, error="source recipe membership differs")

    def test_recipe_artifact_control_requires_exact_resources_and_contents(self):
        project = self.root / "project"
        self.assertEqual(cli("bedrock_port", "convert", str(self.source), str(project))[::2], (0, ""))
        resources = project / "src/generated/main/resources"
        self.check("recipe-artifacts", resources)
        path = resources / f"data/{NS}/recipe/grouped_peer.json"
        changed = json.loads(path.read_bytes())
        changed["result"]["count"] = 1
        write_json(path, changed)
        self.check("recipe-artifacts", resources, error=f"artifact content differs: data/{NS}/recipe/grouped_peer.json")
        changed["result"]["count"] = 2
        write_json(path, changed)
        (path.parent / "extra.json").write_bytes(path.read_bytes())
        self.check("recipe-artifacts", resources, error="recipe/advancement artifact membership differs")

    def test_native_oracle_requires_specific_mutation_failure_not_any_failure(self):
        names = [f"recipe_metadata_oracle/{name}" for name in
                 ("unrelated", "custom_alternative_only", "vanilla_alternative_only", "group_and_result")]
        names.extend(f"{kind}/{NS}/{name}" for kind, ids in (
            ("recipe_shaped", ("single", "alternatives", "control")),
            ("recipe_shapeless", ("grouped", "grouped_peer", "ungrouped")),
            ("item", ("input", "output")),
        ) for name in ids)
        names.append("recipe_shapeless/recipe_metadata_foreign/grouped")
        report = self.root / "report.xml"

        def write(case=None, diagnostic=""):
            cases = [f'<testcase name="{MOD}:{name}">{diagnostic if name == case else ""}</testcase>'
                     for name in names]
            report.write_text(f'<testsuite><testsuite>{"".join(cases)}</testsuite></testsuite>', encoding="utf-8")

        failure = f"{MOD}:recipe_metadata_oracle/group_and_result"
        write()
        self.check("recipe-runtime", report)
        positive = report.read_text(encoding="utf-8")
        report.write_text(positive.replace(f'<testcase name="{MOD}:{names[-1]}"></testcase>', ""), encoding="utf-8")
        self.check("recipe-runtime", report, error="native GameTest membership differs")
        report.write_text(positive, encoding="utf-8")
        self.check("recipe-mutation", report, error="native mutation survived")
        write("recipe_metadata_oracle/group_and_result",
              f'<failure message="Wrong loaded group for {NS}:grouped"/>')
        self.check("recipe-runtime", report, error=f"native GameTest did not pass: {failure}")
        self.check("recipe-mutation", report)
        write("recipe_metadata_oracle/group_and_result", '<failure message="GameTest timed out"/>')
        self.check("recipe-mutation", report, error="native mutation did not produce the expected group assertion")
        write("recipe_metadata_oracle/unrelated", "<skipped/>")
        self.check("recipe-mutation", report, error=f"native GameTest did not pass: {MOD}:recipe_metadata_oracle/unrelated")

    def test_visual_controls_reject_changed_gui_declaration_and_unsigned_artifact(self):
        pack = self.root / "visual"
        asset = Path(__file__).with_name("family_benchmark_assets") / "visual"
        copytree(asset, pack)
        self.check("model-source", pack)
        path = pack / "models/blocks/plate.json"
        declaration = json.loads(path.read_bytes())
        model = declaration["minecraft:geometry"][0]
        gui = model["item_display_transforms"]["gui"]
        gui["translation"][1] = 0.5
        write_json(path, declaration)
        self.check("model-source", pack, error="source declaration differs: models/blocks/plate.json")
        model.pop("item_display_transforms")
        write_json(path, declaration)
        output = self.root / "models"
        self.assertEqual(cli("bedrock_port", "export-models", str(pack), str(output))[::2], (0, ""))
        self.check("model-artifacts", output)
        artifact = output / "geometry.benchmark_plate.json"
        changed = json.loads(artifact.read_bytes())
        face = changed["data"]["bones"][0]["cubes"][0]["faces"]["north"]
        face[:] = face[2:] + face[:2]
        write_json(artifact, changed)
        self.check("model-artifacts", output, error="artifact content differs: geometry.benchmark_plate.json")

    def test_recipe_metadata_probe_remains_read_only_when_preparing_overlay(self):
        project = self.root / "project"
        self.assertEqual(cli("bedrock_port", "convert", str(self.source), str(project))[::2], (0, ""))
        before = self.snapshot()
        overlay = self.root / "overlay"
        self.assertEqual(cli("tests.recipe_metadata_probe", "prepare", str(project), str(overlay)), (0, "", ""))
        after = self.snapshot()
        self.assertEqual({path: data for path, data in after.items() if path.parts[0] != "overlay"}, before)
        java = overlay / "java/bedrockport/oracle/RecipeMetadataOracle.java"
        self.assertTrue(java.is_file())


if __name__ == "__main__":
    unittest.main()
