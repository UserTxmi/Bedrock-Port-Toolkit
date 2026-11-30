import json
import unittest
from unittest.mock import patch

from bedrock_port.script_analysis import analyze_pack_scripts
from bedrock_port.script_state import analyze_state_flow


def inventory(source, **siblings):
    files = {'entry.js': source.encode(), **siblings}
    return analyze_state_flow(analyze_pack_scripts(files, ('entry.js',)))


class StateFlowTests(unittest.TestCase):
    def test_only_call_syntax_not_coincident_text_or_method_definitions(self):
        report = inventory(r'''
            // actor.addTag('red');
            const text = "actor.addTag('red')";
            const template = `actor.addTag('red')`;
            const pattern = /actor\.addTag\('red'\)/;
            const fake = { addTag(name) {}, hasTag(name) {} };
            function arrayIsNotAMember() { return ['addTag']('red'); }
            const method = actor.addTag;
            const value = `state: ${actor.hasTag('live')}`;
            const other = fake.hasTag('red');
        ''')
        self.assertEqual([(s['method'], s['key'], s['confidence']) for s in report['sites']], [
            ('hasTag', 'live', 'untyped-call'), ('hasTag', 'red', 'untyped-call'),
        ])
        self.assertFalse(report['execution_proven'])
        self.assertEqual([g['writes'] for g in report['keys']], [[], []])

    def test_event_scheduler_branches_and_source_order_are_not_execution(self):
        report = inventory('''
            import { world as w, system as clock } from '@minecraft/server';
            w.beforeEvents.playerInteractWithEntity.subscribe(({target}) => {
                if (ok) { clock.run(() => { target.addTag('ready'); }); }
                else { clock.runTimeout(() => target.removeTag('ready'), target.hasTag('delay')); }
                target.hasTag('ready');
            });
            function later(target) { target.addTag('ready'); }
        ''')
        write, remove, delay, read, later = report['sites']
        self.assertEqual([s['operation'] for s in report['sites']], ['write', 'remove', 'read', 'read', 'write'])
        self.assertEqual([(x['kind'], x['name']) for x in write['context']], [
            ('event', 'world.beforeEvents.playerInteractWithEntity.subscribe'), ('branch', 'if'),
            ('scheduler', 'system.run'),
        ])
        self.assertEqual([(x['kind'], x['name']) for x in remove['context']][-2:], [
            ('branch', 'else'), ('scheduler', 'system.runTimeout'),
        ])
        self.assertEqual([x['kind'] for x in read['context']], ['event'])
        self.assertEqual(later['context'], [])
        self.assertEqual([x['kind'] for x in delay['context']], ['event', 'branch'])
        self.assertEqual(report['keys'], [
            dict(kind='tag', key='ready', reads=[3], writes=[0, 4], removals=[1], derivations=[]),
            dict(kind='tag', key='delay', reads=[2], writes=[], removals=[], derivations=[]),
        ])
        self.assertFalse(report['execution_proven'])
        self.assertLess(write['span']['start'], read['span']['start'])

    def test_kind_and_indirect_arguments_do_not_merge_with_real_property_keys(self):
        report = inventory('''
            import { world as w } from '@minecraft/server';
            w.setDynamicProperty('shared', true);
            library.setDynamicProperty('shared', entity, true, 0);
            entity.hasTag('shared');
            entity.getDynamicProperty('shared');
            entity.setDynamicProperty('shared');
            block.permutation.getState('shared');
            block.setPermutation(block.permutation.withState('shared', 'tip'));
            entity.triggerEvent('shared');
            entity.runCommand('tag @s add shared');
            library.getDynamicProperty('shared', entity, 0);
            other.getDynamicProperty('shared', entity, 0);
        ''')
        self.assertEqual({g['kind']: (g['reads'], g['writes'], g['removals']) for g in report['keys']}, {
            'dynamic-property': ([3], [0], [4]), 'tag': ([2], [], []),
            'block-state': ([5], [], []), 'entity-event': ([], [7], []),
        })
        self.assertEqual(report['sites'][0]['receiver']['scope'], 'world')
        self.assertEqual(report['sites'][3]['receiver']['scope'], 'unknown')
        self.assertEqual(report['sites'][1]['confidence'], 'wrapper-candidate')
        self.assertEqual(report['wrapper_keys'], [
            dict(path='entry.js', receiver=['library'], key='shared', reads=[9], writes=[1]),
            dict(path='entry.js', receiver=['other'], key='shared', reads=[10], writes=[]),
        ])
        self.assertEqual(report['sites'][1]['key'], 'shared')
        self.assertEqual(report['sites'][6]['operation'], 'derive')
        self.assertEqual(report['keys'][2]['derivations'], [6])
        self.assertIsNotNone(report['sites'][6]['application_span'])
        self.assertEqual(report['sites'][8]['confidence'], 'indirect')
        self.assertIsNone(report['sites'][8]['key'])

    def test_key_aliases_unknown_names_and_consume_provenance(self):
        report = inventory('''
            const KEY = 'marker';
            const part = { onConsume(ev) {
                const eater = ev.source;
                if (!eater.hasTag(KEY)) return;
                eater?.addTag('deferred');
                eater['removeTag']('deferred');
                eater.hasTag(prefix + UNKNOWN);
            }};
            const OTHER = 'shadowed';
            function helper(OTHER) { obj.hasTag(OTHER); }
            obj.hasTag(LATE);
            const LATE = 'later';
        ''')
        read, optional, computed, expression, shadowed, late = report['sites']
        self.assertEqual(read['key'], 'marker')
        self.assertEqual(read['key_origin']['line'], 2)
        self.assertEqual(read['receiver']['members'], ['eater'])
        self.assertEqual(read['receiver']['origin_span']['line'], 4)
        self.assertEqual(read['receiver']['scope'], 'entity-source-candidate')
        self.assertEqual([(c['kind'], c['name']) for c in read['context']], [('handler', 'onConsume'), ('condition', 'if')])
        self.assertEqual([s['confidence'] for s in (optional, computed)], ['indirect', 'indirect'])
        self.assertEqual([s['key'] for s in (expression, shadowed, late)], [None, None, None])
        self.assertEqual([g['key'] for g in report['keys']], ['marker'])

    def test_paths_scan_diagnostics_cross_file_and_site_budget(self):
        report = inventory("import './writer.js'; import './missing.js'; a.hasTag('x');",
                           **{'writer.js': b"a.addTag('x'); /*"})
        self.assertEqual([s['path'] for s in report['sites']], ['entry.js', 'writer.js'])
        self.assertEqual(report['sites'][1]['confidence'], 'incomplete-scan')
        self.assertEqual(report['keys'][0]['writes'], [])
        self.assertEqual({d['code'] for d in report['diagnostics']}, {'missing-module', 'unterminated-comment'})
        with patch('bedrock_port.script_state.MAX_STATE_SITES', 1):
            limited = inventory("a.hasTag('x'); a.addTag('x'); a.removeTag('x');")
        self.assertEqual(len(limited['sites']), 1)
        self.assertEqual(limited['diagnostics'][0]['code'], 'state-site-limit')
        self.assertEqual(limited['diagnostics'][0]['span']['column'], 16)
        self.assertEqual(json.loads(json.dumps(limited)), limited)

    def test_existing_pack_inventory_and_scanner_bounds_are_unchanged(self):
        analysis = analyze_pack_scripts({'entry.js': b"import './writer.js'; a.hasTag('x');",
                                         'writer.js': b"a.addTag('x');"}, ['entry.js'])
        before = tuple((s.path, s.scan.complete, s.modules) for s in analysis.scripts)
        report = analyze_state_flow(analysis)
        self.assertEqual(report['keys'], [dict(kind='tag', key='x', reads=[0], writes=[1], removals=[], derivations=[])])
        self.assertEqual(tuple((s.path, s.scan.complete, s.modules) for s in analysis.scripts), before)
        self.assertEqual(analysis.scripts[0].modules[0].target, 'writer.js')
        with patch('bedrock_port.script_analysis.MAX_SOURCE_CHARS', 4):
            limited = inventory("a.hasTag('x');")
        self.assertEqual(limited['sites'], [])
        self.assertEqual(limited['diagnostics'][0]['code'], 'source-limit')
        invalid = inventory("import './bad.js';", **{'bad.js': b'\xff'})
        self.assertEqual(invalid['sites'], [])
        self.assertEqual([(d['path'], d['code']) for d in invalid['diagnostics']], [('bad.js', 'invalid-utf8')])
        self.assertEqual(analyze_state_flow(analyze_pack_scripts({}, []))['sites'], [])


if __name__ == '__main__':
    unittest.main()
