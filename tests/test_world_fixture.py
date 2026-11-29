import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


_INITIALIZER = "src/generated/main/java/bedrockport/generated/GeneratedMod.java"
_WORLDGEN = "src/generated/main/resources/data/ore_lab/worldgen"
_CONFIGURED = f"{_WORLDGEN}/feature/emerald_vein.json"
_PLACED = f"{_WORLDGEN}/placed_feature/emerald_rule.json"
_ATTACHMENT = (
    'BiomeModifications.addFeature(BiomeSelectors.foundInOverworld().and('
    'BiomeSelectors.tag(TagKey.create(Registries.BIOME, Identifier.parse("minecraft:is_overworld")))), '
    'GenerationStep.Decoration.UNDERGROUND_ORES, '
    'ResourceKey.create(Registries.PLACED_FEATURE, Identifier.parse("ore_lab:emerald_rule")));'
)


def files(root):
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*") if path.is_file()}


class WorldFixtureTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)

    def cli(self, *args):
        result = subprocess.run([sys.executable, "-B", "-m", "tests.world_fixture", *map(str, args)],
                                text=True, encoding="utf-8", capture_output=True)
        return result.returncode, result.stdout, result.stderr

    def test_emits_reproducible_original_bedrock_ore_pack(self):
        first, second = (self.root / name for name in ("first", "second"))
        for output in (first, second):
            self.assertEqual(self.cli("build", output), (0, "", ""))
        pack = files(first / "ore-lab")
        self.assertEqual(files(second / "ore-lab"), pack)
        self.assertEqual(pack.keys(), {"manifest.json", "features/emerald_vein.json", "feature_rules/emerald_rule.json"})
        self.assertEqual(json.loads(pack["manifest.json"])["modules"][0]["type"], "data")
        self.assertEqual(json.loads(pack["features/emerald_vein.json"]), {
            "format_version": "1.13.0", "minecraft:ore_feature": {
                "description": {"identifier": "ore_lab:emerald_vein"}, "count": 8,
                "replace_rules": [{"places_block": "minecraft:emerald_block",
                                   "may_replace": ["minecraft:stone", "minecraft:deepslate"]}],
            },
        })
        self.assertEqual(json.loads(pack["feature_rules/emerald_rule.json"]), {
            "format_version": "1.21.60", "minecraft:feature_rules": {
                "description": {"identifier": "ore_lab:emerald_rule", "places_feature": "ore_lab:emerald_vein"},
                "conditions": {"placement_pass": "underground_pass",
                               "minecraft:biome_filter": {"test": "has_biome_tag", "value": "overworld"}},
                "distribution": {"iterations": 8, "coordinate_eval_order": "xzy",
                                 "x": {"distribution": "uniform", "extent": [0, 15]},
                                 "y": {"distribution": "uniform", "extent": [-30, -18]},
                                 "z": {"distribution": "uniform", "extent": [0, 15]}},
            },
        })
        before = files(first)
        self.assertEqual(self.cli("build", first), (1, "", "world fixture: Bedrock pack already exists\n"))
        self.assertEqual(files(first), before)

    def project(self, attachment=_ATTACHMENT):
        # Representative converter output for the control helper, not runtime input.
        candidate = self.root / "candidate"
        source = ("class GeneratedMod {\n    public void onInitialize() {\n"
                  f"        registerItems();\n        {attachment}\n        finish();\n    }}\n}}\n")
        contents = {"build.gradle": b"build\n", "settings.gradle": b"settings\n",
                    ".bedrock-port-generated.json": b"ledger is not a probe input\n",
                    _INITIALIZER: source.replace("\n", "\r\n").encode(),
                    _CONFIGURED: b'{ "type": "minecraft:ore" }\n',
                    _PLACED: b'{ "feature": "ore_lab:emerald_vein" }\n',
                    "src/main/resources/unrelated.json": b"{}\n"}
        for relative, data in contents.items():
            path = candidate / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        return candidate, contents

    def test_prepares_control_with_only_one_attachment_removed(self):
        candidate, before = self.project()
        control = self.root / "control"
        self.assertEqual(self.cli("prepare", candidate, control), (0, "", ""))
        self.assertEqual(files(candidate), before)
        expected = {path: data for path, data in before.items() if path != ".bedrock-port-generated.json"}
        expected[_INITIALIZER] = expected[_INITIALIZER].replace(_ATTACHMENT.replace("\n", "\r\n").encode(), b"")
        self.assertEqual(files(control), expected)
        self.assertEqual(self.cli("prepare", candidate, control),
                         (1, "", "world fixture: control directory already exists\n"))
        self.assertEqual(files(control), expected)
        self.assertEqual(files(candidate), before)

    def test_refuses_missing_duplicate_or_wrong_attachment_without_creating_control(self):
        wrong_rule = _ATTACHMENT.replace('ore_lab:emerald_rule', 'ore_lab:other_rule')
        for attachment in ("", _ATTACHMENT + "\n        " + _ATTACHMENT, wrong_rule,
                           _ATTACHMENT + "\n        " + wrong_rule,
                           _ATTACHMENT.replace('minecraft:is_overworld', 'minecraft:is_nether'),
                           _ATTACHMENT.replace('UNDERGROUND_ORES', 'VEGETAL_DECORATION')):
            with self.subTest(attachment=attachment):
                candidate, before = self.project(attachment)
                control = self.root / "control"
                self.assertEqual(self.cli("prepare", candidate, control),
                                 (1, "", "world fixture: expected exactly one generated Ore Lab biome attachment\n"))
                self.assertFalse(control.exists())
                self.assertEqual(files(candidate), before)

    def test_refuses_candidate_without_native_registry_output(self):
        candidate, _ = self.project()
        (candidate / _PLACED).unlink()
        before = files(candidate)
        control = self.root / "control"
        self.assertEqual(self.cli("prepare", candidate, control),
                         (1, "", f"world fixture: missing converter output: {_PLACED}\n"))
        self.assertFalse(control.exists())
        self.assertEqual(files(candidate), before)
