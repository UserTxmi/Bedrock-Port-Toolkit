import json
import unittest

from bedrock_port.script_registration import analyze_registrations
from bedrock_port.script_patterns import recognize_script
from bedrock_port.script_tokens import MAX_SOURCE_CHARS
from tests.test_script_patterns import END, IMPORT, REGISTRATION, SOURCE, START


MAIN = 'scripts/food.js'
SIBLING = 'scripts/sibling.js'


class ScriptRegistrationTests(unittest.TestCase):
    def inspect(self, main=SOURCE, sibling='', *, linked=True):
        main = "import './sibling.js';\n" + main
        result = analyze_registrations(
            {MAIN: main, SIBLING: sibling},
            {(MAIN, './sibling.js'): SIBLING} if linked else {},
        )
        self.assertEqual(json.loads(json.dumps(result)), result)
        return main, result

    def test_named_startup_const_id_and_registry_alias_share_exact_provenance(self):
        handler = REGISTRATION.replace("itemComponentRegistry.registerCustomComponent('demo:meal'",
                                       'registryAlias.registerCustomComponent(componentAlias')
        other = handler.replace('componentAlias', "'demo:other'").replace(
            "        if (!eater.hasTag('demo:ready')) return;\n", '')
        script = '\n'.join((IMPORT, "const component = 'demo:meal';", 'const componentAlias = component;',
                            'function startupHandler(payload) {',
                            '    const registry = payload.itemComponentRegistry;',
                            '    const registryAlias = registry;', other, handler, '}',
                            'system.beforeEvents.startup.subscribe(startupHandler);'))
        source, result = self.inspect(script, "const inert = 'registerCustomComponent';")
        self.assertEqual(result['diagnostics'], [])
        self.assertEqual({m['path']: m['coverage'] for m in result['modules']},
                         {MAIN: 'accounted', SIBLING: 'non-registering'})
        bare, tagged = result['registrations']
        self.assertEqual([(r['component_id'], r['execution'], r['status']) for r in (bare, tagged)],
                         [('demo:other', 'startup', 'resolved'), ('demo:meal', 'startup', 'resolved')])
        for key, expected, lines in [
            ('id', ['componentAlias', 'component', "'demo:meal'"], [15, 4, 3]),
            ('receiver', ['registryAlias', 'registry', 'payload.itemComponentRegistry', 'payload'], [15, 7, 6, 5]),
        ]:
            spans = tagged['provenance'][key]
            self.assertEqual([source[s['start']:s['end']] for s in spans], expected)
            self.assertEqual([s['line'] for s in spans], lines)
        function = tagged['provenance']['startup_function']
        self.assertEqual((function['line'], function['column']), (5, 1))
        self.assertTrue(source[function['start']:function['end']].startswith('function startupHandler(payload) {'))
        call = tagged['span']
        self.assertEqual((call['line'], call['column'], source[call['start']:call['end']]), (15, 1, handler))
        for row, pattern in zip((bare, tagged), recognize_script(MAIN, source)['patterns'], strict=True):
            self.assertEqual((row['path'], row['component_id'], row['span'], row['handler_span']),
                             (MAIN, pattern['component_id'], pattern['spans']['registration'], pattern['spans']['handler']))

    def test_known_competitors_are_keyed_and_conditions_are_not_resolved(self):
        second = REGISTRATION.replace('demo:meal', 'demo:other')
        main = '\n'.join((IMPORT, START, REGISTRATION, second, END))
        for competing, execution, statuses, codes in [
            (SOURCE, 'startup', ['duplicate', 'resolved', 'duplicate'], ['duplicate-registration'] * 2),
            ('\n'.join((IMPORT, START, 'if (itemComponentRegistry) {', REGISTRATION, '}', END)),
             'conditional', ['ambiguous', 'resolved', 'conditional'], ['conditional-registration']),
        ]:
            with self.subTest(execution=execution):
                _, result = self.inspect(main, competing)
                self.assertEqual([r['status'] for r in result['registrations']], statuses)
                self.assertEqual(result['registrations'][-1]['execution'], execution)
                self.assertEqual([d['code'] for d in result['diagnostics']], codes)
                diagnostic = result['diagnostics'][-1]
                self.assertEqual(diagnostic['path'], SIBLING)
                self.assertEqual(diagnostic['span']['line'], 3 if execution == 'startup' else 4)

    def test_opaque_siblings_with_registry_capability_block_original_selection(self):
        for statement in [
            "install(itemComponentRegistry);",
            "const registry = itemComponentRegistry;\nregistry[method]('demo:meal', config);",
            "const invoke = itemComponentRegistry[method];\ninvoke('demo:meal', config);",
            "registerLater(() => itemComponentRegistry);",
        ]:
            with self.subTest(statement=statement):
                _, result = self.inspect(sibling='\n'.join((IMPORT, START, statement, END)))
                row, = result['registrations']
                self.assertEqual((row['path'], row['component_id'], row['status']), (MAIN, 'demo:meal', 'ambiguous'))
                unknown, = result['diagnostics']
                self.assertEqual((unknown['path'], unknown['code']), (SIBLING, 'unproven-startup-statement'))
                self.assertEqual(unknown['span']['line'], 4 if statement.startswith('const registry =') else 3)
                self.assertTrue(unknown['message'])
                self.assertEqual(result['modules'][-1]['coverage'], 'unknown')

    def test_untrusted_loading_and_unaccounted_code_are_not_neutral(self):
        cases = [
            ('', False, MAIN, 'unresolved-import'),
            ('export * from "./extra.js";', True, SIBLING, 'unproven-module-statement'),
            ('import { local } from "./extra.js";', True, SIBLING, 'unverified-server-import'),
            ('import("./extra.js");', True, SIBLING, 'unproven-module-statement'),
            ('const key = "ordinary";\nhelper();', True, SIBLING, 'unproven-module-statement'),
            (b'\xff', True, SIBLING, 'invalid-utf8'),
            (' ' * (MAX_SOURCE_CHARS + 1), True, SIBLING, 'source-limit'),
        ]
        for sibling, linked, path, code in cases:
            with self.subTest(code=code):
                _, result = self.inspect(sibling=sibling, linked=linked)
                self.assertEqual([r['status'] for r in result['registrations']], ['ambiguous'])
                diagnostic, = result['diagnostics']
                self.assertEqual((diagnostic['path'], diagnostic['code']), (path, code))
                self.assertEqual(diagnostic['span']['line'], 2 if code == 'unproven-module-statement' and
                                 isinstance(sibling, str) and '\n' in sibling else 1)

    def test_unaccounted_tail_keeps_local_site_but_never_resolves_it(self):
        tail = '\nconfigure();'
        source = SOURCE + tail
        result = analyze_registrations({MAIN: source}, {})
        row, = result['registrations']
        self.assertEqual((row['execution'], row['status']), ('startup', 'ambiguous'))
        self.assertEqual(source[row['span']['start']:row['span']['end']], REGISTRATION)
        diagnostic, = result['diagnostics']
        self.assertEqual((diagnostic['path'], diagnostic['code'], diagnostic['span']['line'],
                          diagnostic['span']['column']), (MAIN, 'unproven-module-statement', 12, 1))
        self.assertEqual(source[diagnostic['span']['start']:diagnostic['span']['end']], 'configure')
        self.assertEqual(recognize_script(MAIN, source)['patterns'], [])

    def test_provenance_budget_defers_long_alias_chains(self):
        aliases = "const value0 = 'demo:meal';\n" + ''.join(f'const value{i} = value{i-1};\n' for i in range(1, 40))
        source = '\n'.join((IMPORT, aliases, START, REGISTRATION.replace("'demo:meal'", 'value39'), END))
        result = analyze_registrations({MAIN: source}, {})
        self.assertEqual(result['registrations'], [])
        self.assertEqual(result['modules'], [{'path': MAIN, 'coverage': 'unknown'}])
        diagnostic, = result['diagnostics']
        self.assertEqual((diagnostic['code'], diagnostic['span']['line']), ('provenance-limit', 34))
        self.assertEqual(source[diagnostic['span']['start']:diagnostic['span']['end']], 'value31')

    def test_transitive_side_effect_modules_must_all_be_supplied(self):
        leaf = 'scripts/leaf.js'
        sources = {MAIN: "import './sibling.js';\n" + SOURCE, SIBLING: "import './leaf.js';", leaf: ''}
        imports = {(MAIN, './sibling.js'): SIBLING, (SIBLING, './leaf.js'): leaf}
        closed = analyze_registrations(sources, imports)
        self.assertEqual(closed['diagnostics'], [])
        self.assertEqual([r['status'] for r in closed['registrations']], ['resolved'])
        del sources[leaf]
        missing = analyze_registrations(sources, imports)
        self.assertEqual([r['status'] for r in missing['registrations']], ['ambiguous'])
        unknown, = missing['diagnostics']
        self.assertEqual((unknown['path'], unknown['code'], unknown['span']['line']),
                         (SIBLING, 'unresolved-import', 1))
