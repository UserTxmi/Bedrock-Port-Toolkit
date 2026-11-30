"""Public CLI checks for the independent Fabric integration probe."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest

from tests.test_callback_probe import COMPONENT, ITEM
from tests.test_graph_probe import cli
from tests.test_mechanic_probe import snapshot


PROBE = 'tests.integration_probe'
ASSETS = Path(__file__).with_name('integration_probe_assets')
MANUAL = 'src/main/java/integrationprobe/ProbeHost.java'
SELECTION = ('--item', ITEM, '--component', COMPONENT)


class IntegrationProbeTests(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.source, self.host, self.work = [self.root / name for name in ('input', 'host', 'work')]
        self.assertEqual(cli('tests.callback_probe', 'build', str(self.source)), (0, '', ''))
        shutil.copytree(ASSETS / 'host', self.host, copy_function=shutil.copyfile)

    def test_probe_copies_only_owned_classes_and_wires_reviewed_host_hook_in_clone(self):
        source_before, host_before = snapshot(self.source), snapshot(self.host)
        stage = self.root / 'stage'
        arguments = (str(self.source), str(self.host), *SELECTION)
        plan = cli('bedrock_port', 'plan-integration', *arguments)
        self.assertEqual((plan[0], plan[2]), (0, ''))
        self.assertEqual(snapshot(self.host), host_before)
        self.assertEqual(cli('bedrock_port', 'stage-integration', *arguments[:2], str(stage), *SELECTION), plan)
        report = json.loads(plan[1])
        self.assertEqual(plan[1], json.dumps(report, indent=2, sort_keys=True) + '\n')
        self.assertEqual((report['status'], report['runtime_validation']), ('ready-for-manual-review', 'not_run'))
        self.assertEqual(len(report['owned_files']), 2)
        args = (PROBE, 'prepare', *arguments[:2], str(self.work), *SELECTION)
        self.assertEqual(cli(*args), (0, '', ''))
        clone = snapshot(self.work / 'project')
        self.assertEqual(set(clone), host_before.keys() | report['owned_files'].keys())
        for path, original in host_before.items():
            if path != MANUAL:
                self.assertEqual(clone[path], original)
        for path, digest in report['owned_files'].items():
            self.assertEqual(clone[path], (stage / path).read_bytes())
            self.assertEqual(sha256(clone[path]).hexdigest(), digest)
        method = report['hook']['method'].removesuffix('(ServerPlayer)').encode()
        self.assertEqual(clone[MANUAL].count(method + b'(player);'), 1)
        self.assertIn(b'super.finishUsingItem(stack, level, eater);', clone[MANUAL])
        self.assertNotIn(method, host_before[MANUAL])
        self.assertEqual(snapshot(self.source), source_before)
        self.assertEqual(snapshot(self.host), host_before)
        before = snapshot(self.root)
        self.assertEqual(cli(*args), (1, '', 'integration probe: destination already exists\n'))
        self.assertEqual(snapshot(self.root), before)

    def test_existing_owned_destination_is_not_overwritten_or_applied(self):
        args = (str(self.source), str(self.host))
        plan = cli('bedrock_port', 'plan-integration', *args, *SELECTION)
        self.assertEqual((plan[0], plan[2]), (0, ''))
        destination = self.host / next(iter(json.loads(plan[1])['owned_files']))
        destination.parent.mkdir(parents=True)
        destination.write_bytes(b'// hand-authored, must not overwrite\r\n')
        before = snapshot(self.root)
        code, stdout, stderr = cli('bedrock_port', 'plan-integration', *args, *SELECTION)
        plan = json.loads(stdout)
        self.assertEqual((code, stdout, stderr), (0, json.dumps(plan, indent=2, sort_keys=True) + '\n', ''))
        self.assertEqual((plan['status'], plan['conflicts']), ('conflicts', [
            {'kind': 'destination-path', 'path': destination.relative_to(self.host).as_posix()},
        ]))
        self.assertEqual(cli('bedrock_port', 'stage-integration', *args, str(self.work), *SELECTION),
                         (1, '', 'error: Fabric integration has conflicts; run plan-integration for details\n'))
        self.assertEqual(cli(PROBE, 'prepare', *args, str(self.work), *SELECTION),
                         (1, '', 'integration probe: Fabric integration has conflicts; run plan-integration for details\n'))
        self.assertFalse(self.work.exists())
        self.assertEqual(snapshot(self.root), before)

    def test_helpers_prove_strict_generation_for_the_public_fixture(self):
        script = self.source / 'scripts/consumption.js'
        script.write_bytes((ASSETS / 'helper-consumption.js').read_bytes())
        before = snapshot(self.source)
        code, stdout, stderr = cli('bedrock_port', 'analyze-scripts', str(self.source))
        analysis = json.loads(stdout)
        self.assertEqual((code, stdout, stderr), (0, json.dumps(analysis, indent=2, sort_keys=True) + '\n', ''))
        pack, = analysis['packs']
        registration, = pack['registrations']
        self.assertEqual((registration['status'], registration['component_id']), ('resolved', COMPONENT))
        self.assertEqual([row['name'] for row in registration['provenance']['helpers']], ['install', 'bind'])
        code, stdout, stderr = cli('bedrock_port', 'generate-mechanic', str(self.source), str(self.work), *SELECTION)
        report = json.loads(stdout)
        self.assertEqual((code, stdout, stderr), (0, json.dumps(report, indent=2, sort_keys=True) + '\n', ''))
        self.assertEqual((report['status'], report['generated_item'], report['pending'], report['runtime_validation']),
                         ('complete', ITEM, [], 'not_run'))
        self.assertEqual(snapshot(self.source), before)
