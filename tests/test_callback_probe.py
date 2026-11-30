"""Public CLI checks for the linked callback fixture and its oracle staging."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tests.test_graph_probe import cli
from tests.test_mechanic_probe import snapshot


PROBE = 'tests.callback_probe'
ITEM = 'callback_probe:moon_biscuit'
COMPONENT = 'callback_probe:after_biscuit'


class CallbackProbeTests(unittest.TestCase):
    def test_linked_fixture_generates_complete_project_without_modifying_input(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / 'input'
            self.assertEqual(cli(PROBE, 'build', str(source)), (0, '', ''))
            original = snapshot(source)
            self.assertEqual(set(original), {
                'manifest.json', 'items/moon_biscuit.json', 'scripts/main.js',
                'scripts/bootstrap.js', 'scripts/consumption.js',
            })
            code, stdout, stderr = cli('bedrock_port', 'analyze-scripts', str(source))
            self.assertEqual((code, stderr), (0, ''))
            analysis = json.loads(stdout)
            self.assertEqual(stdout, json.dumps(analysis, indent=2, sort_keys=True) + '\n')
            pack, = analysis['packs']
            scripts = {row['path']: row for row in pack['scripts']}
            for origin, target in (('main', 'bootstrap'), ('bootstrap', 'consumption')):
                edge, = scripts[f'scripts/{origin}.js']['imports']
                self.assertEqual((edge['target'], edge['linkage']), (f'scripts/{target}.js', 'side-effect'))
            registration, = pack['registrations']
            self.assertEqual((registration['path'], registration['component_id'], registration['status']),
                             ('scripts/consumption.js', COMPONENT, 'resolved'))
            pattern, = pack['patterns']
            self.assertEqual((pattern['component_id'], pattern['path']), (COMPONENT, 'scripts/consumption.js'))
            selector, = pattern['selectors']
            self.assertEqual((selector['item'], selector['status']), (ITEM, 'eligible'))
            for mode, flags in (('strict', ()), ('partial-opt-in', ('--partial',))):
                with self.subTest(mode=mode):
                    candidate = root / mode
                    code, stdout, stderr = cli('bedrock_port', 'generate-mechanic', str(source), str(candidate),
                                               '--item', ITEM, '--component', COMPONENT, *flags)
                    self.assertEqual((code, stderr), (0, ''))
                    report = json.loads(stdout)
                    self.assertEqual(stdout, json.dumps(report, indent=2, sort_keys=True) + '\n')
                    self.assertEqual((report['status'], report['generated_item'], report['runtime_validation']),
                                     ('complete', ITEM, 'not_run'))
                    self.assertEqual(snapshot(source), original)

    def test_fixture_exports_local_body_without_claiming_native_eligibility(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source, exported = root / 'input', root / 'export'
            self.assertEqual(cli(PROBE, 'build', str(source)), (0, '', ''))
            original = snapshot(source)
            self.assertEqual(cli(PROBE, 'build', str(source)),
                             (1, '', 'callback probe: destination already exists\n'))
            code, stdout, stderr = cli('bedrock_port', 'export-callback', str(source), str(exported),
                                       '--item', ITEM, '--component', COMPONENT)
            self.assertEqual((code, stderr), (0, ''))
            artifact = json.loads(stdout)
            self.assertEqual(stdout, json.dumps(artifact, indent=2, sort_keys=True) + '\n')
            self.assertEqual((artifact['status'], artifact['native_eligible'], artifact['runtime_validation']),
                             ('artifact-only', False, 'not_run'))
            self.assertEqual(set(snapshot(exported)), {
                'ConsumptionCallback.java', 'ConsumptionProbeAdapter.java', 'callback-report.json',
            })
            self.assertEqual(snapshot(source), original)

    def test_original_direct_inline_mechanic_still_generates(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source, candidate = root / 'input', root / 'candidate'
            self.assertEqual(cli('tests.mechanic_probe', 'build', str(source)), (0, '', ''))
            original = snapshot(source)
            code, stdout, stderr = cli('bedrock_port', 'generate-mechanic', str(source), str(candidate),
                                       '--item', 'mechanic_probe:star_cracker', '--component',
                                       'mechanic_probe:after_cracker')
            self.assertEqual((code, stderr), (0, ''))
            report = json.loads(stdout)
            self.assertEqual(stdout, json.dumps(report, indent=2, sort_keys=True) + '\n')
            self.assertEqual((report['status'], report['generated_item'], report['runtime_validation']),
                             ('complete', 'mechanic_probe:star_cracker', 'not_run'))
            self.assertEqual(snapshot(source), original)

    def test_stages_public_oracle_without_touching_generated_project(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            candidate = root / 'candidate'
            (candidate / 'src').mkdir(parents=True)
            for name in ('build.gradle', 'settings.gradle', 'src/test.java'):
                (candidate / name).write_bytes(b'unchanged\r\n')
            original = snapshot(candidate)
            staged = root / 'native'
            self.assertEqual(cli(PROBE, 'prepare', str(candidate), str(staged)), (0, '', ''))
            self.assertEqual(snapshot(candidate), original)
            self.assertEqual(snapshot(staged / 'project'), original)
            resources = staged / 'overlay/resources'
            self.assertEqual(json.loads((resources / 'mechanic-probe-expectations.json').read_bytes()), {
                'item': ITEM, 'effect': 'minecraft:speed', 'duration': 149,
                'amplifier': 2, 'particles': True, 'use_ticks': 31, 'nutrition': 5,
            })
            self.assertEqual({p.stem for p in (resources / 'data/bedrock_port_gametest/test_instance').iterdir()},
                             {'completion', 'cancelled', 'other_food'})
            before = snapshot(root)
            self.assertEqual(cli(PROBE, 'prepare', str(candidate), str(staged)),
                             (1, '', 'callback probe: destination already exists\n'))
            self.assertEqual(snapshot(root), before)

    def test_stages_only_unmodified_exported_java_in_the_test_source_set(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            exported = root / 'exported'
            exported.mkdir()
            native = root / 'native'
            command = (PROBE, 'prepare-export', str(exported), str(native))
            self.assertEqual(cli(*command, '--expectations', str(root / 'absent.json')),
                             (1, '', 'callback probe: expected a standalone callback export\n'))
            self.assertEqual(list(root.iterdir()), [exported])
            files = {
                'ConsumptionCallback.java': b'// exported callback\r\n',
                'ConsumptionProbeAdapter.java': b'// exported bridge\r\n',
                'callback-report.json': b'{"status":"artifact-only","native_eligible":false}',
            }
            for name, data in files.items():
                (exported / name).write_bytes(data)
            expected = root / 'expected.json'
            expected.write_bytes(json.dumps({
                'item': 'callback_probe:only_test_carrier', 'effect': 'minecraft:speed',
                'duration': 101, 'amplifier': 1, 'particles': True, 'use_ticks': 24,
                'nutrition': 2, 'tag': 'authored_tag',
            }).encode())
            args = (*command, '--expectations', str(expected))
            original = snapshot(root)
            self.assertEqual(cli(*args), (0, '', ''))
            self.assertEqual(snapshot(exported), files)
            self.assertEqual(expected.read_bytes(), original['expected.json'])
            staged = snapshot(native)
            self.assertIn('overlay/java/TestAdapter.java', staged)
            for name in ('ConsumptionCallback.java', 'ConsumptionProbeAdapter.java'):
                paths = [p for p in staged if p.endswith('/' + name)]
                self.assertEqual(paths, ['overlay/java/' + name])
                self.assertEqual(staged[paths[0]], files[name])
            self.assertFalse(any(p.startswith('project/src/') for p in staged))
            self.assertIn('overlay/resources/data/bedrock_port_gametest/test_instance/untagged.json', staged)
            before = snapshot(root)
            self.assertEqual(cli(*args), (1, '', 'callback probe: destination already exists\n'))
            self.assertEqual(snapshot(root), before)
