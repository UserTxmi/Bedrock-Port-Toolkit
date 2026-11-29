"""Worldgen rendering tests; natural generation is checked by the separate probe."""
import contextlib
from dataclasses import dataclass, replace
from hashlib import sha256
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from bedrock_port.__main__ import main
from bedrock_port.planner import Entry, Plan
from bedrock_port.world_features import FeatureTranslation
from bedrock_port.world_rules import FeatureRulePlan, plan_feature_rule


_DATA = "src/generated/main/resources/data"
_MOD = "src/generated/main/java/bedrockport/generated/GeneratedMod.java"
_LEDGER = ".bedrock-port-generated.json"
_ID = "world_lab:nested/marker"


@dataclass(frozen=True)
class _WorldEntry(Entry):
    # Test the planned-entry contract without relying on Bedrock discovery.
    world_feature: FeatureTranslation | None = None
    world_rule: FeatureRulePlan | None = None


def _feature(identifier=_ID):
    payload = {"type": "minecraft:ore", "size": 8, "discard_chance_on_air_exposure": 0,
               "targets": [{"target": {"predicate_type": "minecraft:block_match", "block": "minecraft:deepslate"},
                            "state": "minecraft:emerald_block"}]}
    return _WorldEntry("world_feature", identifier, "features/marker.json", "fixture",
                       world_feature=FeatureTranslation(identifier, "automatic", payload))


def _rule(identifier=_ID, biome="overworld", feature=_ID):
    extent = {"distribution": "uniform", "extent": [0, 15]}
    plan = plan_feature_rule({"format_version": "1.13.0", "minecraft:feature_rules": {
        "description": {"identifier": identifier, "places_feature": feature},
        "conditions": {"placement_pass": "underground_pass" if biome == "overworld" else "surface_pass",
                       "minecraft:biome_filter": {"test": "has_biome_tag", "value": biome}},
        "distribution": {"iterations": 20, "x": extent, "y": -24, "z": extent},
    }}, lambda source: source)
    return _WorldEntry("feature_rule", identifier, "feature_rules/marker.json", "fixture",
                       limitations=plan.limitations, world_rule=plan)


class WorldOutputTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.source = Path(scratch.name, "input")
        self.source.mkdir()
        self.output = Path(scratch.name, "output")

    def convert(self, *entries):
        plan = Plan((), entries, {})
        stdout, stderr = io.StringIO(), io.StringIO()
        with (contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr),
              patch("bedrock_port.__main__.plan_addon", return_value=plan)):
            code = main(["convert", str(self.source), str(self.output)])
        return code, stdout.getvalue(), stderr.getvalue()

    def snapshot(self):
        return {path.relative_to(self.output).as_posix(): path.read_bytes()
                for path in self.output.rglob("*") if path.is_file()}

    def test_native_payloads_and_exact_scoped_attachments_without_game_tests(self):
        self.assertEqual(self.convert()[::2], (0, ""))
        baseline = self.snapshot()
        feature, rule, desert = _feature(), _rule(), _rule("world_lab:desert", biome="desert")
        code, stdout, stderr = self.convert(feature, rule, desert)
        self.assertEqual((code, stderr), (0, ""))
        report = json.loads(stdout)
        self.assertEqual(report, {"inventory": Plan((), (feature, rule, desert), {}).report(),
                                  "counts": {"planned": 3, "emitted": 3, "unsupported": 0},
                                  "emitted": [{"type": "world_feature", "id": _ID},
                                              *({"type": "feature_rule", "id": row.id,
                                                 "limitations": list(row.limitations)} for row in (rule, desert))]})
        files = self.snapshot()
        resources = {
            f"{_DATA}/world_lab/worldgen/feature/nested/marker.json": feature.world_feature.configured_feature,
            f"{_DATA}/world_lab/worldgen/placed_feature/nested/marker.json": rule.world_rule.placed_feature,
            f"{_DATA}/world_lab/worldgen/placed_feature/desert.json": desert.world_rule.placed_feature,
        }
        self.assertEqual({path: json.loads(data) for path, data in files.items() if "/worldgen/" in path}, resources)
        self.assertEqual({path: data for path, data in files.items() if path not in resources and path not in {_MOD, _LEDGER}},
                         {path: data for path, data in baseline.items() if path not in {_MOD, _LEDGER}})
        java = files[_MOD].decode()
        self.assertEqual([line.strip() for line in java.splitlines() if "BiomeModifications.addFeature(" in line], [
            'BiomeModifications.addFeature(BiomeSelectors.foundInOverworld().and(BiomeSelectors.includeByKey(ResourceKey.create(Registries.BIOME, Identifier.parse("minecraft:desert")))), GenerationStep.Decoration.VEGETAL_DECORATION, ResourceKey.create(Registries.PLACED_FEATURE, Identifier.parse("world_lab:desert")));',
            'BiomeModifications.addFeature(BiomeSelectors.foundInOverworld().and(BiomeSelectors.tag(TagKey.create(Registries.BIOME, Identifier.parse("minecraft:is_overworld")))), GenerationStep.Decoration.UNDERGROUND_ORES, ResourceKey.create(Registries.PLACED_FEATURE, Identifier.parse("world_lab:nested/marker")));',
        ])
        ledger = json.loads(files[_LEDGER])["files"]
        self.assertEqual({path: ledger[path] for path in resources},
                         {path: sha256(files[path]).hexdigest() for path in resources})
        self.assertEqual(self.convert(feature, rule, desert), (0, stdout, ""))
        self.assertEqual(self.snapshot(), files)
        self.assertEqual(self.convert(desert, rule, feature)[::2], (0, ""))
        self.assertEqual(self.snapshot(), files)

        manual = self.output / "src/main/resources/data/world_lab/worldgen/feature/nested/marker.json"
        manual.parent.mkdir(parents=True)
        manual.write_bytes(b"manual")
        code, stdout, stderr = self.convert()
        self.assertEqual((code, stderr), (0, ""))
        self.assertEqual(json.loads(stdout)["counts"], {"planned": 0, "emitted": 0, "unsupported": 0})
        self.assertEqual(self.snapshot(), {**baseline, manual.relative_to(self.output).as_posix(): b"manual"})

    def test_conflicts_and_invalid_ids_leave_the_existing_project_unchanged(self):
        self.assertEqual(self.convert(_feature(), _rule())[::2], (0, ""))
        files = self.snapshot()
        resource = f"{_DATA}/world_lab/worldgen/feature/nested/marker.json"
        for entries, error in (
            ((_feature(), _feature()), f"conflicting generated path: {resource!r}"),
            ((_feature(), _feature(_ID + ".json/nested")),
             f"conflicting generated path: {resource + '/nested.json'!r}"),
            *(((_feature(identifier),), f"invalid generated worldgen identifier: {identifier!r}")
              for identifier in ("minecraft:reserved", "world_lab:../escape", "world_lab:nested//marker",
                                 "world_lab:nested/con/item", "world_lab:nested/item./marker")),
            ((replace(_rule(), id="world_lab:../escape"),), "invalid generated worldgen identifier: 'world_lab:../escape'"),
            ((replace(_rule(), world_rule=replace(_rule().world_rule, dimension="minecraft:the_nether")),),
             f"invalid placed feature plan: {_ID}"),
        ):
            with self.subTest(error=error):
                self.assertEqual(self.convert(*entries), (1, "", f"error: {error}\n"))
                self.assertEqual(self.snapshot(), files)

        (self.output / resource).write_bytes(b"edited")
        self.assertEqual(self.convert(), (1, "", f"error: generated file changed: {resource!r}\n"))
        self.assertEqual(self.snapshot(), {**files, resource: b"edited"})

    def test_unowned_feature_resource_blocks_conversion_without_writes(self):
        resource = f"{_DATA}/world_lab/worldgen/feature/nested/marker.json"
        manual = self.output / resource
        manual.parent.mkdir(parents=True)
        manual.write_bytes(b"manual")
        self.assertEqual(self.convert(_feature()), (1, "", f"error: unowned output file: {resource!r}\n"))
        self.assertEqual(self.snapshot(), {resource: b"manual"})

    def test_regeneration_handles_owned_file_directory_transitions(self):
        parent = _feature("world_lab:marker")
        child = _feature("world_lab:marker.json/nested")
        prefix = f"{_DATA}/world_lab/worldgen/feature/marker.json"
        for entry, path in ((parent, prefix), (child, f"{prefix}/nested.json"), (parent, prefix)):
            code, stdout, stderr = self.convert(entry)
            self.assertEqual((code, stderr), (0, ""))
            self.assertEqual(json.loads(stdout)["counts"], {"planned": 1, "emitted": 1, "unsupported": 0})
            self.assertEqual({name for name in self.snapshot() if "/worldgen/" in name}, {path})

    def test_ledger_cannot_claim_non_generated_worldgen_shapes(self):
        self.assertEqual(self.convert()[::2], (0, ""))
        baseline = json.loads((self.output / _LEDGER).read_bytes())
        for resource in (f"{_DATA}/minecraft/worldgen/feature/marker.json",
                         f"{_DATA}/world_lab/worldgen/configured_feature/marker.json",
                         f"{_DATA}/world_lab/worldgen/placed_feature/UPPER.json"):
            with self.subTest(resource=resource):
                manual = self.output / resource
                manual.parent.mkdir(parents=True, exist_ok=True)
                manual.write_bytes(b"manual")
                forgery = {"files": {**baseline["files"], resource: sha256(b"manual").hexdigest()}}
                (self.output / _LEDGER).write_text(json.dumps(forgery), encoding="utf-8")
                files = self.snapshot()
                self.assertEqual(self.convert(), (1, "", "error: invalid generated ownership manifest\n"))
                self.assertEqual(self.snapshot(), files)
