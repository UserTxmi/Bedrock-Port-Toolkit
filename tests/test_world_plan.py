"""Public CLI regressions for planning world generation from original packs."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tests.fixtures import _bytes, _pack, _uuid
from tests.structure_fixture import encode_structure
from tests.world_fixture import build


class WorldPlanTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        build(self.root)
        self.source = self.root / "ore-lab"
        self.feature = json.loads((self.source / "features/emerald_vein.json").read_bytes())
        self.rule = json.loads((self.source / "feature_rules/emerald_rule.json").read_bytes())

    def write(self, path, document):
        target = self.source / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(_bytes(document))

    def snapshot(self, root):
        return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}

    def cli(self, *args):
        before = self.snapshot(self.source)
        result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", *map(str, args)],
                                text=True, encoding="utf-8", capture_output=True)
        self.assertEqual(self.snapshot(self.source), before)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        report = json.loads(result.stdout)
        self.assertEqual(result.stdout, json.dumps(report, indent=2, sort_keys=True) + "\n")
        return report

    def rows(self):
        return {row["source"]: row for row in self.cli("inspect", self.source)["entries"]}

    def test_original_ore_emits_and_attaches_by_id_without_claiming_runtime_or_parity(self):
        original_paths = ("features/emerald_vein.json", "feature_rules/emerald_rule.json")
        feature_path = "features/nested/not_the_id.json"
        rule_path = "feature_rules/nested/also_not_the_id.json"
        for original, new in zip(original_paths, (feature_path, rule_path)):
            (self.source / new).parent.mkdir()
            (self.source / original).rename(self.source / new)
        feature_id, rule_id = "ore_lab:deposits/emerald", "ore_lab:rules/emerald"
        self.feature["minecraft:ore_feature"]["description"]["identifier"] = feature_id
        self.rule["minecraft:feature_rules"]["description"].update(identifier=rule_id, places_feature=feature_id)
        self.write(feature_path, self.feature)
        self.write(rule_path, self.rule)
        report = self.cli("inspect", self.source)
        self.assertEqual(report["compatibility_totals"], {"automatic": 0, "manual": 2, "unsupported": 0})
        rows = {row["source"]: row for row in report["entries"]}
        for path, kind, identifier in ((feature_path, "world_feature", feature_id), (rule_path, "feature_rule", rule_id)):
            row = rows[path]
            self.assertEqual((row["type"], row["id"], row["status"], row["compatibility"]),
                             (kind, identifier, "planned", "manual"))
            self.assertEqual((row["data"]["emission"], row["data"]["attachment"]), ("planned", "planned"))
            self.assertEqual(row["data"]["parity"], "not_verified")
            self.assertEqual(row["data"]["native_evidence"], {"load": "not_run", "natural_generation": "not_run"})
            self.assertTrue(row["limitations"])
        self.assertEqual(rows[rule_path]["data"]["biome_selector"], "#minecraft:is_overworld")
        output = self.root / "fabric"
        converted = self.cli("convert", self.source, output)
        self.assertEqual(converted["inventory"], report)
        self.assertEqual(converted["counts"], {"planned": 2, "emitted": 2, "unsupported": 0})
        self.assertEqual({(row["type"], row["id"]) for row in converted["emitted"]},
                         {("world_feature", feature_id), ("feature_rule", rule_id)})
        resources = output / "src/generated/main/resources/data/ore_lab/worldgen"
        self.assertEqual(json.loads((resources / "feature/deposits/emerald.json").read_bytes())["size"], 8)
        self.assertEqual(json.loads((resources / "placed_feature/rules/emerald.json").read_bytes())["feature"], feature_id)
        java = output / "src/generated/main/java/bedrockport/generated/GeneratedMod.java"
        self.assertIn('Identifier.parse("ore_lab:rules/emerald")', java.read_text(encoding="utf-8"))

    def test_cross_pack_targets_require_visible_usable_unique_registrations(self):
        foreign, art = _pack("outside", "Independent", 400, extra=False)
        source_manifest = json.loads((self.source / "manifest.json").read_bytes())
        self.source = self.root
        for prefix, files in (("Outside", foreign), ("Art", art)):
            for path, value in files.items():
                self.write(f"{prefix}/{path}", value)
        feature = self.feature["minecraft:ore_feature"]
        feature["replace_rules"][0]["places_block"] = "outside:tile"
        local_path = "ore-lab/features/emerald_vein.json"
        self.write(local_path, self.feature)
        outside = json.loads(_bytes(self.feature))
        outside["minecraft:ore_feature"]["description"]["identifier"] = "outside:target"
        outside_path = "Outside/features/another_filename.json"
        self.write(outside_path, outside)
        rule_path = "ore-lab/feature_rules/emerald_rule.json"
        self.rule["minecraft:feature_rules"]["description"]["places_feature"] = "outside:target"
        self.write(rule_path, self.rule)
        rows = self.rows()
        self.assertEqual(rows[local_path]["reason"],
                         "replace_rules[0].places_block: unresolved block outside:tile (not visible through manifest dependencies)")
        self.assertEqual(rows[rule_path]["reason"],
                         "unresolved configured feature: outside:target (not visible through manifest dependencies)")
        self.assertEqual(rows[outside_path]["status"], "planned")
        source_manifest["dependencies"] = [{"uuid": _uuid(400), "version": [1, 0, 0]}]
        self.write("ore-lab/manifest.json", source_manifest)
        rows = self.rows()
        self.assertEqual([rows[path]["status"] for path in (local_path, outside_path, rule_path)], ["planned"] * 3)
        self.write("ore-lab/features/duplicate.json", outside)
        rows = self.rows()
        self.assertEqual(rows[outside_path]["reason"], "duplicate world_feature identifier: outside:target")
        self.assertEqual(rows[rule_path]["reason"],
                         "unresolved configured feature: outside:target (duplicate world_feature identifier: outside:target)")
        foreign["manifest.json"]["modules"].append({"type": "script", "uuid": _uuid(490), "version": [1, 0, 0]})
        self.write("Outside/manifest.json", foreign["manifest.json"])
        rows = self.rows()
        for path in (outside_path, local_path, rule_path):
            self.assertEqual((rows[path]["status"], rows[path]["reason"]),
                             ("unsupported", "unsupported manifest module: script"))

    def test_manual_families_unknown_selectors_and_native_template_constraints(self):
        def definition(kind, identifier, **fields):
            return {"format_version": "1.21.60", f"minecraft:{kind}": {
                "description": {"identifier": f"ore_lab:{identifier}"}, **fields}}

        cases = (
            ("features/trees/acacia.json", "tree_feature", "dry_acacia", "manual", "expected exactly one pine_canopy or fancy_canopy"),
            ("features/choices.json", "weighted_random_feature", "choice", "unsupported", "features must be a nonempty array"),
            ("features/unknown.json", "invented_feature", "unknown", "unsupported", "configured feature type is not translated"),
        )
        for path, kind, name, _, _ in cases:
            self.write(path, definition(kind, name))
        self.write("biomes/underground/dunes.json", definition("biome", "crystal_dunes", components={}))
        self.write("structures/ore_lab/vault.mcstructure", encode_structure(
            (2, 1, 1), [("minecraft:obsidian", {})], {(0, 0, 0): 0}))
        self.write("features/vault.json", definition("structure_template_feature", "vault_feature",
                   structure_name="ore_lab:vault", facing_direction="south"))
        self.write("features/grounded.json", definition("structure_template_feature", "grounded_vault",
                   structure_name="ore_lab:vault", facing_direction="south", constraints={"grounded": {}}))
        rule = self.rule["minecraft:feature_rules"]
        rule["conditions"]["minecraft:biome_filter"]["value"] = "crystal_dunes"
        self.write("feature_rules/emerald_rule.json", self.rule)
        report = self.cli("inspect", self.source)
        rows = {row["source"]: row for row in report["entries"]}
        for path, kind, name, compatibility, diagnostic in cases:
            row = rows[path]
            self.assertEqual((row["id"], row["type"], row["status"], row["compatibility"]),
                             (f"ore_lab:{name}", "world_feature", "unsupported", compatibility))
            self.assertIn(diagnostic, row["reason"])
        biome = rows["biomes/underground/dunes.json"]
        self.assertEqual((biome["type"], biome["status"], biome["data"]["availability"]),
                         ("biome", "planned", "registry_only"))
        for path in ("features/vault.json", "features/grounded.json"):
            row = rows[path]
            self.assertEqual((row["status"], row["compatibility"], row["data"]["template_id"]),
                             ("planned", "manual", "ore_lab:vault"))
        self.assertEqual(rows["feature_rules/emerald_rule.json"]["reason"], "unmapped biome tag: crystal_dunes")
        self.assertEqual(rows["features/emerald_vein.json"]["data"]["attachment"], "not_planned")
        self.assertEqual(rows["feature_rules/emerald_rule.json"]["data"]["emission"], "not_planned")
        output = self.root / "negative"
        converted = self.cli("convert", self.source, output)
        self.assertEqual(converted["inventory"], report)
        self.assertEqual(converted["counts"], {"planned": 5, "emitted": 5, "unsupported": 4})
        self.assertFalse(any("/placed_feature/" in name for name in self.snapshot(output)))
        java, = output.rglob("GeneratedMod.java")
        self.assertNotIn("BiomeModifications.addFeature", java.read_text(encoding="utf-8"))

    def test_vanilla_ore_resolution_is_bounded_to_reviewed_block_states(self):
        feature = self.feature["minecraft:ore_feature"]
        feature["replace_rules"] = [{"places_block": "minecraft:deepslate_coal_ore",
                                     "may_replace": ["minecraft:basalt"]}]
        path = "features/emerald_vein.json"
        self.write(path, self.feature)
        self.assertEqual(self.rows()[path]["status"], "planned")
        feature["replace_rules"][0]["places_block"] = "minecraft:deepslate_redstone_ore"
        self.write(path, self.feature)
        self.assertIn("unresolved block minecraft:deepslate_redstone_ore", self.rows()[path]["reason"])
        feature["replace_rules"][0]["places_block"] = "minecraft:deepslate_coal_ore"
        feature["replace_rules"][0]["may_replace"] = [{"name": "minecraft:basalt", "states": {"unknown": 1}}]
        self.write(path, self.feature)
        rows = self.rows()
        self.assertEqual(rows[path]["reason"], "replace_rules[0].may_replace[0]: unresolved block minecraft:basalt")
        self.assertIn("unresolved configured feature:", rows["feature_rules/emerald_rule.json"]["reason"])
