"""Original orchard wafer fixture and public native mechanics CLI tests."""
from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from bedrock_port import script_native, script_report
from bedrock_port.__main__ import main
from bedrock_port.reader import read_addon


ITEM = "orchard_lab:wafer"
COMPONENT = "orchard_lab:finish"
PACK_UUID = "ff404ce3-0c71-4ce3-b7bf-a914506b866e"
SCRIPT = "scripts/wafer.js"
DEFINITION = "items/wafer.json"


def orchard_fixture(root, *, partial=False):
    root = Path(root)
    (root / "scripts").mkdir(parents=True)
    (root / "items").mkdir()
    (root / "manifest.json").write_text(json.dumps({
        "format_version": 2,
        "header": {"name": "Orchard Lab", "description": "Original consumption fixture", "uuid": PACK_UUID,
                   "version": [1, 0, 0], "min_engine_version": [1, 21, 100]},
        "modules": [
            {"type": "data", "uuid": "56082f70-9e2a-478b-8f5e-e215ad52f595", "version": [1, 0, 0]},
            {"type": "script", "language": "javascript", "entry": "scripts/index.js",
             "uuid": "2252ea4e-2be3-4cdb-928f-106c0d3bd6e1", "version": [1, 0, 0]},
        ],
        "dependencies": [{"module_name": "@minecraft/server", "version": "2.0.0"}],
    }), encoding="utf-8")
    (root / "scripts/index.js").write_text(
        "import './wafer.js';\n" + ("import './other.js';\n" if partial else ""), encoding="utf-8")
    if partial:
        (root / "scripts/other.js").write_text("import { world } from '@minecraft/server';\n"
                                              "world.afterEvents.playerSpawn.subscribe(ev => ev.player.addTag('orchard_ready'));\n",
                                              encoding="utf-8")
    (root / SCRIPT).write_text("""\
import { system } from '@minecraft/server';
system.beforeEvents.startup.subscribe(ev => {
    ev.itemComponentRegistry.registerCustomComponent('orchard_lab:finish', {
        onConsume(event) {
            const eater = event.source;
            if (eater?.isValid && eater.hasTag('orchard_ready')) {
                eater.addEffect('slowness', 20 * 7, { amplifier: 0 });
            }
        }
    });
});
""", encoding="utf-8")
    (root / DEFINITION).write_text(json.dumps({
        "format_version": "1.21.100",
        "minecraft:item": {"description": {"identifier": ITEM}, "components": {
            COMPONENT: {}, "minecraft:max_stack_size": 16,
            "minecraft:food": {"nutrition": 3, "saturation_modifier": 0.4, "can_always_eat": False},
            "minecraft:use_animation": "eat",
            "minecraft:use_modifiers": {"use_duration": 1.5, "movement_modifier": 0.5},
        }},
    }), encoding="utf-8")
    return root


class NativeMechanicTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        base = Path(scratch.name)
        self.input = orchard_fixture(base / "input")
        self.output = base / "generated" / "project"

    @staticmethod
    def snapshot(root):
        return {path.relative_to(root): path.read_bytes() for path in root.rglob('*') if path.is_file()}

    def invoke(self, *flags, output=None):
        return subprocess.run([sys.executable, '-B', '-m', 'bedrock_port', 'generate-mechanic',
                               str(self.input), str(output or self.output), '--item', ITEM,
                               '--component', COMPONENT, *flags], capture_output=True, text=True)

    def generated(self, *flags):
        source = self.snapshot(self.input)
        result = self.invoke(*flags)
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        report = json.loads(result.stdout)
        self.assertEqual(result.stdout, json.dumps(report, indent=2, sort_keys=True) + '\n')
        self.assertEqual(self.snapshot(self.input), source)
        self.assertEqual(json.loads((self.output / 'mechanic-report.json').read_text()), report)
        return report

    def rejected(self, message, *flags, output=None):
        destination = output or self.output
        source = self.snapshot(self.input)
        output_before = self.snapshot(destination)
        existed = destination.exists()
        result = self.invoke(*flags, output=destination)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (1, '', f'error: {message}\n'))
        self.assertEqual(self.snapshot(self.input), source)
        self.assertEqual(self.snapshot(destination), output_before)
        self.assertEqual(destination.exists(), existed)

    def test_closed_unguarded_mechanic_keeps_item_id_and_provenance(self):
        script = self.input / SCRIPT
        script.write_text(script.read_text().replace(" && eater.hasTag('orchard_ready')", ''), encoding='utf-8')
        report = self.generated()
        self.assertEqual(report['status'], 'complete')
        self.assertEqual(report['generated_item'], ITEM)
        self.assertEqual(report['input']['pack_uuid'], PACK_UUID)
        self.assertEqual(report['input']['script_sha256'], sha256(script.read_bytes()).hexdigest())
        self.assertEqual(report['input']['item_sha256'], sha256((self.input / DEFINITION).read_bytes()).hexdigest())
        self.assertEqual(report['runtime_validation'], 'not_run')
        java, = self.output.glob('src/generated/main/java/**/MechanicMod.java')
        source = java.read_text()
        for text in ('MobEffects.SLOWNESS, 140, 0, false, true, true', 'super.finishUsingItem(',
                     'return remaining;', '.consumeSeconds(1.5f)', '.stacksTo(16)', '.nutrition(3)',
                     '.saturationModifier(0.4f)', 'new UseEffects(false, true, 0.5f)'):
            self.assertIn(text, source)
        self.assertNotIn('entityTags(', source)

    def test_braced_validity_guard_generates_identical_native_item_source(self):
        script = self.input / SCRIPT
        original = script.read_text()
        call = "eater.addEffect('slowness', 20 * 7, { amplifier: 0 });"
        block = ("if (eater?.isValid && eater.hasTag('orchard_ready')) {\n"
                 f"                {call}\n            }}")
        self.assertIn(block, original)
        baseline = original.replace(block, f'if (!eater?.isValid) return;\n            {call}')
        script.write_text(baseline)
        self.assertEqual(self.generated()['status'], 'complete')
        java, = self.output.glob('src/generated/main/java/**/MechanicMod.java')
        expected = java.read_bytes()
        script.write_text(baseline.replace('return;', '{ return; }'))
        other = self.output.with_name('braced')
        result = self.invoke(output=other)
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        self.assertEqual(json.loads(result.stdout)['status'], 'complete')
        self.assertEqual((other / java.relative_to(self.output)).read_bytes(), expected)

    def test_analysis_emission_and_provenance_reuse_the_first_read(self):
        script = self.input / SCRIPT
        script.write_text(script.read_text().replace(" && eater.hasTag('orchard_ready')", ''), encoding='utf-8')
        original = self.snapshot(self.input)
        changed = orchard_fixture(self.input.with_name('changed'))
        changed_script = changed / SCRIPT
        changed_script.write_text(script.read_text().replace('20 * 7', '20 * 9'), encoding='utf-8')
        changed_item = changed / DEFINITION
        changed_item.write_text(changed_item.read_text().replace('"nutrition": 3', '"nutrition": 6'), encoding='utf-8')
        changed_original = self.snapshot(changed)
        read = Mock(side_effect=[read_addon(self.input), read_addon(changed)])
        stdout, stderr = StringIO(), StringIO()
        args = ['generate-mechanic', str(self.input), str(self.output), '--item', ITEM, '--component', COMPONENT]
        with (patch.object(script_native, 'read_addon', read), patch.object(script_report, 'read_addon', read),
              redirect_stdout(stdout), redirect_stderr(stderr)):
            self.assertEqual((main(args), stderr.getvalue()), (0, ''))
        read.assert_called_once_with(str(self.input))
        report = json.loads(stdout.getvalue())
        self.assertEqual(stdout.getvalue(), json.dumps(report, indent=2, sort_keys=True) + '\n')
        self.assertEqual(json.loads((self.output / 'mechanic-report.json').read_text()), report)
        self.assertEqual(report['input']['script_sha256'], sha256(original[Path(SCRIPT)]).hexdigest())
        self.assertEqual(report['input']['item_sha256'], sha256(original[Path(DEFINITION)]).hexdigest())
        self.assertEqual(report['mechanic']['action']['duration_ticks'], 140)
        self.assertEqual(report['food']['nutrition'], 3)
        java, = self.output.glob('src/generated/main/java/**/MechanicMod.java')
        self.assertIn('MobEffects.SLOWNESS, 140, 0', java.read_text())
        self.assertIn('.nutrition(3)', java.read_text())
        self.assertEqual(self.snapshot(self.input), original)
        self.assertEqual(self.snapshot(changed), changed_original)

    def test_unproven_reachable_callback_blocks_both_generation_modes(self):
        self.input = orchard_fixture(self.input.with_name('open'), partial=True)
        for flags in ((), ('--partial',)):
            self.rejected(f'no unambiguous supported binding of {COMPONENT} to {ITEM}', *flags)
            self.assertFalse(self.output.parent.exists())

    def test_proven_registration_with_external_tag_keeps_its_partial_carrier(self):
        self.rejected('mechanic is partial; generation requires --partial')
        self.assertFalse(self.output.parent.exists())
        report = self.generated('--partial')
        self.assertEqual(report['status'], 'partial')
        self.assertEqual(report['generated_item'], report['mod_id'] + ':partial_consumption_probe')
        self.assertEqual(report['original_item'], ITEM)
        self.assertEqual(report['pending'], ['external-tag-producer'])
        java, = self.output.glob('src/generated/main/java/**/MechanicMod.java')
        self.assertIn('player.entityTags().contains("orchard_ready")', java.read_text())
        self.assertNotIn('"wafer"', java.read_text())

    def test_missing_saturation_is_only_allowed_on_a_documented_synthetic_carrier(self):
        path = self.input / DEFINITION
        document = json.loads(path.read_text())
        del document['minecraft:item']['components']['minecraft:food']['saturation_modifier']
        path.write_text(json.dumps(document), encoding='utf-8')
        self.rejected('mechanic is partial; generation requires --partial')
        self.assertFalse(self.output.parent.exists())
        report = self.generated('--partial')
        self.assertEqual(report['status'], 'partial')
        self.assertIn('unproven-source-saturation', report['pending'])
        self.assertEqual(report['food']['saturation_modifier'], 0)
        self.assertTrue(any('not a Bedrock default' in limit for limit in report['limitations']))
        self.assertEqual(report['metrics']['mechanics_partially_translated'], 1)
        self.assertEqual(report['metrics']['elements_unlocked'], 0)

    def test_direct_binding_requires_an_evidenced_item_version_in_both_modes(self):
        script = self.input / SCRIPT
        script.write_text(script.read_text().replace(" && eater.hasTag('orchard_ready')", ''), encoding='utf-8')
        path = self.input / DEFINITION
        document = json.loads(path.read_text())
        for version in ('1.20.80', '1.21.90', '1.26.1', '99.0.0', [1, 21, 100], None):
            with self.subTest(version=version):
                document['format_version'] = version
                path.write_text(json.dumps(document), encoding='utf-8')
                for flags in ((), ('--partial',)):
                    self.rejected(f'{DEFINITION}: unsupported item format_version for direct custom components', *flags)
                self.assertFalse(self.output.parent.exists())

    def test_real_schema_version_keeps_the_native_food_subset_on_partial_carrier(self):
        path = self.input / DEFINITION
        document = json.loads(path.read_text())
        document['format_version'] = '1.26.0'
        item = document['minecraft:item']
        item['description']['menu_category'] = {'category': 'items', 'group': 'fixture_group'}
        item['components']['minecraft:icon'] = {'textures': {'default': 'orchard_test_icon'}}
        item['components']['minecraft:tags'] = {'tags': ['orchard_lab:test_tag']}
        del item['components']['minecraft:food']['saturation_modifier']
        path.write_text(json.dumps(document), encoding='utf-8')
        self.rejected('mechanic is partial; generation requires --partial')
        report = self.generated('--partial')
        self.assertEqual(report['status'], 'partial')
        self.assertEqual(report['metrics']['elements_unlocked'], 0)
        self.assertEqual(report['unsupported_item_fields'], ['minecraft:icon', 'minecraft:tags', 'description.menu_category'])
        java, = self.output.glob('src/generated/main/java/**/MechanicMod.java')
        source = java.read_text()
        self.assertIn('.nutrition(3)', source)
        self.assertIn('.saturationModifier(0.0f)', source)
        for unsupported in ('orchard_test_icon', 'orchard_lab:test_tag', 'fixture_group'):
            self.assertNotIn(unsupported, source)

    def test_unsupported_schema_or_binding_never_generates_a_carrier(self):
        path = self.input / DEFINITION
        original = path.read_text()
        for form, message in (
            ('envelope', 'unsupported item definition fields'),
            ('body', 'unsupported item definition fields'),
            ('description', 'unsupported item description fields'),
            ('legacy-only', f'no unambiguous supported binding of {COMPONENT} to {ITEM}'),
            ('mixed', 'minecraft:custom_components is not supported with a direct custom component binding'),
            ('parameters', 'the selected component must have empty binding parameters'),
            ('food', 'food or use values are outside the native subset'),
        ):
            with self.subTest(form=form):
                document = json.loads(original)
                item = document['minecraft:item']
                fields = item['components']
                if form == 'envelope':
                    document['use_beta_features'] = True
                elif form == 'body':
                    item['events'] = {}
                elif form == 'description':
                    item['description']['experimental'] = True
                elif form == 'legacy-only':
                    del fields[COMPONENT]
                    fields['minecraft:custom_components'] = [COMPONENT]
                elif form == 'mixed':
                    fields['minecraft:custom_components'] = ['orchard_lab:other']
                elif form == 'parameters':
                    fields[COMPONENT] = {'amplifier': 3}
                else:
                    fields['minecraft:food']['saturation_modifier'] = 'normal'
                path.write_text(json.dumps(document), encoding='utf-8')
                expected = message if form == 'legacy-only' else f'{DEFINITION}: {message}'
                for flags in ((), ('--partial',)):
                    self.rejected(expected, *flags)
                self.assertFalse(self.output.parent.exists())

    def test_ambiguous_bound_item_does_not_write_even_in_partial_mode(self):
        shutil.copyfile(self.input / DEFINITION, self.input / 'items/duplicate.json')
        self.rejected(f'expected exactly one item definition for {ITEM}', '--partial')
        self.assertFalse(self.output.parent.exists())

    def test_fresh_output_and_nested_project_are_preserved(self):
        self.generated('--partial')
        manual = self.output / 'src/main/java/Manual.java'
        manual.parent.mkdir(parents=True)
        manual.write_text('// manually authored\n')
        original = self.snapshot(self.output)
        self.rejected('entity generation requires a new output directory', '--partial')
        self.rejected('output must not target an entity preview project or its subdirectories', '--partial',
                      output=self.output / 'nested' / 'project')
        self.assertEqual(self.snapshot(self.output), original)
