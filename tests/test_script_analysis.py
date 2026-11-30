import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from dataclasses import asdict

from bedrock_port.script_analysis import analyze_pack_scripts, analyze_script
from bedrock_port.script_tokens import MAX_SOURCE_CHARS, MAX_TOKENS, scan_script


class ScriptTokensTests(unittest.TestCase):
    def test_spans_and_opaque_literals(self):
        source = ('// world.fake()\r\n/* ignored */ world.say("system.fake()");\r\n'
                  'const re = /[a/]+world.fake\\(\\)/i; const n = 8 / 2;\u2028'
                  'const t = `system.fake()`;')
        scanned = scan_script(source)
        self.assertTrue(scanned.complete)
        self.assertEqual(scanned.diagnostics, ())
        self.assertEqual([(t.kind, t.text) for t in scanned.tokens if t.text == 'world'],
                         [('identifier', 'world')])
        first = scanned.tokens[0]
        self.assertEqual((first.span.line, first.span.column), (2, 15))
        self.assertEqual(source[first.span.start:first.span.end], first.text)
        self.assertEqual([t.text for t in scanned.tokens if t.kind == 'regex'],
                         [r'/[a/]+world.fake\(\)/i'])
        self.assertEqual([t.text for t in scanned.tokens if t.kind == 'template'],
                         ['`system.fake()`'])
        exported = scan_script('export default /world.fake()/;')
        self.assertTrue(exported.complete)
        self.assertEqual([(t.kind, t.text) for t in exported.tokens], [
            ('identifier', 'export'), ('identifier', 'default'),
            ('regex', '/world.fake()/'), ('punctuation', ';'),
        ])
        self.assertIn('/', [t.text for t in scanned.tokens if t.kind == 'punctuation'])
        self.assertEqual(next(t.span.line for t in scanned.tokens if t.text == 't'), 4)

    def test_ambiguous_or_unhandled_source_is_not_resynchronized(self):
        cases = {
            'if (ready) /world.fake()/; world.say();': 'ambiguous-slash',
            '`outer ${`inner ${world.fake()}`} tail; world.say();': 'unterminated-template',
            '/* world.fake()': 'unterminated-comment',
            '"world.fake()\nworld.say();': 'unterminated-string',
            'const re = /[world.fake()/; world.say();': 'unterminated-regex',
            'world(]; world.say();': 'delimiter-mismatch',
            'world(1': 'unclosed-delimiter',
            r'const \u0077orld = mock; world.say();': 'unsupported-character',
            '<!-- world.say();': 'unsupported-html-comment',
        }
        for source, code in cases.items():
            with self.subTest(code=code):
                scanned = scan_script(source)
                self.assertFalse(scanned.complete)
                self.assertEqual([d.code for d in scanned.diagnostics], [code])
                self.assertTrue(scanned.diagnostics[0].message)
                self.assertNotIn('say', [t.text for t in scanned.tokens])

    def test_resource_limits_are_explicit(self):
        oversized = scan_script(' ' * MAX_SOURCE_CHARS + ';')
        self.assertEqual(oversized.tokens, ())
        self.assertEqual(oversized.diagnostics[0].code, 'source-limit')
        crowded = scan_script(';' * (MAX_TOKENS + 1))
        self.assertEqual(len(crowded.tokens), MAX_TOKENS)
        self.assertEqual(crowded.diagnostics[0].code, 'token-limit')
        nested = scan_script('(' * 300 + ')' * 300)
        self.assertEqual(nested.diagnostics[0].code, 'nesting-limit')


class ScriptAnalysisTests(unittest.TestCase):
    def test_alias_members_events_and_literal_candidates(self):
        script = analyze_script('scripts/main.js', '''
import { world as w, system as clock } from "@minecraft/server";
import * as mc from '@minecraft/server';
import { world as foreign } from 'other';
w.afterEvents.entityDie.subscribe(onDeath);
mc.world.beforeEvents.playerBreakBlock.subscribe((ev) => ev.cancel = true);
clock.runInterval(() => w.getDimension('overworld').spawnEntity('example:mob'), 20);
w.afterEvents.entityDie.unsubscribe(onDeath);
foreign.getDimension('example:not_a_proven_dependency');
unknown.world.afterEvents.fake.subscribe(onDeath);
const bank = "w.afterEvents.fake.subscribe(onDeath)";
''')
        self.assertTrue(script.scan.complete)
        self.assertEqual([(m.specifier, m.status) for m in script.modules],
                         [('@minecraft/server', 'bedrock'), ('@minecraft/server', 'bedrock'),
                          ('other', 'external')])
        self.assertEqual([(e.phase, e.event, e.operation, e.handler, e.confidence) for e in script.events], [
            ('afterEvents', 'entityDie', 'subscribe', 'onDeath', 'direct-pattern'),
            ('beforeEvents', 'playerBreakBlock', 'subscribe', 'inline', 'direct-pattern'),
            ('afterEvents', 'entityDie', 'unsubscribe', 'onDeath', 'direct-pattern'),
        ])
        self.assertEqual([(c.root, c.members) for c in script.calls], [
            ('world', ('afterEvents', 'entityDie', 'subscribe')),
            ('world', ('beforeEvents', 'playerBreakBlock', 'subscribe')),
            ('system', ('runInterval',)), ('world', ('getDimension',)),
            ('world', ('afterEvents', 'entityDie', 'unsubscribe')),
        ])
        self.assertEqual([(r.value, r.confidence) for r in script.references],
                         [('example:mob', 'candidate'), ('example:not_a_proven_dependency', 'candidate')])
        self.assertIn('external-module', [d.code for d in script.diagnostics])
        self.assertFalse(script.independence_proven)
        self.assertEqual(json.loads(json.dumps(asdict(script)))['path'], 'scripts/main.js')

    def test_shadowing_escaped_names_and_indirect_members_stay_uncertain(self):
        script = analyze_script('main.js', r'''
import { world as w, system } from '@minecraft/server';
function f({ w }) { w.say('example:shadow'); }
w.say('example:literal'); w['afterEvents']; system?.run(f);
const escaped = 'example:\u0061';
w.afterEvents.entityDie.subscribe(selectHandler());
''')
        self.assertEqual([(c.members, c.confidence) for c in script.calls], [
            (('say',), 'candidate'), (('say',), 'candidate'),
            (('afterEvents', 'entityDie', 'subscribe'), 'candidate'),
        ])
        self.assertIsNone(script.events[0].handler)
        scope = next(d for d in script.diagnostics if d.code == 'binding-uncertain')
        self.assertEqual((scope.span.line, scope.span.column), (3, 14))
        self.assertEqual({d.code for d in script.diagnostics},
                         {'binding-uncertain', 'indirect-api', 'escaped-literal', 'handler-uncertain'})
        self.assertNotIn('example:a', [r.value for r in script.references])

    def test_partial_source_never_gets_direct_pattern_confidence(self):
        script = analyze_script('main.js', "import { system } from '@minecraft/server'; system.run(f); `a${b];")
        self.assertFalse(script.scan.complete)
        self.assertEqual([c.confidence for c in script.calls], ['candidate'])
        self.assertEqual([d.code for d in script.diagnostics], ['delimiter-mismatch'])
        self.assertFalse(script.independence_proven)

    def test_large_module_is_inventoried_within_pack_budgets(self):
        source = b'/*' + b' ' * (300 * 1024) + b'*/' + b'x;' * 9000 + b"import './next.js';"
        files = {'main.js': source, 'next.js': b''}
        graph = analyze_pack_scripts(files, ['main.js'])
        self.assertEqual(graph.diagnostics, ())
        self.assertEqual([(s.path, s.scan.complete) for s in graph.scripts], [('main.js', True), ('next.js', True)])
        self.assertEqual([(m.status, m.target) for m in graph.scripts[0].modules], [('resolved', 'next.js')])
        self.assertFalse(graph.independence_proven)

    def test_public_report_inventories_template_code_but_does_not_prove_it(self):
        with TemporaryDirectory() as scratch:
            root = Path(scratch)
            files = {
                'manifest.json': json.dumps({
                    'format_version': 2,
                    'header': {'name': 'Template test', 'uuid': '10000000-0000-4000-8000-000000000001', 'version': [1, 0, 0]},
                    'modules': [{'type': 'script', 'language': 'javascript', 'entry': 'main.js'}],
                    'dependencies': [{'module_name': '@minecraft/server', 'version': '2.0.0'}],
                }).encode(),
                'main.js': (b"import { world } from '@minecraft/server';\r\n"
                            b"const text = `world.fake() ${`nested ${import('./lazy.js')}`}\r\n"
                            b"${ready && world.afterEvents.entityDie.subscribe(handler)}\r\n"
                            b"${registry.registerCustomComponent('demo:possible', {})}`;\r\n"),
            }
            for name, raw in files.items():
                (root / name).write_bytes(raw)
            result = subprocess.run([sys.executable, '-B', '-m', 'bedrock_port', 'analyze-scripts', root],
                                    capture_output=True, text=True, encoding='utf-8')
            self.assertEqual({p.name: p.read_bytes() for p in root.iterdir()}, files)
            self.assertEqual((result.returncode, result.stderr), (0, ''))
            report = json.loads(result.stdout)
            self.assertEqual(result.stdout, json.dumps(report, indent=2, sort_keys=True) + '\n')
            pack, = report['packs']
            script, = pack['scripts']
            self.assertEqual((script['complete'], script['status']), (True, 'unknown'))
            self.assertFalse(pack['independence_proven'])
            self.assertFalse(pack['import_closure_complete'])
            self.assertEqual([(m['kind'], m['specifier'], m['status'], m['span']['line']) for m in script['imports']], [
                ('import', '@minecraft/server', 'bedrock', 1), ('dynamic-import', './lazy.js', 'dynamic', 2),
            ])
            self.assertEqual([(e['event'], e['handler'], e['span']['line']) for e in script['events']], [
                ('entityDie', 'handler', 3),
            ])
            self.assertEqual([(a['component'], a['confidence'], a['span']['line']) for a in script['registration_attempts']], [
                ('demo:possible', 'candidate', 4),
            ])
            self.assertEqual(pack['patterns'], [])

    def test_static_graph_only_visits_exact_in_pack_members(self):
        files = {
            'scripts/main.js': b'''import './a.js';
export { use } from './a.js';
import './missing';
import '../../outside.js';
import './a.js/.';
import('./on-demand.js');
import(dynamicName);
const x = { import(target) {} }; x.import('not-an-import');
''',
            'scripts/a.js': b"export * from '../util.js'; import './main.js';",
            'util.js': b"export * as nested from './leaf.js';",
            'leaf.js': b'',
            'outside.js': b'throw new Error("must not be followed");',
            'scripts/on-demand.js': b'',
            'scripts/missing.js': b'',
        }
        before = files.copy()
        graph = analyze_pack_scripts(files, ['scripts/main.js', 'scripts/main.js'])
        self.assertEqual(files, before)
        self.assertEqual([s.path for s in graph.scripts],
                         ['scripts/main.js', 'scripts/a.js', 'util.js', 'leaf.js'])
        self.assertEqual([(m.kind, m.specifier, m.status, m.target) for m in graph.scripts[0].modules], [
            ('import', './a.js', 'resolved', 'scripts/a.js'),
            ('export', './a.js', 'resolved', 'scripts/a.js'),
            ('import', './missing', 'missing', None),
            ('import', '../../outside.js', 'unsafe', None),
            ('import', './a.js/.', 'unsafe', None),
            ('dynamic-import', './on-demand.js', 'dynamic', None),
            ('dynamic-import', None, 'dynamic', None),
        ])
        self.assertEqual([d.code for d in graph.scripts[0].diagnostics],
                         ['missing-module', 'unsafe-module', 'unsafe-module', 'dynamic-import', 'dynamic-import'])
        self.assertFalse(graph.independence_proven)

    def test_dynamic_import_followed_by_block_is_still_reported(self):
        script = analyze_script('main.js', "import('./lazy.js')\n{}")
        self.assertEqual([(m.specifier, m.status) for m in script.modules], [('./lazy.js', 'dynamic')])
        self.assertEqual([d.code for d in script.diagnostics], ['dynamic-import'])

    def test_pack_rejects_unsafe_missing_and_non_utf8_entries(self):
        files = {'../outside.js': b'', 'bad.js': b'\xff', 'huge.js': b' ' * (MAX_SOURCE_CHARS + 1)}
        graph = analyze_pack_scripts(files, ['../outside.js', 'missing.js', 'bad.js', 'huge.js'])
        self.assertEqual(graph.scripts, ())
        self.assertEqual([(d.path, d.code) for d in graph.diagnostics], [
            ('../outside.js', 'unsafe-entry'), ('missing.js', 'missing-entry'),
            ('bad.js', 'invalid-utf8'), ('huge.js', 'source-limit'),
        ])

    def test_member_access_is_not_a_call(self):
        script = analyze_script('main.js', "import * as mc from '@minecraft/server'; const signal = mc.world.afterEvents.entitySpawn;")
        self.assertEqual([(use.root, use.members, use.confidence) for use in script.member_accesses],
                         [('world', ('afterEvents', 'entitySpawn'), 'direct-pattern')])
        self.assertEqual((script.calls, script.events, script.diagnostics), ((), (), ()))

    def test_pack_aggregate_budgets_are_reported(self):
        # Keep each member below its individual limit, so only the graph budget fires.
        for limit, raw in [('pack-source-limit', b' ' * (MAX_SOURCE_CHARS // 2)),
                           ('pack-token-limit', b';' * (MAX_TOKENS // 2))]:
            with self.subTest(limit=limit):
                files = {f'm{i}.js': raw for i in range(9)}
                graph = analyze_pack_scripts(files, files)
                self.assertGreater(len(graph.scripts), 1)
                self.assertLess(len(graph.scripts), len(files))
                self.assertEqual([d.code for d in graph.diagnostics], [limit])
                self.assertEqual(graph.diagnostics[0].path, f'm{len(graph.scripts)}.js')

    def test_pack_module_budget_is_reported(self):
        files = {f'm{i}.js': b'' for i in range(300)}
        graph = analyze_pack_scripts(files, files)
        self.assertGreater(len(graph.scripts), 1)
        self.assertLess(len(graph.scripts), len(files))
        self.assertEqual([d.code for d in graph.diagnostics], ['module-limit'])
