import json
import unittest

from bedrock_port.script_patterns import recognize_script


IMPORT = 'import { system } from "@minecraft/server";'
START = 'system.beforeEvents.startup.subscribe(({ itemComponentRegistry }) => {'
END = '});'
REGISTRATION = '''itemComponentRegistry.registerCustomComponent('demo:meal', {
    onConsume(ev) {
        const eater = ev.source;
        if (!eater?.isValid) return;
        if (!eater.hasTag('demo:ready')) return;
        eater.addEffect('minecraft:slowness', 7 * 20, { amplifier: 0 });
    },
});'''
SOURCE = '\n'.join((IMPORT, START, REGISTRATION, END))


class ScriptPatternTests(unittest.TestCase):
    def recognize(self, source):
        result = recognize_script('scripts/meal.js', source)
        self.assertEqual(json.loads(json.dumps(result)), result)
        self.assertEqual(result['path'], 'scripts/meal.js')
        return result

    def test_closed_module_records_normalized_behavior_and_dependency_evidence(self):
        result = self.recognize('// trivia\r\n' + SOURCE)
        self.assertTrue(result['closed'])
        self.assertEqual(result['diagnostics'], [])
        pattern, = result['patterns']
        self.assertEqual(pattern['status'], 'module-closed')
        self.assertEqual(pattern['trigger'], 'item_finished_consuming')
        self.assertEqual(pattern['component_id'], 'demo:meal')
        self.assertEqual(pattern['guards'], [
            {'op': 'source_valid'}, {'op': 'source_has_tag', 'tag': 'demo:ready'},
        ])
        self.assertEqual(pattern['action'], {
            'op': 'source_add_status_effect', 'effect': 'minecraft:slowness',
            'duration_ticks': 140, 'amplifier': 0, 'show_particles': None,
        })
        self.assertEqual(pattern['dependencies'], [
            {'kind': 'registration', 'id': 'demo:meal', 'status': 'proven'},
            {'kind': 'item_binding', 'id': 'demo:meal', 'status': 'unresolved'},
            {'kind': 'effect', 'id': 'minecraft:slowness', 'status': 'proven'},
            {'kind': 'tag', 'id': 'demo:ready', 'status': 'unresolved'},
        ])
        for label, expected in [('registration', REGISTRATION), ('handler', 'onConsume(ev)'),
                                ('action', "eater.addEffect('minecraft:slowness', 7 * 20, { amplifier: 0 });")]:
            span = pattern['spans'][label]
            snippet = ('// trivia\r\n' + SOURCE)[span['start']:span['end']]
            self.assertTrue(snippet.startswith(expected), (label, snippet))
        self.assertEqual(pattern['spans']['registration']['line'], 4)

    def test_order_and_validity_only_are_preserved_but_import_closure_is_unproven(self):
        other = REGISTRATION.replace('demo:meal', 'demo:first').replace(
            "        if (!eater.hasTag('demo:ready')) return;\n", '')
        source = '\n'.join((IMPORT, START, other, REGISTRATION, END))
        for prefix, closed, status, codes in [
            ('', True, 'module-closed', []),
            ("import './unexamined.js';\n", False, 'local-partial', ['unresolved-import']),
        ]:
            with self.subTest(closed=closed):
                result = self.recognize(prefix + source)
                self.assertEqual(result['closed'], closed)
                self.assertEqual([d['code'] for d in result['diagnostics']], codes)
                self.assertEqual([(p['component_id'], p['status'], p['guards']) for p in result['patterns']], [
                    ('demo:first', status, [{'op': 'source_valid'}]),
                    ('demo:meal', status, [{'op': 'source_valid'}, {'op': 'source_has_tag', 'tag': 'demo:ready'}]),
                ])

    def test_startup_payload_and_positive_guard_forms_keep_the_same_receiver(self):
        source = SOURCE.replace('({ itemComponentRegistry })', 'startup').replace(
            'itemComponentRegistry.register', 'startup.itemComponentRegistry.register')
        for condition, guards in [
            ('eater?.isValid', [{'op': 'source_valid'}]),
            ("eater?.isValid && eater.hasTag('demo:ready')",
             [{'op': 'source_valid'}, {'op': 'source_has_tag', 'tag': 'demo:ready'}]),
        ]:
            with self.subTest(condition=condition):
                block = source.replace("if (!eater?.isValid) return;\n        if (!eater.hasTag('demo:ready')) return;",
                                       f'if ({condition}) {{')
                block = block.replace("{ amplifier: 0 });\n    },", "{ amplifier: 0 });\n        }\n    },")
                result = self.recognize(block)
                self.assertTrue(result['closed'])
                self.assertEqual(result['diagnostics'], [])
                pattern, = result['patterns']
                self.assertEqual(pattern['guards'], guards)
                self.assertEqual(pattern['action']['op'], 'source_add_status_effect')

    def test_early_return_guards_allow_only_the_same_single_return_in_braces(self):
        valid = 'if (!eater?.isValid) return;'
        tag = "if (!eater.hasTag('demo:ready')) return;"
        baseline = self.recognize(SOURCE)['patterns'][0]
        for braced_valid, braced_tag in ((True, False), (False, True), (True, True)):
            source = SOURCE
            for guard, braced in ((valid, braced_valid), (tag, braced_tag)):
                if braced:
                    source = source.replace(guard, guard.replace('return;', '{ return; }'))
            with self.subTest(valid=braced_valid, tag=braced_tag):
                match = self.recognize(source)
                self.assertTrue(match['closed'])
                pattern, = match['patterns']
                self.assertEqual({k: v for k, v in pattern.items() if k != 'spans'},
                                 {k: v for k, v in baseline.items() if k != 'spans'})
                a = pattern['spans']['action']
                self.assertTrue(source[a['start']:a['end']].startswith('eater.addEffect('))
        for guard in (valid, tag):
            for body in ('{}', '{ return 1; }', '{ inspect(); return; }',
                         '{ return; inspect(); }', '{ if (ready) return; }',
                         '{ return; } else {}', '{ return }'):
                with self.subTest(guard=guard, body=body):
                    changed = SOURCE.replace(guard, guard.replace('return;', body))
                    match = self.recognize(changed)
                    self.assertFalse(match['closed'])
                    self.assertEqual(match['patterns'], [])

    def test_unproven_shapes_never_yield_a_candidate(self):
        cases = {
            'foreign import': SOURCE.replace('@minecraft/server', 'demo-package'),
            'indirect API': SOURCE.replace('system.beforeEvents', 'system["beforeEvents"]'),
            'nested registrar': IMPORT + '\nif (ready) {' + SOURCE[len(IMPORT):] + '}',
            'duplicate registration': '\n'.join((IMPORT, START, REGISTRATION, REGISTRATION, END)),
            'delayed registration': SOURCE.replace('itemComponentRegistry.register', 'system.run(() => itemComponentRegistry.register').replace('});\n});', '}));\n});'),
            'untrusted startup payload': SOURCE.replace('({ itemComponentRegistry })', '(ignored)'),
            'untrusted handler source': SOURCE.replace('ev.source', 'ev.itemStack'),
            'shadowed source': SOURCE.replace('const eater', 'const ev'),
            'second callback': SOURCE.replace('onConsume(ev)', 'onUse() {}, onConsume(ev)'),
            'unknown argument': SOURCE.replace('onConsume(ev)', 'onConsume(ev, options)').replace('amplifier: 0', 'amplifier: options.amplifier'),
            'wrong validity': SOURCE.replace('eater?.isValid', 'eater?.isValid()'),
            'indirect guard': SOURCE.replace("eater.hasTag('demo:ready')", 'ready(eater)'),
            'returns when tagged': SOURCE.replace('if (!eater.hasTag', 'if (eater.hasTag'),
            'tag guard before validity': SOURCE.replace("if (!eater?.isValid) return;\n        if (!eater.hasTag('demo:ready')) return;",
                                                        "if (!eater.hasTag('demo:ready')) return;\n        if (!eater?.isValid) return;"),
            'hidden ASI after return': SOURCE.replace('return;', 'return\nready;'),
            'reserved source': SOURCE.replace('eater', 'yield'),
            'second startup': SOURCE + '\n' + START + REGISTRATION + END,
            'line break before arrow': SOURCE.replace('=>', '/*\u2028*/ =>'),
            'out-of-range amplifier': SOURCE.replace('amplifier: 0', 'amplifier: 256'),
            'unverified particles': SOURCE.replace('amplifier: 0', 'amplifier: 0, showParticles: true'),
            'zero duration': SOURCE.replace('7 * 20', '0'),
            'bedrock-only effect': SOURCE.replace('minecraft:slowness', 'minecraft:fatal_poison'),
            'escaped tag': SOURCE.replace('demo:ready', r'demo:\u0072eady'),
            'unverified tag': SOURCE.replace("'demo:ready'", 'tag'),
            'unverified option': SOURCE.replace('amplifier: 0', 'amplifier: 0, unknown: false'),
            'duplicate option': SOURCE.replace('amplifier: 0', 'amplifier: 0, amplifier: 1'),
            'unverified effect': SOURCE.replace('minecraft:slowness', 'minecraft:imaginary'),
            'unverified duration': SOURCE.replace('7 * 20', '7 * multiplier'),
            'duration overflow': SOURCE.replace('7 * 20', '2000000000 * 20'),
            'hidden ordering': SOURCE.replace('eater.addEffect', 'eater.removeEffect("minecraft:slowness"); eater.addEffect'),
            'unexpected continuation': SOURCE + '\nother();',
            'opaque literal': 'const payload = `'+ SOURCE +'`;',
            'broken lexing': SOURCE + '/*',
            'invalid utf8': b'\xff',
        }
        for name, source in cases.items():
            with self.subTest(name=name):
                result = self.recognize(source)
                self.assertFalse(result['closed'])
                self.assertEqual(result['patterns'], [])
                diagnostic, = result['diagnostics']
                self.assertTrue(diagnostic['code'])
                self.assertIn('start', diagnostic['span'])

    def test_named_startup_and_const_aliases_preserve_branch_and_spans(self):
        registration = REGISTRATION.replace("itemComponentRegistry.registerCustomComponent('demo:meal'",
                                             'registry.registerCustomComponent(component')
        source = '\n'.join((IMPORT, "const component = 'demo:meal';", 'function start(payload) {',
                            'const registry = payload.itemComponentRegistry;', registration, '}',
                            'system.beforeEvents.startup.subscribe(start);'))
        result = self.recognize(source)
        self.assertTrue(result['closed'])
        self.assertEqual(result['diagnostics'], [])
        expected, = self.recognize(SOURCE)['patterns']
        pattern, = result['patterns']
        self.assertEqual({k: v for k, v in pattern.items() if k != 'spans'},
                         {k: v for k, v in expected.items() if k != 'spans'})
        span = pattern['spans']['registration']
        self.assertEqual((span['line'], span['column'], source[span['start']:span['end']]), (5, 1, registration))
        for changed in [source.replace('const component', 'let component'),
                        source.replace('const registry', 'const component'),
                        source.replace('subscribe(start)', 'subscribe(payload => start(payload))')]:
            rejected = self.recognize(changed)
            self.assertFalse(rejected['closed'])
            self.assertEqual(rejected['patterns'], [])
            diagnostic, = rejected['diagnostics']
            self.assertEqual(diagnostic['span']['line'], 2 if 'let component' in changed else
                             4 if 'const component = payload' in changed else 14)

    def test_utf8_and_literal_matching_do_not_depend_on_comments_or_quote_style(self):
        source = SOURCE.replace('system }', 'system as api, }').replace('system.before', 'api /* ignored */ .before')
        source = source.replace("'minecraft:slowness'", '"slowness"').replace('7 * 20', '140')
        result = self.recognize(source.encode())
        self.assertTrue(result['closed'])
        pattern, = result['patterns']
        self.assertEqual(pattern['component_id'], 'demo:meal')
        self.assertEqual(pattern['action']['effect'], 'minecraft:slowness')
        self.assertEqual(pattern['action']['duration_ticks'], 140)
