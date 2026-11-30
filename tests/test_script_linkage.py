"""Public regression controls for script dependency and generation gates."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from bedrock_port.script_tokens import MAX_SOURCE_CHARS
from tests.test_script_native import ITEM, COMPONENT, PACK_UUID, orchard_fixture


class ScriptLinkageTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.output = Path(scratch.name) / 'output'
        self.root = self.output.with_name('addon')
        self.input = orchard_fixture(self.root / 'Logic')
        self.entry = self.input / 'scripts/index.js'

    def snapshot(self):
        return {p: p.read_bytes() if p.is_file() else None for p in self.root.parent.rglob('*')}

    def run_cli(self, *args):
        return subprocess.run([sys.executable, '-B', '-m', 'bedrock_port', *map(str, args)],
                              capture_output=True, text=True, encoding='utf-8')

    def analyze(self):
        before = self.snapshot()
        result = self.run_cli('analyze-scripts', self.root)
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        report = json.loads(result.stdout)
        self.assertEqual(result.stdout, json.dumps(report, indent=2, sort_keys=True) + '\n')
        self.assertEqual(self.snapshot(), before)
        return report, next(p for p in report['packs'] if p['uuid'] == PACK_UUID)

    def generate(self, output=None):
        return self.run_cli('generate-mechanic', self.root, output or self.output, '--item', ITEM, '--component', COMPONENT, '--partial')

    def rejected(self, message=None):
        message = message or f'no unambiguous supported binding of {COMPONENT} to {ITEM}'
        before = self.snapshot()
        with tempfile.TemporaryDirectory() as scratch:
            output = Path(scratch) / 'output'
            result = self.generate(output)
            self.assertEqual((result.returncode, result.stderr),
                             (1, f'error: {message}\n'))
            self.assertEqual(result.stdout, '')
            self.assertEqual(list(Path(scratch).iterdir()), [])
        self.assertEqual(self.snapshot(), before)

    def test_local_member_resolution_is_not_symbol_or_attribute_validation(self):
        (self.entry.parent / 'config.json').write_text('{}', encoding='utf-8')
        (self.entry.parent / 'helper.js').write_text('export const present = 1;', encoding='utf-8')
        for source, path, linkage in [
            ("import { setup } from './helper.js';\nimport './wafer.js';", 'scripts/helper.js', 'missing-export'),
            ("import './wafer.js'\nwith { type: 'json' };", 'scripts/wafer.js', 'unsupported-import-attributes'),
            ("import './config.json' with { type: 'json' };\nimport './wafer.js';", None, 'unsupported-import-attributes'),
            ("export * from './wafer.js';", 'scripts/wafer.js', 'unproven-symbol-evaluation'),
            ("import type { setup } from './helper.js';\nimport './wafer.js';", None, 'unsupported-module'),
        ]:
            with self.subTest(source=source):
                self.entry.write_text(source, encoding='utf-8')
                self.rejected()
                _, pack = self.analyze()
                edge = pack['scripts'][0]['imports'][0]
                self.assertEqual((edge['target'], edge['linkage']), (path, linkage))
                row, = [d for d in pack['diagnostics'] if d['code'] == linkage]
                self.assertEqual((row['path'], row['line']), ('scripts/index.js', 1))
                self.assertTrue(row['remediation'])
                self.assertFalse(pack['import_closure_complete'])

    def test_pure_named_import_does_not_replace_or_block_the_existing_mechanic(self):
        (self.entry.parent / 'helper.js').write_text('export const n = 1;', encoding='utf-8')
        self.entry.write_text("import { n as unused } from './helper.js';\nimport './wafer.js';", encoding='utf-8')
        _, pack = self.analyze()
        self.assertEqual([edge['linkage'] for edge in pack['scripts'][0]['imports']], ['resolved-symbols', 'side-effect'])
        self.assertEqual((pack['import_closure_complete'], pack['loading_blocked']), (True, False))
        self.assertEqual(len(pack['patterns']), 1)
        result = self.generate()
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        project = json.loads(result.stdout)
        self.assertEqual(result.stdout, json.dumps(project, indent=2, sort_keys=True) + '\n')
        self.assertEqual(project['status'], 'partial')

    def test_named_startup_aliases_select_the_exact_registration_across_transitive_imports(self):
        main = self.entry.with_name('wafer.js')
        source = main.read_text(encoding='utf-8').replace(
            'system.beforeEvents.startup.subscribe(ev => {',
            "const component = 'orchard_lab:finish';\nfunction start(ev) {\n    const registry = ev.itemComponentRegistry;\n    const alias = registry;").replace(
            "ev.itemComponentRegistry.registerCustomComponent('orchard_lab:finish',", 'alias.registerCustomComponent(component,')
        source = source.removesuffix('});\n') + '}\nsystem.beforeEvents.startup.subscribe(start);\n'
        source = source.replace('function start(ev) {\n    const registry = ev.itemComponentRegistry;',
                                'function start({ itemComponentRegistry: registry }) {')
        self.entry.write_text("import './bootstrap.js';", encoding='utf-8')
        self.entry.with_name('bootstrap.js').write_text("import './wafer.js';", encoding='utf-8')
        config = self.entry.with_name('config.js')
        config.write_text("import './inert.js';", encoding='utf-8')
        inert = self.entry.with_name('inert.js')
        inert.write_text('const detail = 1;', encoding='utf-8')
        for prefix in ('', "import './config.js';\n"):
            with self.subTest(prefix=prefix):
                main.write_text(prefix + source, encoding='utf-8')
                self.assert_named_startup(main, 3 + bool(prefix), self.output.with_name(f'output-{bool(prefix)}'))

        for body, code in [('install();', 'unproven-registration-coverage'),
                           ('const detail = 1; const detail = 2;', 'duplicate-module-binding'),
                           ('const await = 1;', 'invalid-module-binding')]:
            with self.subTest(body=body):
                inert.write_text(body, encoding='utf-8')
                self.rejected()
                report, pack = self.analyze()
                self.assertIn(code, {row['code'] for row in pack['diagnostics']})
                self.assertEqual((report['metrics']['registrations_selected'], pack['patterns'][0]['selectors']), (0, []))

    def assert_named_startup(self, main, function_line, destination):
        report, pack = self.analyze()
        registration, = pack['registrations']
        pattern, = pack['patterns']
        self.assertEqual((registration['path'], registration['component_id'], registration['status'], registration['span']),
                         ('scripts/wafer.js', COMPONENT, 'resolved', pattern['spans']['registration']))
        raw = main.read_bytes().decode('utf-8')
        self.assertTrue(raw[registration['span']['start']:registration['span']['end']].startswith('alias.registerCustomComponent(component,'))
        self.assertEqual(registration['provenance']['startup_function']['line'], function_line)
        script = next(row for row in pack['scripts'] if row['path'] == registration['path'])
        attempt, = script['registration_attempts']
        self.assertEqual((attempt['component'], attempt['confidence']), (COMPONENT, 'proven'))
        self.assertEqual([row['code'] for row in pack['diagnostics']], ['partial-item-mechanic'])
        self.assertEqual(tuple(report['metrics'][k] for k in ('registration_sites', 'registrations_resolved', 'registrations_selected')), (1, 1, 1))
        self.assertEqual(pack['graph']['status'], 'closed')
        before = self.snapshot()
        result = self.generate(destination)
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        native = json.loads(result.stdout)
        self.assertEqual(result.stdout, json.dumps(native, indent=2, sort_keys=True) + '\n')
        self.assertEqual(native['input']['binding']['registration'], pack['items'][0]['bindings'][0]['registration'])
        self.assertEqual({p: data for p, data in self.snapshot().items() if not p.is_relative_to(destination)}, before)

    def test_cross_pack_duplicate_and_conditional_competitors_use_distinct_site_identity(self):
        other = orchard_fixture(self.root / 'Other')
        manifest_path = other / 'manifest.json'
        doc = json.loads(manifest_path.read_text(encoding='utf-8'))
        doc['header']['uuid'] = '00000000-0000-4000-8000-000000000077'
        for i, module in enumerate(doc['modules'], 1):
            module['uuid'] = f'00000000-0000-4000-8000-00000000008{i}'
        manifest_path.write_text(json.dumps(doc), encoding='utf-8')
        item_path = other / 'items/wafer.json'
        doc = json.loads(item_path.read_text(encoding='utf-8'))
        doc['minecraft:item']['description']['identifier'] = 'other:wafer'
        item_path.write_text(json.dumps(doc), encoding='utf-8')
        script = other / 'scripts/wafer.js'
        orig = script.read_text(encoding='utf-8')
        for phase, source, status, error in (
            ('duplicate', orig, 'duplicate', f'expected exactly one recognized registration for {COMPONENT}'),
            ('conditional', orig.replace('    ev.itemComponentRegistry', '    if (true) {\n    ev.itemComponentRegistry')
             .replace('    });\n});', '    });\n    }\n});'), 'ambiguous', None),
        ):
            with self.subTest(phase=phase):
                script.write_text(source, encoding='utf-8')
                self.rejected(error)
                report, pack = self.analyze()
                registration, = pack['registrations']
                self.assertEqual((registration['path'], registration['status']), ('scripts/wafer.js', status))
                self.assertEqual(tuple(report['metrics'][k] for k in ('registration_sites', 'registrations_resolved', 'registrations_selected')), (2, 0, 0))
                self.assertEqual(pack['patterns'][0]['selectors'], [])

    def test_unrecognized_registration_attempts_are_inventory_not_selection_proof(self):
        self.entry.write_text("import './wafer.js';\nimport './extra.js';\n", encoding='utf-8')
        extra = self.entry.with_name('extra.js')
        template = "import { system } from '@minecraft/server';\nsystem.beforeEvents.startup.subscribe(e => { %s; });\n"
        for call, code, expected in [
            (f"e.itemComponentRegistry.registerCustomComponent('{COMPONENT}', unknown)", 'ambiguous-registration', COMPONENT),
            (f"e.itemComponentRegistry['registerCustomComponent']('{COMPONENT}', unknown)", 'ambiguous-registration', COMPONENT),
            ("e.itemComponentRegistry.registerCustomComponent(id, unknown)", 'unresolved-registration-id', None),
            ("e.itemComponentRegistry?.[method](id, unknown)", 'unresolved-registration-id', None),
            (f"e.itemComponentRegistry.registerCustomComponent('{COMPONENT}' + tail, unknown)", 'unresolved-registration-id', None),
        ]:
            with self.subTest(call=call):
                extra.write_text(template % call, encoding='utf-8')
                self.rejected()
                _, pack = self.analyze()
                self.assertEqual(len(pack['patterns']), 1)
                binding, = pack['items'][0]['bindings']
                self.assertEqual(binding['status'], 'blocked')
                self.assertIn(code, {d['code'] for d in pack['diagnostics']})
                source = next(s for s in pack['scripts'] if s['path'] == 'scripts/extra.js')
                attempt, = source['registration_attempts']
                self.assertEqual((attempt['component'], attempt['confidence'], attempt['span']['line']), (expected, 'candidate', 2))
        extra.write_text(template % "e.itemComponentRegistry.registerCustomComponent('orchard_lab:different', unknown)", encoding='utf-8')
        self.rejected()
        report, pack = self.analyze()
        self.assertEqual(pack['patterns'][0]['selectors'], [])
        registration, = pack['registrations']
        self.assertEqual(registration['status'], 'ambiguous')
        self.assertEqual(tuple(report['metrics'][k] for k in ('registration_sites', 'registrations_resolved', 'registrations_selected')), (1, 0, 0))
        self.assertIn('unproven-registration-coverage', {row['code'] for row in pack['diagnostics']})
        sibling = next(row for row in pack['scripts'] if row['path'] == 'scripts/extra.js')
        self.assertEqual(sibling['registration_coverage'], 'unknown')

        source = self.entry.with_name('wafer.js').read_text(encoding='utf-8')
        extra.write_text(source.replace(COMPONENT, 'orchard_lab:different'), encoding='utf-8')
        item_path = self.input / 'items/wafer.json'
        doc = json.loads(item_path.read_text(encoding='utf-8'))
        doc['minecraft:item']['components']['orchard_lab:different'] = {}
        item_path.write_text(json.dumps(doc), encoding='utf-8')
        report, pack = self.analyze()
        self.assertEqual(tuple(report['metrics'][k] for k in ('registration_sites', 'registrations_resolved', 'registrations_selected')), (2, 2, 2))
        selected = next(p for p in pack['patterns'] if p['component_id'] == COMPONENT)['selectors'][0]
        self.assertEqual((selected['status'], selected['pending']), ('partial', ['other-item-bindings', 'external-tag-producer']))
        before = self.snapshot()
        result = self.generate()
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        project = json.loads(result.stdout)
        self.assertEqual(result.stdout, json.dumps(project, indent=2, sort_keys=True) + '\n')
        self.assertEqual((project['status'], project['metrics']['elements_unlocked']), ('partial', 0))
        self.assertEqual({p: data for p, data in self.snapshot().items() if not p.is_relative_to(self.output)}, before)

    def test_unscanned_reachable_registration_cannot_certify_selection(self):
        self.entry.write_text("import './wafer.js';\nimport './large.js';\n", encoding='utf-8')
        (self.entry.parent / 'large.js').write_bytes(b' ' * (MAX_SOURCE_CHARS + 1))
        self.rejected()
        _, pack = self.analyze()
        self.assertEqual(pack['patterns'][0]['generation_status'], 'blocked')
        self.assertIn('source-limit', {row['code'] for row in pack['diagnostics']})

    def test_exact_resource_link_proves_only_geometry_bytes_with_closed_graphs(self):
        resource = self.root / 'Art'
        resource.mkdir()
        uuid = '00000000-0000-4000-8000-000000000111'
        manifest = lambda key: {'format_version': 2, 'header': {'uuid': key, 'name': 'Art', 'version': [1, 0, 0]},
                                'modules': [{'type': 'resources'}]}
        (resource / 'manifest.json').write_text(json.dumps(manifest(uuid)), encoding='utf-8')
        model = resource / 'models/entity/wafer.geo.json'
        model.parent.mkdir(parents=True)
        doc = {'format_version': '1.12.0', 'minecraft:geometry': [{'description': {
            'identifier': 'geometry.wafer', 'texture_width': 16, 'texture_height': 16}}]}
        model.write_text(json.dumps(doc), encoding='utf-8')
        path = self.input / 'manifest.json'
        behavior = json.loads(path.read_text())
        behavior['dependencies'].append({'uuid': uuid, 'version': [1, 0, 0]})
        path.write_text(json.dumps(behavior), encoding='utf-8')
        _, pack = self.analyze()
        row, = pack['graph']['assets']
        self.assertEqual((row['path'], row['domain'], row['status'], row['pack_uuid']),
                         ('models/entity/wafer.geo.json', 'geometry_bytes', 'independent', uuid))
        self.assertFalse(pack['independence_proven'])
        self.assertFalse(pack['items'][0]['independence_proven'])
        self.entry.write_text("import './wafer.js';\nimport('./wafer.js');\n", encoding='utf-8')
        _, pack = self.analyze()
        row, = pack['graph']['assets']
        self.assertEqual(row['status'], 'unknown')
        self.entry.write_text("import './wafer.js';\n", encoding='utf-8')
        other = orchard_fixture(self.root / 'Other')
        other_manifest = other / 'manifest.json'
        other_doc = json.loads(other_manifest.read_text())
        other_doc['header']['uuid'] = '00000000-0000-4000-8000-000000000113'
        other_manifest.write_text(json.dumps(other_doc), encoding='utf-8')
        (other / 'scripts/index.js').write_text('someUnmodeledWorldOperation();\n', encoding='utf-8')
        _, pack = self.analyze()
        row, = pack['graph']['assets']
        self.assertEqual((pack['graph']['status'], row['status']), ('closed', 'unknown'))
        second = self.root / 'Art2'
        second.mkdir()
        second_uuid = '00000000-0000-4000-8000-000000000112'
        (second / 'manifest.json').write_text(json.dumps(manifest(second_uuid)), encoding='utf-8')
        behavior['dependencies'].append({'uuid': second_uuid, 'version': [1, 0, 0]})
        path.write_text(json.dumps(behavior), encoding='utf-8')
        _, pack = self.analyze()
        self.assertFalse(any(r['status'] == 'independent' for r in pack['graph']['assets']))

    def test_metrics_distinguish_known_phase_members_from_candidates(self):
        (self.entry.parent / 'extra.js').write_text("import { system, world } from '@minecraft/server';\n"
            "system.afterEvents.startup.subscribe(f);\nsystem.beforeEvents.startup.subscribe(f);\n"
            "world.afterEvents.notARealEvent.subscribe(f);\nsystem.notARealCall(f);\n", encoding='utf-8')
        self.entry.write_text("import './wafer.js';\nimport './extra.js';\n", encoding='utf-8')
        report, pack = self.analyze()
        metrics = report['metrics']
        self.assertEqual((metrics['functions_recognized'], metrics['events_recognized'],
                          metrics['functions_candidates'], metrics['events_candidates']), (2, 2, 3, 2))
        script = next(s for s in pack['scripts'] if s['path'] == 'scripts/extra.js')
        self.assertEqual([r['confidence'] for r in script['events']], ['candidate', 'direct-pattern', 'candidate'])
        self.assertEqual(metrics['mechanics_emitted'], 0)
        self.assertEqual(metrics['behaviors_verified_in_game'], 0)
