"""Public regression controls for script dependency and generation gates."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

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

    def rejected(self):
        before = self.snapshot()
        with tempfile.TemporaryDirectory() as scratch:
            output = Path(scratch) / 'output'
            result = self.generate(output)
            self.assertEqual((result.returncode, result.stderr),
                             (1, f'error: no unambiguous supported binding of {COMPONENT} to {ITEM}\n'))
            self.assertEqual(result.stdout, '')
            self.assertEqual(list(Path(scratch).iterdir()), [])
        self.assertEqual(self.snapshot(), before)

    def test_local_member_resolution_is_not_symbol_or_attribute_validation(self):
        (self.entry.parent / 'config.json').write_text('{}', encoding='utf-8')
        for source, path, linkage in [
            ("import { setup } from './wafer.js';", 'scripts/wafer.js', 'unsupported-symbol-linkage'),
            ("import './wafer.js'\nwith { type: 'json' };", 'scripts/wafer.js', 'unsupported-import-attributes'),
            ("import './config.json' with { type: 'json' };\nimport './wafer.js';", None, 'unsupported-import-attributes'),
            ("export * from './wafer.js';", 'scripts/wafer.js', 'unsupported-symbol-linkage'),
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

    def test_unrecognized_registration_attempts_block_only_conflicting_or_unknown_ids(self):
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
        _, pack = self.analyze()
        self.assertEqual(pack['patterns'][0]['selectors'][0]['status'], 'partial')
        result = self.generate()
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        project = json.loads(result.stdout)
        self.assertEqual(result.stdout, json.dumps(project, indent=2, sort_keys=True) + '\n')
        self.assertEqual(project['status'], 'partial')

    def test_unscanned_reachable_registration_cannot_certify_selection(self):
        self.entry.write_text("import './wafer.js';\nimport './large.js';\n", encoding='utf-8')
        (self.entry.parent / 'large.js').write_bytes(b' ' * (256 * 1024 + 1))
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
