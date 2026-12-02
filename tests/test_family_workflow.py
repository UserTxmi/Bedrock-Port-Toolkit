"""Exercise the public family CLI on authored source and artifact controls."""
import json
from pathlib import Path
from shutil import copytree
import tempfile
import unittest
from zipfile import ZipFile

from tests.recipe_metadata_probe import build
from tests.test_graph_probe import cli
from tools import family_benchmark as benchmark


class FamilyWorkflowTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.source = self.root / "input"
        build(self.source)
        self.visual = self.root / "visual"
        copytree(Path(__file__).with_name("family_benchmark_assets") / "visual", self.visual)

    def snapshot(self, root):
        return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}

    def report(self, *args):
        result = cli("bedrock_port", *map(str, args))
        self.assertEqual((result[0], result[2]), (0, ""), result)
        doc = json.loads(result[1])
        self.assertEqual(result[1], json.dumps(doc, indent=2, sort_keys=True) + "\n")
        return doc

    def benchmark_cli(self, *args):
        with tempfile.TemporaryDirectory() as scratch:
            receipts = Path(scratch) / "receipts"
            stages = benchmark.Stages(receipts, {})
            report = benchmark.toolkit(stages, benchmark.ROOT, "lookup", "working", *args)
            self.assertEqual((receipts / "lookup.stderr").read_bytes(), b"")
            self.assertEqual((receipts / "lookup.stdout").read_bytes().replace(b"\r\n", b"\n"),
                             (json.dumps(report, indent=2, sort_keys=True) + "\n").encode("ascii"))
            return report

    def test_recipe_adapter_and_directory_archive_agree(self):
        source_files = benchmark.recipe_source(self.source)
        archive = self.root / "input.mcaddon"
        with ZipFile(archive, "w") as bundle:
            for path, data in sorted(self.snapshot(self.source).items(), reverse=True):
                bundle.writestr(path, data)
        before = self.snapshot(self.root)
        args = ("--family", "recipe")
        report = self.benchmark_cli("family-report", self.source, *args)
        self.assertEqual(report, self.report("family-report", archive, *args))
        self.assertEqual(benchmark.account_recipe(report, candidate=True),
                         {"declarations": 7, "proven_relationships_reported": 8})
        legacy = self.report("inspect", self.source, "--unified", "--details", *args)
        self.assertEqual(benchmark.account_recipe(legacy, candidate=False)["declarations"], 7)
        ids = ("--id", "recipe_metadata_probe:alternatives", "--id", "recipe_metadata_probe:missing")
        filtered = self.report("family-report", self.source, *args, *ids)
        self.assertEqual(filtered, self.report("family-report", self.source, *args, *ids[2:], *ids[:2]))
        self.assertEqual(filtered["selection"], {"family": "recipe",
                         "ids": ["recipe_metadata_probe:alternatives", "recipe_metadata_probe:missing"],
                         "unmatched_ids": ["recipe_metadata_probe:missing"]})
        self.assertEqual([row["id"] for row in filtered["primary"]], ["recipe_metadata_probe:alternatives"])
        self.assertEqual(filtered["coverage"]["snapshot_nodes"], report["coverage"]["snapshot_nodes"])
        self.assertEqual(self.snapshot(self.root), before)
        self.assertEqual(benchmark.tree(self.source), source_files)

    def test_block_loot_and_flipbook_are_source_facts_only(self):
        block = self.source / "logic/blocks/probe.json"
        block.parent.mkdir()
        block.write_text(json.dumps({"format_version": "1.21.20", "minecraft:block": {
            "description": {"identifier": "recipe_metadata_probe:probe"}, "components": {
                "minecraft:collision_box": False, "minecraft:loot": "loot_tables/unknown.json"}}}), encoding="utf-8")
        texture = self.visual / "textures/flipbook_textures.json"
        texture.parent.mkdir()
        texture.write_text(json.dumps([{"atlas_tile": "tile", "flipbook_texture": "textures/plate",
                                        "ticks_per_frame": 4, "frames": [1, 0]}]), encoding="utf-8")
        before = self.snapshot(self.root)
        report = self.report("family-report", self.source, "--family", "block", "--id", "recipe_metadata_probe:probe")
        primary, = report["primary"]
        self.assertEqual((primary["id"], primary["path"], primary["entry"]),
                         ("recipe_metadata_probe:probe", "blocks/probe.json", "$"))
        for subject, value in (("collision_box", False), ("loot_link", "loot_tables/unknown.json")):
            fact, = [row for row in report["facts"] if row["subject"] == subject]
            self.assertEqual((fact["value"], fact["resolution"], fact["evidence"], fact["locator"]["key"]),
                             (value, "not_evaluated", "source_declaration", primary["key"]))
        gap, = [row for row in report["unresolved"] if row["target"] == "loot_tables/unknown.json"]
        self.assertEqual(gap["resolution"], "missing")
        self.assertEqual(report["links"], [])
        self.assertFalse({"drop", "no_drops", "callback_execution", "no_callback"} &
                         {row["subject"] for row in report["facts"]})
        benchmark.source_only(report)
        flipbook = self.report("family-report", self.visual, "--family", "texture")
        frame, = [row for row in flipbook["facts"] if row["subject"] == "flipbook_ticks_per_frame"]
        self.assertEqual((frame["value"], frame["pointer"], frame["locator"]["path"]),
                         (4, "/0/ticks_per_frame", "textures/flipbook_textures.json"))
        self.assertEqual(self.snapshot(self.root), before)

    def test_model_adapters_distinguish_partial_prepared_and_no_artifacts(self):
        ids = ("--id", "geometry.benchmark_plate")
        model = ("--family", "model", *ids)
        files = benchmark.model_source(self.visual)
        report = self.benchmark_cli("family-report", self.visual, *model)
        self.assertEqual(benchmark.account_model(report), {"declarations": 1, "proven_relationships_reported": 0})
        partial = self.root / "partial"
        report = self.benchmark_cli("export-family", self.visual, partial, *model)
        benchmark.grouped_model(report, partial, files)
        self.assertEqual(benchmark.tree(self.visual), files)
        strict = self.root / "strict"
        copytree(self.visual, strict)
        path = strict / "models/blocks/plate.json"
        source = json.loads(path.read_bytes())
        del source["minecraft:geometry"][0]["item_display_transforms"]
        path.write_text(json.dumps(source), encoding="utf-8")
        strict_before = self.snapshot(strict)
        prepared = self.root / "prepared"
        report = self.report("export-family", strict, prepared, *model, *ids)
        self.assertEqual((report["status"], report["requested"], report["unmatched"], report["groups"][0]["status"]),
                         ("prepared", ["geometry.benchmark_plate"], [], "preserved"))
        self.assertEqual(json.loads((prepared / "family-export-manifest.json").read_bytes()), report)
        baseline = self.root / "standalone"
        legacy = self.report("export-models", strict, baseline, *ids)
        self.assertEqual((legacy["status"], legacy["mode"]), ("partial", "models_only"))
        benchmark.model_artifacts(baseline)
        self.assertEqual(self.snapshot(baseline), {name: data for name, data in self.snapshot(prepared).items()
                                                   if name != "family-export-manifest.json"})
        no_output = self.root / "no-artifacts"
        missing = ("--family", "model", "--id", "geometry.missing")
        empty = self.report("export-family", strict, no_output, *missing)
        self.assertEqual((empty["status"], empty["unmatched"], empty["groups"]),
                         ("no_artifacts", ["geometry.missing"], []))
        self.assertFalse(no_output.exists())
        empty = self.report("family-report", strict, *missing)
        self.assertEqual((empty["status"], empty["selection"]["unmatched_ids"], empty["primary"], empty["links"]),
                         ("no_match", ["geometry.missing"], [], []))
        self.assertEqual(self.snapshot(strict), strict_before)

    def test_invalid_arguments_and_existing_destination_leave_inputs_unchanged(self):
        output = self.root / "existing"
        output.mkdir()
        (output / "sentinel").write_bytes(b"unchanged")
        untouched = self.root / "untouched"
        before = self.snapshot(self.root)
        for args, error in (
            (("family-report", self.source, "--family", "flipbook"), "unknown family: 'flipbook'"),
            (("family-report", self.source, "--family", "recipe", "--id", "../bad"),
             "invalid ID selector; expected an exact source identifier"),
            (("family-report", self.source, "--family", "recipe", *("--id", "demo:recipe") * 129),
             "family report accepts at most 128 ID selectors"),
            (("export-family", self.visual, untouched, "--family", "recipe"), "unsupported artifact family: 'recipe'"),
            (("export-family", self.visual, untouched, "--family", "model", "--id", "../bad"), "unsafe --id: '../bad'"),
            (("export-family", self.visual, output, "--family", "model"), "structure export requires a new output directory"),
        ):
            with self.subTest(command=args[0], error=error):
                self.assertEqual(cli("bedrock_port", *map(str, args)), (1, "", f"error: {error}\n"))
                self.assertEqual(self.snapshot(self.root), before)
                self.assertFalse(untouched.exists())
        for command, operands in (("family-report", (self.source,)), ("export-family", (self.visual, untouched))):
            with self.subTest(command=command):
                code, out, err = cli("bedrock_port", command, *map(str, operands))
                self.assertEqual((code, out), (2, ""))
                self.assertRegex(err.splitlines()[0], rf"^usage: .+ {command} ")
                self.assertTrue(err.endswith("error: the following arguments are required: --family\n"), err)
                self.assertEqual(self.snapshot(self.root), before)
                self.assertFalse(untouched.exists())

    def test_capabilities_and_help_list_family_commands(self):
        before = self.snapshot(self.root)
        commands = self.report("capabilities", "--family", "families")["commands"]
        self.assertEqual({key: row["syntax"] for key, row in commands.items()}, {
            "family-report": ["family-report INPUT --family FAMILY [--id ID ...]"],
            "export-family": ["export-family INPUT OUTPUT --family model [--id ID ...]"],
        })
        for command in commands:
            code, out, err = cli("bedrock_port", command, "--help")
            self.assertEqual((code, err), (0, ""))
            self.assertIn("--family", out)
            self.assertIn("--id ID", out)
        for command in commands:
            self.assertIn(command, cli("bedrock_port", "--help")[1])
        self.assertEqual(self.snapshot(self.root), before)
