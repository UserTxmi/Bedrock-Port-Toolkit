"""Static, pack-local symbol evidence through the public JSON CLI."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class ScriptSymbolTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.pack = self.root / 'logic'
        self.uuid = '00000000-0000-4000-8000-000000000072'
        self.manifest(self.pack, self.uuid)

    def manifest(self, pack, uuid):
        pack.mkdir()
        (pack / 'manifest.json').write_text(json.dumps({
            'format_version': 2, 'header': {'name': 'Symbols', 'uuid': uuid, 'version': [1, 0, 0]},
            'modules': [{'type': 'data'}, {'type': 'script', 'language': 'javascript', 'entry': 'main.js'}],
        }), encoding='utf-8')

    def analyze(self, files, source=None):
        for path, js in files.items():
            (self.pack / path).write_text(js, encoding='utf-8')
        def snapshot():
            return {p: p.read_bytes() if p.is_file() else None for p in self.root.rglob('*')}
        before = snapshot()
        result = subprocess.run([sys.executable, '-B', '-m', 'bedrock_port', 'analyze-scripts',
                                 str(source or self.pack)], capture_output=True, text=True, encoding='utf-8')
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        report = json.loads(result.stdout)
        self.assertEqual(result.stdout, json.dumps(report, indent=2, sort_keys=True) + '\n')
        self.assertEqual(snapshot(), before)
        self.assertEqual((report['metrics']['patterns_recognized'], report['metrics']['mechanics_emitted'],
                          report['metrics']['behaviors_verified_in_game']), (0, 0, 0))
        return next(p for p in report['packs'] if p['uuid'] == self.uuid)

    def test_aliases_default_and_star_follow_the_original_binding(self):
        pack = self.analyze({
            'main.js': "import primary, { publicName as local } from './hub.js';\nexport { local as final };",
            'hub.js': "export { worker as default } from './leaf.js';\nexport * from './middle.js';",
            'middle.js': "import { n as value } from './leaf.js';\nexport { value as publicName };",
            'leaf.js': 'export const n = 7;\nexport function worker(value) { return value; }',
        })
        self.assertEqual((pack['import_closure_complete'], pack['loading_blocked'], pack['status'],
                          pack['independence_proven']), (True, False, 'closed', False))
        main = pack['scripts'][0]
        edge, = main['imports']
        self.assertEqual((edge['target'], edge['linkage'], edge['symbol_bindings']), ('hub.js', 'resolved-symbols', [
            {'requested': 'default', 'alias': 'primary', 'status': 'resolved',
             'origin': {'path': 'leaf.js', 'binding': 'worker'}},
            {'requested': 'publicName', 'alias': 'local', 'status': 'resolved',
             'origin': {'path': 'leaf.js', 'binding': 'n'}},
        ]))
        self.assertEqual(main['symbol_exports'], [{'name': 'final', 'status': 'resolved',
                                                   'origin': {'path': 'leaf.js', 'binding': 'n'}}])

    def test_namespace_and_convergent_stars_are_not_duplicate_origins(self):
        pack = self.analyze({
            'main.js': "import * as ns from './hub.js'; import { n, leaf } from './hub.js';",
            'hub.js': "export * from './left.js'; export * from './right.js'; export * as leaf from './leaf.js';",
            'left.js': "export * from './leaf.js';",
            'right.js': "export { n } from './leaf.js';",
            'leaf.js': 'export const n = 1;',
        })
        self.assertEqual((pack['import_closure_complete'], pack['loading_blocked']), (True, False))
        ns, names = pack['scripts'][0]['imports']
        self.assertEqual((ns['linkage'], ns['symbol_bindings']), ('resolved-symbols', [
            {'requested': '*', 'alias': 'ns', 'status': 'resolved', 'origin': {'path': 'hub.js', 'binding': '*'}},
        ]))
        self.assertEqual((names['linkage'], names['symbol_bindings']), ('resolved-symbols', [
            {'requested': 'n', 'alias': 'n', 'status': 'resolved', 'origin': {'path': 'leaf.js', 'binding': 'n'}},
            {'requested': 'leaf', 'alias': 'leaf', 'status': 'resolved', 'origin': {'path': 'leaf.js', 'binding': '*'}},
        ]))

    def test_cycle_with_a_known_origin_still_does_not_prove_evaluation(self):
        pack = self.analyze({
            'main.js': "import { n } from './hub.js';",
            'hub.js': "export * from './loop.js'; export const n = 1;",
            'loop.js': "export * from './hub.js';",
        })
        edge, = pack['scripts'][0]['imports']
        self.assertEqual((edge['linkage'], edge['symbol_bindings']), ('unproven-symbol-evaluation', [
            {'requested': 'n', 'alias': 'n', 'status': 'resolved', 'origin': {'path': 'hub.js', 'binding': 'n'}},
        ]))
        self.assertEqual((pack['import_closure_complete'], pack['loading_blocked']), (False, True))
        self.assertIn('import_cycle', {d['code'] for d in pack['graph']['diagnostics']})

    def test_missing_default_ambiguous_star_and_cycle(self):
        for name, hub, status in [
            ('absent', "export * from './leaf.js';", 'missing-export'),
            ('default', "export * from './leaf.js';", 'missing-export'),
            ('n', "export * from './leaf.js'; export * from './other.js';", 'ambiguous-export'),
            ('n', "export { n } from './loop.js';", 'cyclic-export'),
        ]:
            with self.subTest(status=status, name=name):
                pack = self.analyze({'main.js': f"import {{ {name} as local }} from './hub.js';", 'hub.js': hub,
                                     'leaf.js': 'export const n = 1; export default 2;', 'other.js': 'export const n = 2;',
                                     'loop.js': "export { n } from './hub.js';"})
                edge, = pack['scripts'][0]['imports']
                self.assertEqual((edge['linkage'], edge['symbol_bindings']), (status, [
                    {'requested': name, 'alias': 'local', 'status': status, 'origin': None},
                ]))
                self.assertEqual((pack['import_closure_complete'], pack['loading_blocked']), (False, True))
                row, = [r for r in pack['diagnostics'] if r['path'] == 'main.js' and r['code'] == status]
                self.assertEqual((row['line'], row['specifier']), (1, './hub.js'))

    def test_invalid_bindings_and_unproven_top_level_forms_fail_closed(self):
        for body, reason in [
            ('export const await = 1;', 'invalid-module-binding'),
            ('const n = 1; const n = 2; export { n };', 'duplicate-module-binding'),
            ("import { n } from './extra.js'; var n; export { n };", 'duplicate-module-binding'),
            ('const n = 1; { var n = 2; } export { n };', 'unproven-module-syntax'),
            ('if (flag) { var n = 1; } else { var n = 2; } export { n };', 'unproven-module-syntax'),
            ('export default 1; export default 2; export const n = 3;', 'duplicate-module-export'),
            ('export const n = 1; export { n };', 'duplicate-module-export'),
            ('export { n };', 'unresolved-local-export'),
        ]:
            with self.subTest(body=body):
                pack = self.analyze({'main.js': "import { n } from './leaf.js';", 'leaf.js': body,
                                     'extra.js': 'export const n = 3;'})
                edge, = pack['scripts'][0]['imports']
                self.assertEqual((edge['linkage'], edge['symbol_bindings'][0]['origin']), ('unverified-export', None))
                self.assertEqual((pack['import_closure_complete'], pack['loading_blocked']), (False, True))
                row, = [r for r in pack['diagnostics'] if r['path'] == 'leaf.js' and r['code'] == reason]
                self.assertEqual(row['line'], 1)
        pack = self.analyze({'main.js': "import { n as eval } from './leaf.js';", 'leaf.js': 'export const n = 1;'})
        self.assertTrue(pack['loading_blocked'])
        self.assertIn('invalid-module-binding', {r['code'] for r in pack['diagnostics']})

    def test_found_symbol_does_not_prove_transitive_or_local_evaluation(self):
        for leaf, extra in [
            ("import './extra.js'; export const n = 1;", 'sideEffect();'),
            ('export const n = sideEffect();', ''),
            ('export const n = later; const later = 1;', ''),
        ]:
            with self.subTest(leaf=leaf):
                pack = self.analyze({'main.js': "import { n } from './leaf.js';", 'leaf.js': leaf,
                                     'extra.js': extra})
                edge, = pack['scripts'][0]['imports']
                self.assertEqual((edge['linkage'], edge['symbol_bindings']), ('unproven-symbol-evaluation', [
                    {'requested': 'n', 'alias': 'n', 'status': 'resolved',
                     'origin': {'path': 'leaf.js', 'binding': 'n'}},
                ]))
                self.assertEqual((pack['import_closure_complete'], pack['loading_blocked']), (False, True))
                self.assertNotEqual(pack['graph']['status'], 'closed')

    def test_an_exact_module_in_a_different_pack_does_not_supply_a_symbol(self):
        other = self.root / 'other'
        self.manifest(other, '00000000-0000-4000-8000-000000000073')
        (other / 'main.js').write_text('export const n = 1;', encoding='utf-8')
        (other / 'leaf.js').write_text('export const n = 2;', encoding='utf-8')
        pack = self.analyze({'main.js': "import { n } from './leaf.js';"}, self.root)
        edge, = pack['scripts'][0]['imports']
        self.assertEqual((edge['status'], edge['target'], edge['symbol_bindings']), ('missing', None, [
            {'requested': 'n', 'alias': 'n', 'status': 'unverified-export', 'origin': None},
        ]))
        self.assertTrue(pack['loading_blocked'])
