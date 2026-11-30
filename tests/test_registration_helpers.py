"""Public proof and native generation for authored startup helpers."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tests.test_script_native import COMPONENT, ITEM, SCRIPT, orchard_fixture


IMPORT = "import { system } from '@minecraft/server';"
CALL = 'install(ev, component);'
REGISTRATION = f'''registry.registerCustomComponent(id, {{
    onConsume(event) {{
        const eater = event.source;
        if (eater?.isValid) {{
            eater.addEffect('slowness', 20 * 7, {{ amplifier: 0 }});
        }}
    }}
}});'''
HELPERS = f'''const component = '{COMPONENT}';
function bind(registry, id) {{
    {REGISTRATION}
}}
function install(payload, key) {{
    const alias = payload.itemComponentRegistry;
    bind(alias, key);
}}'''


class RegistrationHelperTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.input = orchard_fixture(self.root / 'input')
        self.script = self.input / SCRIPT
        self.output = self.root / 'candidate'
        self.inline = self.script.read_text(encoding='utf-8').replace(" && eater.hasTag('orchard_ready')", '')

    def cli(self, command, *arguments):
        return subprocess.run([sys.executable, '-B', '-m', 'bedrock_port', command,
                               str(self.input), *map(str, arguments)], capture_output=True, text=True, encoding='utf-8')

    def snapshot(self, root):
        return {path.relative_to(root): path.read_bytes() if path.is_file() else None for path in root.rglob('*')}

    def json_result(self, result):
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        report = json.loads(result.stdout)
        self.assertEqual(result.stdout, json.dumps(report, indent=2, sort_keys=True) + '\n')
        return report

    def analyze(self):
        before = self.snapshot(self.root)
        report = self.json_result(self.cli('analyze-scripts'))
        self.assertEqual(self.snapshot(self.root), before)
        pack, = report['packs']
        return report['metrics'], pack

    def generate(self, output, *flags):
        return self.cli('generate-mechanic', output, '--item', ITEM, '--component', COMPONENT, *flags)

    def write_helpers(self, statement=CALL, helpers=HELPERS):
        source = f'{IMPORT}\n{helpers}\nsystem.beforeEvents.startup.subscribe(ev => {{\n    {statement}\n}});\n'
        self.script.write_bytes(source.encode('utf-8'))
        return source

    @staticmethod
    def span_text(source, span):
        return source[span['start']:span['end']]

    def test_helper_chain_resolves_through_transitive_loading_and_generates_inline_equivalent(self):
        entry = self.input / 'scripts/index.js'
        entry.write_text("import './startup.js';\n", encoding='utf-8')
        entry.with_name('startup.js').write_text("import './wafer.js';\n", encoding='utf-8')
        source = self.write_helpers()
        metrics, pack = self.analyze()
        self.assertEqual([metrics[k] for k in ('registration_sites', 'registrations_resolved', 'registrations_selected')], [1, 1, 1])
        self.assertEqual((pack['status'], pack['graph']['status'], pack['diagnostics']), ('closed', 'closed', []))
        registration, = pack['registrations']
        pattern, = pack['patterns']
        self.assertEqual((registration['path'], registration['status'], registration['span']),
                         (SCRIPT, 'resolved', pattern['spans']['registration']))
        self.assertEqual(self.span_text(source, registration['span']), REGISTRATION)
        helpers = registration['provenance']['helpers']
        self.assertEqual([x['name'] for x in helpers], ['install', 'bind'])
        self.assertEqual([self.span_text(source, x['call_span']) for x in helpers], [CALL, 'bind(alias, key);'])
        self.assertEqual([self.span_text(source, x['definition_span']).split('(')[0] for x in helpers],
                         ['function install', 'function bind'])
        self.assertEqual(self.span_text(source, registration['provenance']['id'][-1]), f"'{COMPONENT}'")
        self.assertEqual(self.span_text(source, registration['provenance']['receiver'][-1]), 'ev')
        before = self.snapshot(self.input)
        native = self.json_result(self.generate(self.output))
        self.assertEqual((native['status'], native['generated_item'], native['pending'], native['runtime_validation']),
                         ('complete', ITEM, [], 'not_run'))
        self.assertEqual(native['mechanic']['action']['duration_ticks'], 140)
        self.assertEqual(self.snapshot(self.input), before)
        self.assertEqual(json.loads((self.output / 'mechanic-report.json').read_text()), native)
        self.script.write_text(self.inline, encoding='utf-8')
        inline_output = self.root / 'inline'
        baseline = self.json_result(self.generate(inline_output))
        self.assertEqual((baseline['status'], baseline['generated_item']), ('complete', ITEM))
        java, = self.output.glob('src/generated/main/java/**/MechanicMod.java')
        inline_java, = inline_output.glob('src/generated/main/java/**/MechanicMod.java')
        self.assertEqual(java.read_bytes(), inline_java.read_bytes())

    def assert_rejected(self, metrics, pack):
        self.assertEqual([metrics[k] for k in ('registrations_resolved', 'registrations_selected')], [0, 0])
        self.assertTrue(all(not p['selectors'] for p in pack['patterns']))
        before = self.snapshot(self.root)
        for flags in ((), ('--partial',)):
            result = self.generate(self.output, *flags)
            message = (f'no unambiguous supported binding of {COMPONENT} to {ITEM}' if pack['patterns'] else
                       f'expected exactly one recognized registration for {COMPONENT}')
            self.assertEqual((result.returncode, result.stdout, result.stderr), (1, '', f'error: {message}\n'))
            self.assertEqual(self.snapshot(self.root), before)

    def test_uncertain_execution_and_registry_flow_have_anchored_diagnostics(self):
        for statement, helpers, code in (
                (f'if (true) {{ {CALL} }}', HELPERS, 'conditional-registration-helper'),
                (f'{CALL}\n    {CALL}', HELPERS, 'repeated-registration-helper'),
                (CALL, HELPERS.replace('bind(alias, key);', 'install(payload, key);'), 'recursive-registration-helper'),
                (CALL, HELPERS.replace('bind(alias, key);', 'const alias2 = future; const future = alias;'), 'unproven-registration-helper-body'),
                (CALL, HELPERS.replace('bind(alias, key);', 'alias.registerCustomComponent = replacement;'), 'unproven-registration-helper-body'),
                (CALL, HELPERS.replace('bind(alias, key);', 'const method = alias.registerCustomComponent; method(key, {});'), 'unproven-registration-helper-body'),
                (CALL, HELPERS.replace('bind(alias, key);', 'sendElsewhere(alias);'), 'unproven-registration-helper-body'),
                (f'const callerOnly = ev; {CALL}', HELPERS.replace('payload.itemComponentRegistry', 'callerOnly.itemComponentRegistry'),
                 'unproven-registration-helper-body'),
                (CALL, HELPERS.replace('bind(alias, key);', "bind(alias, key); const component = 'example:other';"), 'unproven-registration-helper-body'),
                ('install(ev);', HELPERS, 'unproven-registration-helper-arguments'),
        ):
            with self.subTest(statement=statement, code=code, helpers=helpers):
                source = self.write_helpers(statement, helpers)
                metrics, pack = self.analyze()
                rows = [r for r in pack['diagnostics'] if r['code'] == code]
                self.assertTrue(rows, pack['diagnostics'])
                row = rows[-1]
                self.assertEqual((row['path'], row['helper']), (SCRIPT, 'install'))
                self.assertTrue(self.span_text(source, row['call_span']).startswith('install('))
                self.assertTrue(self.span_text(source, row['definition_span']).startswith('function install('))
                self.assert_rejected(metrics, pack)

    def test_uncalled_definition_does_not_count_as_registration(self):
        source = self.write_helpers('')
        metrics, pack = self.analyze()
        self.assertEqual((metrics['registration_sites'], pack['registrations']), (0, []))
        row, = [r for r in pack['diagnostics'] if r['code'] == 'unproven-registration-helper-execution']
        self.assertEqual((row['helper'], row['call_span']), ('bind', None))
        self.assertTrue(self.span_text(source, row['definition_span']).startswith('function bind('))
        self.assert_rejected(metrics, pack)

    def test_missing_transitive_source_does_not_promote_local_helper_proof(self):
        self.write_helpers()
        (self.input / 'scripts/index.js').write_text("import './wafer.js';\nimport './optional.js';\n", encoding='utf-8')
        metrics, pack = self.analyze()
        self.assertTrue(pack['loading_blocked'])
        row, = pack['registrations']
        self.assertEqual((row['status'], row['reason']), ('ambiguous', 'incomplete-registration-coverage'))
        self.assert_rejected(metrics, pack)

    def test_imported_helper_definition_is_not_an_execution_proof(self):
        module = self.script.with_name('helper.js')
        module.write_text(HELPERS.replace('function install', 'export function install'), encoding='utf-8')
        source = (f'{IMPORT}\nimport {{ install }} from "./helper.js";\n'
                  f"const component = '{COMPONENT}';\n"
                  f'system.beforeEvents.startup.subscribe(ev => {{ {CALL} }});\n')
        self.script.write_text(source, encoding='utf-8')
        metrics, pack = self.analyze()
        caller = next(row for row in pack['scripts'] if row['path'] == SCRIPT)
        edge = next(row for row in caller['imports'] if row['specifier'] == './helper.js')
        self.assertEqual((edge['target'], edge['linkage']), ('scripts/helper.js', 'unverified-export'))
        binding, = edge['symbol_bindings']
        self.assertEqual((binding['alias'], binding['status'], binding['origin']), ('install', 'unverified-export', None))
        self.assertEqual((metrics['registration_sites'], pack['registrations']), (0, []))
        self.assertTrue(pack['loading_blocked'])
        self.assert_rejected(metrics, pack)

    def test_helper_registration_is_not_a_local_callback_export(self):
        self.write_helpers()
        before = self.snapshot(self.root)
        result = self.cli('export-callback', self.output, '--item', ITEM, '--component', COMPONENT,
                          '--source', f'{SCRIPT}:4')
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (1, '', f'error: expected exactly one locally proven callback for {COMPONENT}\n'))
        self.assertEqual(self.snapshot(self.root), before)
