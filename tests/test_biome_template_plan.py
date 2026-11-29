"""Authored-pack CLI evidence for exact biome and natural template planning."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tests.fixtures import _bytes, _uuid
from tests.structure_fixture import encode_structure
from tests.world_fixture import build


class BiomeTemplatePlanTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name)
        self.root = self.scratch / "input"
        build(self.root)
        self.owner = self.root / "ore-lab"
        self.rule_path = "feature_rules/emerald_rule.json"
        self.biome_filter = "minecraft:biome_filter"
        self.rule = json.loads((self.owner / self.rule_path).read_bytes())
        self.body = self.rule["minecraft:feature_rules"]
        self.feature_id = "ore_lab:arch"
        self.template_id = "ore_lab:ruins/arch"

    def write(self, path, document, pack=None):
        target = (pack or self.owner) / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(document if isinstance(document, bytes) else _bytes(document))

    def definition(self, path, kind, identifier, pack=None, **fields):
        self.write(path, {"format_version": "1.21.60", f"minecraft:{kind}": {
            "description": {"identifier": identifier}, **fields,
        }}, pack)

    def biome(self, path, identifier, *tags, pack=None, temperature=0.4):
        self.definition(path, "biome", identifier, pack, components={
            "minecraft:climate": {"temperature": temperature, "downfall": 0.8},
            "minecraft:tags": {"tags": list(tags)},
        })

    def template(self, pack=None, *, size=(2, 2, 3), raw=None, radius=0):
        if raw is None:
            raw = encode_structure(size, [("minecraft:obsidian", {})], {(0, 0, 0): 0})
        self.write("structures/ore_lab/ruins/arch.mcstructure", raw, pack)
        self.definition("features/arch.json", "structure_template_feature", self.feature_id,
                        structure_name=self.template_id, facing_direction="south", adjustment_radius=radius,
                        constraints={"grounded": {}, "block_intersection": {"block_allowlist": ["minecraft:air"]}})
        self.body["description"]["places_feature"] = self.feature_id
        self.body["distribution"]["iterations"] = 1
        self.write(self.rule_path, self.rule)

    def filter(self, expression):
        self.body["conditions"][self.biome_filter] = expression
        self.write(self.rule_path, self.rule)

    def foreign(self):
        foreign = self.root / "foreign"
        manifest = json.loads((self.owner / "manifest.json").read_bytes())
        manifest["header"].update(name="Foreign", uuid=_uuid(180))
        manifest["modules"][0]["uuid"] = _uuid(181)
        self.write("manifest.json", manifest, foreign)
        return foreign

    def link(self):
        path = "manifest.json"
        manifest = json.loads((self.owner / path).read_bytes())
        manifest["dependencies"] = [{"uuid": _uuid(180), "version": [1, 0, 0]}]
        self.write(path, manifest)

    def cli(self, command, source=None, *args):
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", command,
                                 str(source or self.owner), *map(str, args)],
                                text=True, encoding="utf-8", capture_output=True)
        self.assertEqual({p: p.read_bytes() for p in before}, before)
        if command == "inspect":
            self.assertEqual({p for p in self.root.rglob("*") if p.is_file()}, set(before))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        report = json.loads(result.stdout)
        self.assertEqual(result.stdout, json.dumps(report, indent=2, sort_keys=True) + "\n")
        return report

    def rows(self, source=None, *args):
        return {row["id"]: row for row in self.cli("inspect", source, *args)["entries"]}

    def test_exact_custom_selection_and_rotated_nbt_template(self):
        self.biome("biomes/a.json", "ore_lab:dunes", "overworld", "dry")
        self.biome("biomes/b.json", "ore_lab:crags", "overworld")
        self.biome("biomes/c.json", "ore_lab:marsh", "wet")
        self.template()
        self.filter({"all_of": [{"test": "has_biome_tag", "value": "overworld"}, {"any_of": [
            {"test": "is_biome", "value": "ore_lab:dunes"}, {"test": "has_biome_tag", "value": "wet"},
        ]}]})
        rows = self.rows(self.owner, "--rotation", 90)
        biome = rows["ore_lab:dunes"]
        self.assertEqual((biome["type"], biome["status"], biome["compatibility"], biome["data"]["availability"]),
                         ("biome", "planned", "manual", "registry_only"))
        self.assertIn("Registry-only; natural Overworld availability is not provided or verified.", biome["limitations"])
        feature, rule = rows[self.feature_id], rows["ore_lab:emerald_rule"]
        self.assertEqual(feature["data"]["template_id"], self.template_id)
        self.assertEqual(rows[self.template_id]["data"]["size"], [3, 2, 2])
        self.assertEqual(rows[self.template_id]["data"]["rotation"], 90)
        self.assertEqual(rule["data"]["biome_ids"], ["ore_lab:dunes"])
        self.assertNotIn("biome_selector", rule["data"])
        self.assertEqual((feature["status"], rule["status"], rule["compatibility"]), ("planned", "planned", "manual"))
        self.assertEqual(rule["data"]["native_evidence"], {"load": "not_run", "natural_generation": "not_run"})
        self.assertTrue(set(feature["limitations"]).issubset(rule["limitations"]))
        output = self.root / "fabric"
        converted = self.cli("convert", self.owner, output, "--rotation", 90)
        self.assertEqual(converted["counts"], {"planned": 7, "emitted": 7, "unsupported": 0})
        self.assertEqual({row["id"]: row for row in converted["inventory"]["entries"]}, rows)
        data = output / "src/generated/main/resources/data/ore_lab"
        def payload(path):
            return json.loads((data / path).read_bytes())

        self.assertEqual(payload("worldgen/feature/arch.json"), {
            "type": "bedrock_port_generated:template_placement", "template": self.template_id,
            "size": [3, 2, 2], "rotation": "counterclockwise_90", "grounded": True,
            "block_allowlist": ["minecraft:air"],
        })
        self.assertEqual(payload("fabric/biome_modifier/emerald_rule.json"), {
            "type": "fabric:add_features", "biomes": ["ore_lab:dunes"],
            "features": ["ore_lab:emerald_rule"], "step": "underground_ores",
        })
        self.assertEqual(payload("worldgen/placed_feature/emerald_rule.json")["feature"], self.feature_id)
        self.assertTrue((data / "structure/ruins/arch.nbt").is_file())
        self.assertTrue((data / "worldgen/biome/dunes.json").is_file())
        initializer, = output.rglob("GeneratedMod.java")
        java = initializer.read_text(encoding="utf-8")
        self.assertNotIn("BiomeModifications.addFeature", java)
        self.assertEqual(java.count("BedrockTemplateFeature.register();"), 1)

    def test_required_tag_rejects_partial_visibility_and_invalid_members(self):
        foreign = self.foreign()
        self.biome("biomes/a.json", "ore_lab:dunes", "overworld")
        self.biome("biomes/b.json", "outside:crags", "overworld", pack=foreign)
        self.assertEqual(self.rows(self.root)["ore_lab:emerald_rule"]["reason"],
                         "unresolved custom biome tag: overworld (outside:crags is not visible through manifest dependencies)")
        self.link()
        self.assertEqual(self.rows(self.root)["ore_lab:emerald_rule"]["data"]["biome_ids"],
                         ["ore_lab:dunes", "outside:crags"])
        self.biome("biomes/b.json", "outside:crags", "overworld", pack=foreign, temperature=3)
        self.assertEqual(self.rows(self.root)["ore_lab:emerald_rule"]["reason"],
                         "unresolved custom biome tag: overworld (outside:crags: invalid custom biome temperature)")
        self.filter({"any_of": [{"test": "is_biome", "value": "ore_lab:dunes"},
                                {"test": "is_biome", "value": "ore_lab:missing"}]})
        self.assertEqual(self.rows(self.root)["ore_lab:emerald_rule"]["reason"],
                         "unresolved custom biome identifier: ore_lab:missing")

    def test_duplicate_and_parent_output_collision_are_not_selectable(self):
        self.biome("biomes/a.json", "ore_lab:dunes", "overworld")
        self.biome("biomes/b.json", "ore_lab:dunes", "overworld")
        report = self.cli("inspect")
        self.assertEqual([r["reason"] for r in report["entries"] if r["type"] == "biome"],
                         ["duplicate biome identifier: ore_lab:dunes"] * 2)
        self.assertEqual(self.rows()["ore_lab:emerald_rule"]["data"]["attachment"], "not_planned")
        self.biome("biomes/a.json", "ore_lab:dunes.json/low", "overworld")
        rows = self.rows()
        for identifier in ("ore_lab:dunes", "ore_lab:dunes.json/low"):
            self.assertEqual(rows[identifier]["reason"], f"conflicting Java biome output: {identifier}")
        self.assertEqual(rows["ore_lab:emerald_rule"]["data"]["attachment"], "not_planned")

    def test_malformed_biome_retains_tag_and_id_for_rejection_only(self):
        self.biome("biomes/a.json", "ore_lab:dunes", "overworld")
        self.filter({"test": "has_biome_tag", "value": "overworld"})
        self.assertEqual(self.rows()["ore_lab:emerald_rule"]["data"]["biome_ids"], ["ore_lab:dunes"])
        bad_path = "biomes/a.json"
        biome = json.loads((self.owner / bad_path).read_bytes())
        # Put the unrecognized root first: only the explicit biome body is evidence.
        bad = {"minecraft:typo": {}, **biome}
        self.write(bad_path, bad)
        self.body["description"]["identifier"] = "ore_lab:desert_rule"
        self.body["conditions"][self.biome_filter] = {"test": "has_biome_tag", "value": "desert"}
        self.write("feature_rules/desert.json", self.rule)
        rows = self.rows()
        malformed = [row for row in rows.values() if row["source"] == bad_path]
        self.assertEqual([(row["id"], row["reason"], row["data"]["emission"]) for row in malformed],
                         [("ore_lab:dunes", "expected exactly one minecraft definition type", "not_planned")])
        rule = rows["ore_lab:emerald_rule"]
        self.assertEqual((rule["status"], rule["data"]["attachment"], rule["reason"]),
                         ("unsupported", "not_planned", "unresolved custom biome tag: overworld "
                          "(ore_lab:dunes: expected exactly one minecraft definition type)"))
        self.assertEqual(rows["ore_lab:desert_rule"]["data"]["biome_selector"], "minecraft:desert")
        output = self.scratch / "fabric"
        converted = self.cli("convert", self.owner, output)
        self.assertEqual(converted["counts"], {"planned": 2, "emitted": 2, "unsupported": 2})
        self.assertEqual({row["id"] for row in converted["emitted"]}, {"ore_lab:emerald_vein", "ore_lab:desert_rule"})
        self.assertEqual(list(output.rglob("emerald_rule.json")), [])
        self.assertEqual(list(output.rglob("dunes.json")), [])
        initializer, = output.rglob("GeneratedMod.java")
        java = initializer.read_text(encoding="utf-8")
        self.assertNotIn("minecraft:is_overworld", java)
        self.assertIn('Identifier.parse("minecraft:desert")', java)

        self.biome("biomes/b.json", "ore_lab:dunes", "dry")
        self.body["description"]["identifier"] = "ore_lab:emerald_rule"
        self.filter({"test": "is_biome", "value": "ore_lab:dunes"})
        report = self.cli("inspect")
        rows = {row["source"]: row for row in report["entries"]}
        self.assertEqual(rows["biomes/b.json"]["reason"], "duplicate biome identifier: ore_lab:dunes")
        self.assertEqual(rows[self.rule_path]["data"]["attachment"], "not_planned")

        # Without a valid ID the known tag is still unsafe, but the filename
        # must not create a spurious ID collision with the valid biome.
        bad["minecraft:biome"]["description"]["identifier"] = "ore_lab:../dunes"
        self.write(bad_path, bad)
        rows = self.rows()
        self.assertIsNone(rows[None]["id"])
        self.assertEqual(rows["ore_lab:emerald_rule"]["data"]["biome_ids"], ["ore_lab:dunes"])
        self.filter({"test": "has_biome_tag", "value": "overworld"})
        rule = self.rows()["ore_lab:emerald_rule"]
        self.assertEqual(rule["reason"], "unresolved custom biome tag: overworld "
                         "(biomes/a.json: expected exactly one minecraft definition type)")
        self.assertEqual(rule["data"]["attachment"], "not_planned")

    def test_template_requires_visible_valid_encoded_structure(self):
        foreign = self.foreign()
        self.template(foreign)
        rows = self.rows(self.root)
        self.assertEqual(rows[self.feature_id]["reason"],
                         f"structure_name: no emitted Java template for {self.template_id} (not visible through manifest dependencies)")
        self.assertEqual(rows["ore_lab:emerald_rule"]["data"]["attachment"], "not_planned")
        self.link()
        self.assertEqual(self.rows(self.root)["ore_lab:emerald_rule"]["status"], "planned")
        self.template(foreign, raw=b"not NBT")
        rows = self.rows(self.root)
        self.assertEqual(rows[self.feature_id]["reason"],
                         f"structure_name: no emitted Java template for {self.template_id} ({rows[self.template_id]['reason']})")
        self.assertEqual(rows["ore_lab:emerald_rule"]["data"]["emission"], "not_planned")
        output = self.scratch / "fabric"
        converted = self.cli("convert", self.root, output)
        self.assertEqual(converted["counts"], {"planned": 1, "emitted": 1, "unsupported": 3})
        self.assertEqual([entry["id"] for entry in converted["emitted"]], ["ore_lab:emerald_vein"])
        self.assertFalse(any(p.suffix == ".nbt" or p.name == "BedrockTemplateFeature.java" or "placed_feature" in p.parts
                             for p in output.rglob("*")))

    def test_template_work_propagates_through_scatter_and_rule_attempt_count(self):
        self.template(size=(16, 4, 16), radius=2)
        for name, count in (("small", 2), ("oversized", 100)):
            self.definition(f"features/{name}.json", "scatter_feature", f"ore_lab:{name}",
                            places_feature=self.feature_id, iterations=count, x=0, y=0, z=0)
        self.body["description"]["places_feature"] = "ore_lab:small"
        self.body["distribution"]["iterations"] = 100
        self.write(self.rule_path, self.rule)
        rows = self.rows()
        self.assertEqual(rows[self.feature_id]["status"], "planned")
        self.assertEqual(rows["ore_lab:small"]["status"], "planned")
        reason = "configured feature work exceeds 65536 invocations per decoration origin"
        for identifier in ("ore_lab:oversized", "ore_lab:emerald_rule"):
            self.assertEqual(rows[identifier]["reason"], reason)
            self.assertEqual(rows[identifier]["data"]["emission"], "not_planned")

    def test_blocked_pack_uses_same_graph_but_does_not_emit_conditional_plans(self):
        self.template()
        self.biome("biomes/a.json", "ore_lab:dunes", "overworld")
        manifest = json.loads((self.owner / "manifest.json").read_bytes())
        manifest["modules"].append({"type": "script", "uuid": _uuid(182), "version": [1, 0, 0]})
        self.write("manifest.json", manifest)
        report = self.cli("inspect")
        rows = {row["id"]: row for row in report["entries"]}
        for identifier in ("ore_lab:dunes", self.feature_id, "ore_lab:emerald_rule"):
            row = rows[identifier]
            self.assertEqual(row["reason"], "unsupported manifest module: script")
            self.assertEqual(row["individual_eligibility"]["status"], "partial")
        output = self.root / "fabric"
        converted = self.cli("convert", self.owner, output)
        self.assertEqual(converted["inventory"], report)
        self.assertEqual(converted["counts"], {"planned": 0, "emitted": 0, "unsupported": 5})
        self.assertFalse(any("worldgen" in p.parts or p.suffix == ".nbt" for p in output.rglob("*")))
        self.template(raw=b"not NBT")
        diagnosis = self.rows()["ore_lab:emerald_rule"]["individual_eligibility"]
        self.assertEqual(diagnosis["status"], "manual")
        self.assertIn(f"structure_name: no emitted Java template for {self.template_id}", diagnosis["reason"])
