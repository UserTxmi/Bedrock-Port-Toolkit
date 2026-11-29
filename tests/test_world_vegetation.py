"""Public CLI regressions for a bounded surface decoration mapping."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tests.fixtures import _bytes, _uuid


class WorldVegetationTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.source = Path(scratch.name) / "input"
        self.output = Path(scratch.name) / "fabric"
        self.worldgen = self.output / "src/generated/main/resources/data/rime_garden/worldgen"
        self.write("manifest.json", {
            "format_version": 2,
            "header": {"name": "Rime Garden", "description": "Original surface decoration fixture",
                       "uuid": _uuid(172), "version": [1, 0, 0], "min_engine_version": [1, 26, 0]},
            "modules": [{"type": "data", "uuid": _uuid(173), "version": [1, 0, 0]}],
        })

    def write(self, path, document):
        target = self.source / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(_bytes(document))

    def feature(self, name, **fields):
        body = dict(places_block="snow_layer", enforce_placement_rules=False, enforce_survivability_rules=False,
                    may_replace=["air"], may_attach_to={"bottom": ["podzol", "grass_block"]})
        self.write(f"features/{name}.json", {"format_version": "1.21.80", "minecraft:single_block_feature": {
            "description": {"identifier": f"rime_garden:{name}"}, **(body | fields),
        }})

    def cli(self, *args):
        def inputs():
            return {p.relative_to(self.source): p.read_bytes() for p in self.source.rglob("*") if p.is_file()}

        before = inputs()
        result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", *map(str, args)],
                                text=True, encoding="utf-8", capture_output=True)
        self.assertEqual(inputs(), before)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        report = json.loads(result.stdout)
        self.assertEqual(result.stdout, json.dumps(report, indent=2, sort_keys=True) + "\n")
        return report

    def test_default_snow_emits_exact_state_but_support_matches_whole_blocks(self):
        self.feature("dusting", may_attach_to={"bottom": ["podzol", {"name": "grass_block"}, "dirt"]})
        self.write("feature_rules/rime_rule.json", {"format_version": "1.21.80", "minecraft:feature_rules": {
            "description": {"identifier": "rime_garden:rime_rule", "places_feature": "rime_garden:dusting"},
            "conditions": {"placement_pass": "surface_pass", "minecraft:biome_filter": {
                "test": "has_biome_tag", "value": "rime_garden:windward_slope",
            }},
            "distribution": {"iterations": 2, "x": {"distribution": "uniform", "extent": [0, 15]},
                             "y": "q.heightmap(v.worldx, v.worldz)",
                             "z": {"distribution": "uniform", "extent": [0, 15]}},
        }})
        report = self.cli("inspect", self.source)
        self.assertEqual(report["compatibility_totals"], {"automatic": 1, "manual": 1, "unsupported": 0})
        rows = {row["id"]: row for row in report["entries"]}
        feature = rows["rime_garden:dusting"]
        self.assertEqual((feature["status"], feature["compatibility"]), ("planned", "automatic"))
        self.assertEqual((feature["data"]["emission"], feature["data"]["attachment"]), ("planned", "not_planned"))
        self.assertEqual(feature["data"]["native_evidence"], {"load": "not_run", "natural_generation": "not_run"})
        rule = rows["rime_garden:rime_rule"]
        self.assertEqual((rule["status"], rule["compatibility"], rule["reason"]),
                         ("unsupported", "manual", "unmapped biome tag: rime_garden:windward_slope"))
        converted = self.cli("convert", self.source, self.output)
        self.assertEqual(converted["inventory"], report)
        self.assertEqual(converted["counts"], {"planned": 1, "emitted": 1, "unsupported": 1})
        self.assertEqual(json.loads((self.worldgen / "feature/dusting.json").read_bytes()), {
            "type": "minecraft:sequence", "features": [{
                "feature": {"type": "minecraft:replace_single_block", "targets": [{
                    "target": {"predicate_type": "minecraft:always_true"},
                    "state": {"id": "minecraft:snow", "properties": {"layers": "1"}},
                }]},
                "placement": [{"type": "minecraft:block_predicate_filter", "predicate": {
                    "type": "minecraft:all_of", "predicates": [
                        {"type": "minecraft:matching_blocks", "blocks": ["minecraft:air"]},
                        {"type": "minecraft:matching_blocks", "offset": [0, -1, 0],
                         "blocks": ["minecraft:podzol", "minecraft:grass_block", "minecraft:dirt"]},
                    ],
                }}],
            }],
        })
        self.assertFalse((self.worldgen / "placed_feature").exists())
        initializer, = self.output.rglob("GeneratedMod.java")
        self.assertNotIn("BiomeModifications.addFeature", initializer.read_text(encoding="utf-8"))

    def test_snow_mapping_does_not_infer_states_or_drop_source_constraints(self):
        cases = (
            ("height", {"places_block": {"name": "snow_layer", "states": {"height": 1}}},
             "places_block: unresolved block minecraft:snow_layer"),
            ("layer_predicate", {"may_replace": ["snow_layer"]},
             "may_replace[0]: unresolved block minecraft:snow_layer"),
            ("state_predicate", {"may_attach_to": {"bottom": [{"name": "grass_block", "states": {"snowy": False}}]}},
             "may_attach_to.bottom[0]: unresolved block minecraft:grass_block"),
            ("unknown_support", {"may_attach_to": {"bottom": ["podzol", "coarse_dirt"]}},
             "may_attach_to.bottom[1]: unresolved block minecraft:coarse_dirt"),
            ("side_support", {"may_attach_to": {"north": ["podzol"]}},
             "may_attach_to: only a bottom attachment is translated"),
            ("placement", {"enforce_placement_rules": True},
             "enforce_placement_rules: Bedrock placement rules are not translated"),
            ("survival", {"enforce_survivability_rules": True},
             "enforce_survivability_rules: equivalent Java survival rules are not proven"),
        )
        for name, fields, _ in cases:
            self.feature(name, **fields)
        report = self.cli("inspect", self.source)
        self.assertEqual(report["compatibility_totals"], {"automatic": 0, "manual": len(cases), "unsupported": 0})
        rows = {row["id"]: row for row in report["entries"]}
        for name, _, reason in cases:
            with self.subTest(name=name):
                row = rows[f"rime_garden:{name}"]
                self.assertEqual((row["status"], row["compatibility"], row["reason"]), ("unsupported", "manual", reason))
        converted = self.cli("convert", self.source, self.output)
        self.assertEqual(converted["inventory"], report)
        self.assertEqual(converted["counts"], {"planned": 0, "emitted": 0, "unsupported": len(cases)})
        self.assertFalse(self.worldgen.exists())

    def test_existing_single_block_placement_still_emits(self):
        self.feature("stone_marker", places_block="obsidian", may_attach_to={"bottom": "stone"})
        converted = self.cli("convert", self.source, self.output)
        self.assertEqual(converted["counts"], {"planned": 1, "emitted": 1, "unsupported": 0})
        child, = json.loads((self.worldgen / "feature/stone_marker.json").read_bytes())["features"]
        self.assertEqual(child["feature"]["targets"], [
            {"target": {"predicate_type": "minecraft:always_true"}, "state": "minecraft:obsidian"},
        ])
        self.assertEqual(child["placement"][0]["predicate"]["predicates"], [
            {"type": "minecraft:matching_blocks", "blocks": ["minecraft:air"]},
            {"type": "minecraft:matching_blocks", "blocks": ["minecraft:stone"], "offset": [0, -1, 0]},
        ])
