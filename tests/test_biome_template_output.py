"""Verify biome and template resources through the public conversion command."""
from dataclasses import dataclass, replace
from hashlib import sha256
import json
import unittest

from bedrock_port.custom_biomes import CustomBiomePlan, CustomBiomeResolver, plan_custom_biome, plan_custom_biome_rule
from bedrock_port.planner import Entry, Plan
from bedrock_port.template_native import TEMPLATE_RUNTIME
from bedrock_port.template_placement import plan_template_placement
from tests import test_world_output as world
from tests.test_custom_biomes import lagoon, leaf, rule
from tests.test_template_placement import KIND, definition, target


_BIOME_ID = "fixture:nested/lagoon"
_BIOME = f"{world._DATA}/fixture/worldgen/biome/nested/lagoon.json"
_MODIFIER = f"{world._DATA}/fixture/fabric/biome_modifier/nested/attach.json"
_PLACED = f"{world._DATA}/fixture/worldgen/placed_feature/nested/attach.json"
_HELPER = "src/generated/main/java/bedrockport/generated/BedrockTemplateFeature.java"
_TEMPLATE = f"{world._DATA}/marker_lab/structure/nested/arch.nbt"
_CONFIG = f"{world._DATA}/marker_lab/worldgen/feature/arch_patch.json"
_GAME_JAVA = "src/generated/gametest/java/bedrockport/gametest/GeneratedGameTests.java"


@dataclass(frozen=True)
class _BiomeEntry(Entry):
    custom_biome: CustomBiomePlan | None = None


def _biome(identifier=_BIOME_ID, tags=("overworld",)):
    plan = plan_custom_biome(lagoon(identifier, tags))
    return _BiomeEntry("biome", identifier, "biomes/fixture.json", "fixture",
                       custom_biome=plan, limitations=plan.limitations)


def _custom_rule(biomes, feature=world._ID):
    document = rule(leaf("overworld"))
    document["minecraft:feature_rules"]["description"]["identifier"] = "fixture:nested/attach"
    plan = plan_custom_biome_rule(document, lambda _: feature,
                                  CustomBiomeResolver(entry.custom_biome for entry in biomes))
    return Entry("feature_rule", plan.id, "feature_rules/attach.json", "fixture",
                 world_rule=plan, limitations=plan.limitations, reason=plan.reason)


def _template(structure, identifier="marker_lab:arch_patch", **fields):
    document = definition(**fields)
    document[KIND]["description"]["identifier"] = identifier
    plan = plan_template_placement(document, resolve_template=lambda _: (structure, None))
    return Entry("world_feature", identifier, "features/arch.json", "fixture", world_feature=plan,
                 limitations=plan.limitations, reason=plan.reason)


class BiomeTemplateOutputTests(unittest.TestCase):
    setUp = world.WorldOutputTests.setUp
    convert = world.WorldOutputTests.convert
    snapshot = world.WorldOutputTests.snapshot

    def assert_converted(self, *entries, placement=None):
        plan = Plan((), entries, {})
        emitted = [{"type": entry.kind, "id": entry.id,
                    **({"limitations": list(entry.limitations)} if entry.limitations else {}),
                    **({"placement_validation": placement} if entry.kind == "structure" else {})}
                   for entry in plan.planned]
        report = {"inventory": plan.report(), "emitted": emitted,
                  "counts": {"planned": len(emitted), "emitted": len(emitted),
                             "unsupported": len(entries) - len(emitted)}}
        self.assertEqual(self.convert(*entries), (0, json.dumps(report, indent=2, sort_keys=True) + "\n", ""))

    def put(self, relative, data):
        path = self.output / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def assert_rejected(self, entries, error):
        before = self.snapshot()
        self.assertEqual(self.convert(*entries), (1, "", f"error: {error}\n"))
        self.assertEqual(self.snapshot(), before)

    def assert_owned(self, files, paths):
        ledger = json.loads(files[world._LEDGER])["files"]
        self.assertEqual({path: ledger[path] for path in paths},
                         {path: sha256(files[path]).hexdigest() for path in paths})

    def test_exact_registry_resources_and_no_custom_java_attachment_or_game_test(self):
        match = _biome()
        other = _biome("fixture:unmatched", ("other",))
        item = Entry("item", "fixture:lagoon", "items/lagoon.json", "fixture",
                     data={"stack_size": 16, "names": {}}, texture_bytes=b"fixture")
        feature, vanilla = world._feature(), world._rule()
        self.assert_converted(item, feature, vanilla)
        baseline = self.snapshot()
        attachment = _custom_rule((match, other))
        entries = (item, feature, vanilla, match, other, attachment)
        self.assert_converted(*entries)
        files = self.snapshot()
        new = {_BIOME, f"{world._DATA}/fixture/worldgen/biome/unmatched.json", _MODIFIER, _PLACED}
        self.assertEqual(files.keys() - baseline.keys(), new)
        self.assertEqual({p for p in baseline if baseline[p] != files[p]}, {world._LEDGER})
        self.assertEqual(json.loads(files[_BIOME]), {
            "temperature": 0.6, "downfall": 0.8, "has_precipitation": True,
            "effects": {"water_color": "#3f76e4"}, "carvers": [], "features": [],
        })
        self.assertEqual(json.loads(files[_MODIFIER]), {
            "type": "fabric:add_features", "biomes": [_BIOME_ID], "features": ["fixture:nested/attach"],
            "step": "vegetal_decoration",
        })
        self.assertEqual(json.loads(files[_PLACED]), attachment.world_rule.placed_feature)
        self.assertIn(b'checkItem(test, "fixture:lagoon", 16)', files[_GAME_JAVA])
        self.assertIn(b"BiomeSelectors.foundInOverworld()", files[world._MOD])
        self.assert_owned(files, new)
        self.assert_converted(*reversed(entries))
        self.assertEqual(self.snapshot(), files)

        # A hand-maintained resource can take over an old path when it is no longer emitted.
        manual = _BIOME.replace("src/generated/main/", "src/main/")
        self.put(manual, b"manual")
        self.assert_converted(item, feature, vanilla)
        self.assertEqual(self.snapshot(), {**baseline, manual: b"manual"})

    def test_template_options_source_sets_single_registration_and_stale_cleanup(self):
        structure = target(rotation=90)
        placement = {"status": "not_run", "game_test":
                     "bedrock_port_gametest:structure/marker_lab/nested/arch/-place"}
        self.assert_converted(structure, placement=placement)
        baseline = self.snapshot()
        feature = _template(structure, adjustment_radius=2, constraints={"grounded": {}, "unburied": {},
                            "block_intersection": {"block_allowlist": ["minecraft:air"]}})
        default = _template(structure, "marker_lab:nested/default", facing_direction="west")
        rule_entry = world._rule("marker_lab:arch_patch", biome="desert", feature=feature.id)
        self.assert_converted(structure, feature, default, rule_entry, placement=placement)
        files = self.snapshot()
        default_path = f"{world._DATA}/marker_lab/worldgen/feature/nested/default.json"
        placed = f"{world._DATA}/marker_lab/worldgen/placed_feature/arch_patch.json"
        generated = {_CONFIG, default_path, placed, _HELPER}
        self.assertEqual(files.keys() - baseline.keys(), generated)
        self.assertEqual(files[_TEMPLATE], structure.structure_nbt)
        self.assertEqual(json.loads(files[default_path]), {"type": "bedrock_port_generated:template_placement",
                         "template": "marker_lab:nested/arch", "rotation": "none", "size": [3, 2, 2]})
        self.assertEqual(json.loads(files[_CONFIG]), {"type": "bedrock_port_generated:template_placement",
                         "template": "marker_lab:nested/arch", "rotation": "counterclockwise_90",
                         "size": [3, 2, 2], "adjustment_radius": 2, "grounded": True, "unburied": True,
                         "block_allowlist": ["minecraft:air"]})
        self.assertEqual(json.loads(files[placed]), rule_entry.world_rule.placed_feature)
        self.assertEqual(files[_HELPER], TEMPLATE_RUNTIME.java_source.encode())
        initializer = files[world._MOD].split(b"public void onInitialize() {\n", 1)[1]
        self.assertTrue(initializer.startswith(b"        BedrockTemplateFeature.register();\n"))
        self.assertEqual(files[world._MOD].count(b"BedrockTemplateFeature.register();"), 1)
        self.assertEqual({p: b for p, b in files.items() if p.startswith("src/generated/gametest/")},
                         {p: b for p, b in baseline.items() if p.startswith("src/generated/gametest/")})
        self.assertIn(b"java.srcDir 'src/generated/main/java'", files["build.gradle"])
        self.assertIn(b"resources.srcDir 'src/generated/main/resources'", files["build.gradle"])
        self.assertIn(b"java.setSrcDirs(['src/generated/gametest/java'])", files["build.gradle"])
        self.assert_owned(files, generated)
        self.assert_converted(rule_entry, default, feature, structure, placement=placement)
        self.assertEqual(self.snapshot(), files)
        self.assert_converted(structure, placement=placement)
        self.assertEqual(self.snapshot(), baseline)

    def test_worldgen_collisions_and_invalid_plans_do_not_change_existing_output(self):
        self.assert_converted()
        biome = _biome()
        custom = _custom_rule((biome,))
        leaf_feature = world._feature()
        duplicate_placement = world._rule(custom.id)
        for entries, error in (
            ((biome, biome), f"conflicting generated path: {_BIOME!r}"),
            ((biome, _biome(_BIOME_ID + ".json/child")),
             f"conflicting generated path: {_BIOME + '/child.json'!r}"),
            ((biome, custom, leaf_feature, duplicate_placement), f"conflicting generated path: {_PLACED!r}"),
            ((replace(biome, id="minecraft:plains"),), "invalid generated worldgen identifier: 'minecraft:plains'"),
            ((replace(biome, custom_biome=replace(biome.custom_biome, reason="rejected")),),
             f"invalid custom biome plan: {_BIOME_ID}"),
            ((biome, leaf_feature, replace(custom, world_rule=replace(custom.world_rule, biome_ids=("#minecraft:is_overworld",)))),
             f"invalid placed feature plan: {custom.id}"),
        ):
            with self.subTest(error=error):
                self.assert_rejected(entries, error)

    def test_manual_resource_and_helper_collisions_are_preflighted(self):
        structure, biome = target(), _biome()
        custom = _custom_rule((biome,))
        manual_java = _HELPER.replace("src/generated/main/", "src/main/")
        cases = [(_HELPER, "unowned output file"),
                 (_HELPER.replace("BedrockTemplateFeature.java", "bedrocktemplatefeature.java"), "unowned output file"),
                 (manual_java, "conflicting generated helper"),
                 (manual_java.replace("bedrockport/", "BedrockPort/"), "conflicting generated helper")]
        cases.extend((path.replace("src/generated/main/", "src/main/"), "conflicting generated resource")
                     for path in (_BIOME, _MODIFIER.replace("nested/", "Nested/"), _PLACED, _CONFIG, _TEMPLATE))
        for index, (path, error) in enumerate(cases):
            with self.subTest(path=path):
                self.output = self.source.with_name(f"output-{index}")
                self.put(path, b"manual")
                self.assert_rejected((biome, custom, world._feature(), structure, _template(structure)),
                                     f"{error}: {path!r}")

    def test_owned_template_helper_cannot_be_silently_removed_or_forged(self):
        structure = target()
        feature = _template(structure)
        placement = {"status": "not_run", "game_test":
                     "bedrock_port_gametest:structure/marker_lab/nested/arch/-place"}
        self.assert_converted(structure, feature, placement=placement)
        files = self.snapshot()
        self.put(_HELPER, b"edited")
        self.assert_rejected((structure,), f"generated file changed: {_HELPER!r}")
        self.put(_HELPER, files[_HELPER])
        stranger = _HELPER.replace("BedrockTemplateFeature.java", "HandwrittenFeature.java")
        self.put(stranger, b"manual")
        ledger = json.loads(files[world._LEDGER])
        ledger["files"][stranger] = sha256(b"manual").hexdigest()
        self.put(world._LEDGER, json.dumps(ledger).encode())
        self.assert_rejected((structure,), "invalid generated ownership manifest")

    def test_runtime_must_match_the_exact_template_helper(self):
        self.assert_converted()
        structure = target()
        entry = _template(structure)
        for runtime in (None, replace(TEMPLATE_RUNTIME, java_path="bedrockport/generated/Unowned.java")):
            with self.subTest(runtime=runtime is not None):
                invalid = replace(entry, world_feature=replace(entry.world_feature, runtime=runtime))
                self.assert_rejected((structure, invalid), f"invalid configured feature runtime: {entry.id}")

    def test_template_config_must_reference_an_emitted_structure(self):
        self.assert_converted()
        structure = target()
        entry = _template(structure)
        payload = {**entry.world_feature.configured_feature, "template": "marker_lab:other"}
        mismatched = replace(entry, world_feature=replace(entry.world_feature, configured_feature=payload))
        self.assert_rejected((structure, mismatched), f"invalid template reference for configured feature: {entry.id}")
        self.assert_rejected((entry,), f"missing Java structure NBT: {structure.id}")
