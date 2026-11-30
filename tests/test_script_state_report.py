"""Public analyze-scripts state evidence without a generation eligibility claim."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tests.test_script_native import COMPONENT, ITEM, SCRIPT, orchard_fixture


WRITER = '''import { world, system as clock } from '@minecraft/server';
world.afterEvents.entityDie.subscribe(event => {
    const actor = event.deadEntity;
    if (actor.hasTag('orchard_ready')) {
        clock.runTimeout(() => actor.addTag('orchard_ready'), 4);
    }
});
'''


class ScriptStateReportTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.pack = orchard_fixture(self.root / 'orchard')

    def put(self, path, source):
        (self.pack / path).write_bytes(source.encode('utf-8'))

    def cli(self, *args):
        def snapshot():
            return {p.relative_to(self.root): p.read_bytes() if p.is_file() else None for p in self.root.rglob('*')}

        before = snapshot()
        result = subprocess.run([sys.executable, '-B', '-m', 'bedrock_port', *map(str, args)],
                                capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(snapshot(), before)
        return result.returncode, result.stdout, result.stderr

    def analyze(self, path=None):
        code, stdout, stderr = self.cli('analyze-scripts', path or self.pack)
        self.assertEqual((code, stderr), (0, ''))
        report = json.loads(stdout)
        self.assertEqual(stdout, json.dumps(report, indent=2, sort_keys=True) + '\n')
        return report

    def test_exact_transitive_state_context_and_aggregate_candidates_not_eligibility(self):
        source = 'scripts/writer.js'
        self.put('scripts/index.js', "import './wafer.js';\nimport './bridge.js';\n")
        self.put('scripts/bridge.js', "import './writer.js';\n")
        self.put(source, WRITER)
        self.put('scripts/unreached.js', "actor.removeTag('orchard_ready');\n")
        report = self.analyze()
        pack, = report['packs']
        flow = pack.get('state_flow')
        self.assertIsNotNone(flow)
        self.assertIs(flow['execution_proven'], False)
        self.assertEqual((flow['diagnostics'], flow['wrapper_keys']), ([], []))
        consumer, condition, timer = flow['sites']
        self.assertEqual([(s['path'], s['span']['line'], s['span']['column'], s['method'], s['confidence'])
                          for s in flow['sites']], [(SCRIPT, 6, 35, 'hasTag', 'untyped-call'),
                          (source, 4, 9, 'hasTag', 'untyped-call'), (source, 5, 32, 'addTag', 'untyped-call')])
        self.assertEqual((consumer['receiver']['scope'], consumer['receiver']['origin_span']['line']),
                         ('entity-source-candidate', 5))
        self.assertEqual([(row['kind'], row['name'], row['span']['line'], row['span']['column'])
                          for row in consumer['context']], [('event', 'system.beforeEvents.startup.subscribe', 2, 1),
                          ('handler', 'onConsume', 4, 9), ('condition', 'if', 6, 13)])
        self.assertEqual([(row['kind'], row['name'], row['span']['line'], row['span']['column'])
                          for row in condition['context']], [('event', 'world.afterEvents.entityDie.subscribe', 2, 1),
                          ('condition', 'if', 4, 5)])
        self.assertEqual([(row['kind'], row['name'], row['span']['line'], row['span']['column'])
                          for row in timer['context']], [('event', 'world.afterEvents.entityDie.subscribe', 2, 1),
                          ('branch', 'if', 4, 5), ('scheduler', 'system.runTimeout', 5, 9)])
        scheduler = timer['context'][-1]['span']
        self.assertEqual(WRITER[scheduler['start']:scheduler['end']], "clock.runTimeout(() => actor.addTag('orchard_ready'), 4)")
        self.assertEqual(flow['keys'], [dict(kind='tag', key='orchard_ready', reads=[0, 1], writes=[2], removals=[], derivations=[])])
        self.assertEqual(report['state_flow_metrics'], {'candidate_sites': 3, 'key_groups': 1, 'wrapper_key_groups': 0})
        pattern, = pack['patterns']
        self.assertEqual((pattern['generation_status'], pattern['selectors']), ('blocked', []))
        self.assertEqual((report['metrics']['registrations_selected'], report['metrics']['behaviors_verified_in_game']), (0, 0))
        for flags in ((), ('--partial',)):
            self.assertEqual(self.cli('generate-mechanic', self.pack, self.root / 'output', '--item', ITEM,
                                      '--component', COMPONENT, *flags),
                             (1, '', f'error: no unambiguous supported binding of {COMPONENT} to {ITEM}\n'))

    def test_only_script_packs_report_state_flow_and_scan_gaps_are_not_added_to_main_diagnostics(self):
        resource = self.root / 'declarative'
        resource.mkdir()
        (resource / 'manifest.json').write_text(json.dumps({
            'format_version': 2, 'header': {'name': 'Declarative', 'uuid': 'ab0b7c9e-d0e0-4c25-9c98-44f8babef2ac',
                                            'version': [1, 0, 0]}, 'modules': [{'type': 'resources'}],
        }), encoding='utf-8')
        self.put('scripts/index.js', "import './wafer.js';\nimport './missing.js';\n")
        report = self.analyze(self.root)
        scripted, = [p for p in report['packs'] if p['name'] == 'Orchard Lab']
        declarative, = [p for p in report['packs'] if p['name'] == 'Declarative']
        self.assertNotIn('state_flow', declarative)
        gap, = scripted['state_flow']['diagnostics']
        self.assertEqual((gap['path'], gap['code'], gap['span']['line']), ('scripts/index.js', 'missing-module', 2))
        main_gap, = [d for d in scripted['diagnostics'] if d['code'] == 'missing-module']
        self.assertEqual((main_gap['path'], main_gap['line']), ('scripts/index.js', 2))
        self.assertTrue(scripted['loading_blocked'])
        self.assertEqual(report['state_flow_metrics'], {'candidate_sites': 1, 'key_groups': 1, 'wrapper_key_groups': 0})
        self.assertEqual(self.analyze(resource)['state_flow_metrics'], {'candidate_sites': 0, 'key_groups': 0, 'wrapper_key_groups': 0})
