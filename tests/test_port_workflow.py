"""Public, source-only port acceptance against an independently authored Fabric host."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tests.port_workflow_fixture import COMPONENT, CONTENT, ITEM, ITEM_RESOURCE, MANUAL, RECIPE, build, write


SELECTION = ('--item', ITEM, '--component', COMPONENT)


def snapshot(root):
    return {path.relative_to(root).as_posix(): path.read_bytes() if path.is_file() else None
            for path in root.rglob('*')}


class PortWorkflowTests(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.addon, self.host = build(self.root)

    def cli(self, *args):
        before = snapshot(self.addon), snapshot(self.host)
        result = subprocess.run([sys.executable, '-B', '-m', 'bedrock_port', *map(str, args)],
                                capture_output=True)
        self.assertEqual((snapshot(self.addon), snapshot(self.host)), before)
        return result.returncode, result.stdout, result.stderr

    def report(self, *args, repeat=True):
        result = self.cli(*args)
        code, stdout, stderr = result
        self.assertEqual((code, stderr), (0, b''))
        report = json.loads(stdout)
        self.assertEqual(stdout.replace(b'\r\n', b'\n'),
                         (json.dumps(report, indent=2, sort_keys=True) + '\n').encode())
        if repeat:
            self.assertEqual(self.cli(*args), result)
        return report

    def rejected(self, *args, message):
        result = self.cli(*args)
        self.assertEqual((result[0], result[1], result[2].replace(b'\r\n', b'\n')),
                         (1, b'', f'error: {message}\n'.encode()))
        self.assertEqual(self.cli(*args), result)

    def test_legacy_inspection_export_and_stage_preserve_distinct_outcomes(self):
        before = snapshot(self.root)
        legacy = self.report('inspect', self.addon)
        rows = {row['id']: row for row in legacy['entries']}
        self.assertEqual((rows['enamelworks:chip']['status'], rows['enamelworks:chip']['compatibility']),
                         ('planned', 'automatic'))
        self.assertEqual((rows['enamelworks:step_sample']['status'], rows['enamelworks:step_sample']['compatibility']),
                         ('unsupported', 'manual'))
        self.assertEqual(rows['grove_circuit:missing']['reason'],
                         'unresolved configured feature: grove_circuit:not_declared')
        self.assertIn('cyclic configured feature dependency', rows['grove_circuit:cycle_a']['reason'])
        self.assertEqual(snapshot(self.root), before)

        export = self.root / 'export'
        artifact = self.report('export-callback', self.addon, export, *SELECTION, repeat=False)
        self.assertEqual((artifact['status'], artifact['native_eligible'], artifact['runtime_validation']),
                         ('artifact-only', False, 'not_run'))
        self.assertEqual(set(snapshot(export)), {'ConsumptionCallback.java', 'ConsumptionProbeAdapter.java',
                                                 'callback-report.json'})
        self.assertEqual(json.loads((export / 'callback-report.json').read_bytes()), artifact)

        plan = self.report('plan-integration', self.addon, self.host, *SELECTION)
        self.assertEqual((plan['status'], plan['runtime_validation'], plan['conflicts']),
                         ('ready-for-manual-review', 'not_run', []))
        self.assertEqual(plan['callback'], artifact)
        self.assertEqual(plan['target']['wiring'], {'status': 'unknown', 'item_literals': [MANUAL],
                                                   'completion_markers': [MANUAL]})
        self.assertEqual((plan['hook']['item'], plan['hook']['component']), (ITEM, COMPONENT))
        self.assertIn('Call exactly once on the authoritative server', plan['hook']['dispatch'])
        self.assertIn('Wire the adapter through the host', plan['steps'][-1])
        owned = plan['owned_files']
        self.assertEqual(set(map(lambda path: Path(path).name, owned)),
                         {'ConsumptionCallback.java', 'ConsumptionProbeAdapter.java'})
        stages = [self.root / name for name in ('stage-one', 'stage-two')]
        staged_args = ('stage-integration', self.addon, self.host)
        for stage in stages:
            self.assertEqual(self.report(*staged_args, stage, *SELECTION, repeat=False), plan)
            files = {path: value for path, value in snapshot(stage).items() if value is not None}
            self.assertEqual(json.loads(files.pop('integration-plan.json')), plan)
            self.assertEqual(set(files), set(owned))
            for path, value in files.items():
                self.assertEqual(sha256(value).hexdigest(), owned[path])
                self.assertTrue(value.endswith((export / Path(path).name).read_bytes()))
        self.assertEqual(snapshot(stages[0]), snapshot(stages[1]))
        self.assertEqual((self.host / MANUAL).read_bytes(), before[f'host/{MANUAL}'])

        before = snapshot(self.root)
        self.rejected(*staged_args, stages[0], *SELECTION,
                      message='entity generation requires a new output directory')
        self.assertEqual(snapshot(self.root), before)

        collision = next(path for path in owned if path.endswith('/ConsumptionCallback.java'))
        write(self.host, collision, b'// Existing hand-maintained source, do not overwrite.\n')
        before = snapshot(self.root)
        conflict = self.report('plan-integration', self.addon, self.host, *SELECTION)
        self.assertEqual((conflict['status'], conflict['runtime_validation'], conflict['conflicts']),
                         ('conflicts', 'not_run', [{'kind': 'destination-path', 'path': collision}]))
        refused = self.root / 'refused-stage'
        self.rejected(*staged_args, refused, *SELECTION,
                      message='Fabric integration has conflicts; run plan-integration for details')
        self.assertFalse(refused.exists())
        self.assertEqual(snapshot(self.root), before)

    def test_discovery_and_filtered_inventory_of_the_mixed_source(self):
        before = snapshot(self.root)
        discovery = self.report('capabilities')
        command_flags = {
            'capabilities': (b'--family FAMILY',),
            'inspect': (b'--unified', b'--details', b'--family FAMILY'),
            'plan-port': (b'--project HOST', b'--priority', b'--details'),
            'compare-project': (b'--details', b'--family FAMILY'),
        }
        for command, flags in command_flags.items():
            result = self.cli(command, '--help')
            self.assertEqual((result[0], result[2]), (0, b''))
            self.assertEqual(self.cli(command, '--help'), result)
            for flag in flags:
                self.assertIn(flag, result[1])
                self.assertIn(flag.decode(), ' '.join(discovery['commands'][command]['syntax']))
        self.assertIn('No Gradle, runtime or fidelity checks', discovery['commands']['compare-project']['limits'])
        self.assertEqual(self.report('capabilities', '--family', 'planning')['commands'],
                         {'plan-port': discovery['commands']['plan-port']})
        self.rejected('capabilities', '--family', 'uncovered', message="unknown capability family: 'uncovered'")

        args = ('inspect', self.addon, '--unified')
        details = self.report(*args, '--details')
        brief = self.report(*args)
        self.assertEqual(brief['summary'], details['summary'])
        self.assertEqual(brief['omitted'], {name: len(details[name])
                                           for name in ('nodes', 'edges', 'packs', 'requirements')})
        self.assertTrue({'nodes', 'edges', 'packs', 'requirements'}.isdisjoint(brief))
        entries = {(row['family'], row['path']): row for row in details['nodes']}
        self.assertTrue({
            ('item', 'items/minerals/chip.json'), ('block', 'blocks/tile.json'),
            ('recipe', 'recipes/tile.json'), ('loot_table', 'loot_tables/blocks/tile.json'),
            ('structure', 'structures/structure_lab/axis_sample.mcstructure'), ('biome', 'biomes/lagoon.json'),
            ('worldgen', 'features/diamond.json'), ('model', 'models/entity/hinge.geo.json'),
            ('texture', 'textures/entity/hinge.png'), ('animation', 'animations/hinge.animation.json'),
            ('entity', 'entities/hinge.json'), ('behavior', 'entities/hinge.json'),
            ('script', 'scripts/consumption.js'), ('mechanic', 'scripts/consumption.js'),
            ('unknown', 'notes/design.txt'),
        } <= entries.keys())
        for identity, expected in (
            (('recipe', 'recipes/tile.json'), 'automatic'),
            (('mechanic', 'scripts/consumption.js'), 'partial'),
            (('unknown', 'notes/design.txt'), 'manual'),
            (('worldgen', 'features/missing.json'), 'blocked'),
        ):
            self.assertEqual(entries[identity]['status'], expected)
        self.assertIn('parity not verified', entries['mechanic', 'scripts/consumption.js']['reason'])
        recipes = self.report(*args, '--details', '--family', 'recipe')
        self.assertEqual({row['id'] for row in recipes['nodes']},
                         {'enamelworks:tile_recipe', 'enamelworks:press_tile', 'enamelworks:fire_tile'})
        selected = {row['key'] for row in recipes['nodes']}
        self.assertEqual(recipes['edges'], [edge for edge in details['edges']
                         if {edge['prerequisite'], edge['dependent']} & selected])
        empty = self.report(*args, '--details', '--family', 'uncovered')
        self.assertEqual((empty['summary']['nodes'], empty['summary']['edges'], empty['metrics'],
                          empty['nodes'], empty['edges']), (0, 0, {}, [], []))
        self.assertEqual(snapshot(self.root), before)

    def test_source_evidence_orders_required_work_and_holds_cycles(self):
        before = snapshot(self.root)
        inventory = self.report('inspect', self.addon, '--unified', '--details')
        plan = self.report('plan-port', self.addon, '--details')
        lexical = self.report('plan-port', self.addon, '--details', '--priority', 'lexical')
        self.assertEqual([set(wave) for wave in plan['frontiers']], [set(wave) for wave in lexical['frontiers']])
        self.assertEqual(lexical['frontiers'], [sorted(wave) for wave in lexical['frontiers']])
        self.assertEqual((plan['held'], plan['cycles']), (lexical['held'], lexical['cycles']))
        self.assertCountEqual(inventory['edges'], [edge for group in plan['constraints'].values() for edge in group])
        by_key = {row['key']: row for row in inventory['nodes']}
        world = {row['id'].split(':')[1]: row['key'] for row in by_key.values()
                 if row.get('id', '').startswith('grove_circuit:')}
        labels = {key: name for name, key in world.items()}

        def world_edges(group):
            return {(labels[edge['prerequisite']], labels[edge['dependent']], edge['evidence']['field'])
                    for edge in plan['constraints'][group]
                    if edge['prerequisite'] in labels and edge['dependent'] in labels}

        self.assertEqual(world_edges('implementation'), {
            ('anchor', 'left', 'places_feature'), ('anchor', 'right', 'places_feature'),
            ('left', 'diamond', 'features'), ('right', 'diamond', 'features'),
            ('cycle_b', 'cycle_a', 'places_feature'), ('cycle_a', 'cycle_b', 'places_feature'),
            ('cycle_b', 'cycle_follow', 'places_feature'), ('loop', 'loop', 'places_feature'),
            ('anchor', 'raise_anchor', 'places_feature'), ('weighted', 'raise_choice', 'places_feature'),
            ('weighted', 'reject', 'places_feature'), ('fallthrough', 'raise_fallthrough', 'places_feature'),
            ('choice_a', 'weighted', 'features'), ('choice_b', 'weighted', 'features'),
            ('raise_choice', 'stop', 'features'), ('reject', 'stop', 'features'), ('raise_fallthrough', 'stop', 'features'),
            ('tree', 'circuit', 'features'), ('raise_anchor', 'circuit', 'features'), ('stop', 'circuit', 'features'),
            ('circuit', 'circuit_rule', 'description.places_feature'), ('circuit', 'review_rule', 'description.places_feature'),
            ('lagoon', 'circuit_rule', 'conditions.minecraft:biome_filter'),
        })
        for edge in plan['constraints']['implementation']:
            if {edge['prerequisite'], edge['dependent']} <= labels.keys():
                source, target = by_key[edge['prerequisite']], by_key[edge['dependent']]
                self.assertEqual((edge['necessity'], edge['certainty'], edge['phase']),
                                 ('required', 'proven', 'implementation'))
                self.assertEqual(edge['evidence'], dict(kind='source_reference', path=target['path'],
                                     field=edge['evidence']['field'], value=source['id']))
        self.assertEqual(world_edges('advisory'), set())
        self.assertEqual(world_edges('validation'), {('lagoon', 'review_rule', 'conditions.minecraft:biome_filter')})
        biome_edge, = [edge for edge in plan['constraints']['validation'] if edge['dependent'] == world['review_rule']]
        self.assertEqual((biome_edge['certainty'], biome_edge['necessity'], biome_edge['phase']),
                         ('uncertain', 'required', 'validation'))
        self.assertEqual(biome_edge['evidence'], {'kind': 'source_reference', 'path': 'feature_rules/review_rule.json',
                         'field': 'conditions.minecraft:biome_filter', 'value': 'grove_circuit:lagoon'})
        clip, = [key for key, row in by_key.items() if row['family'] == 'animation']
        client, = [key for key, row in by_key.items() if row['path'] == 'entity/hinge.entity.json']
        optional, = [edge for edge in plan['constraints']['advisory'] if edge['dependent'] == client]
        self.assertEqual((optional['prerequisite'], optional['certainty'], optional['necessity'], optional['phase']),
                         (clip, 'proven', 'optional', 'implementation'))
        requirement, = [row for row in inventory['requirements'] if row.get('dependent') == world['missing']]
        self.assertEqual(requirement, {
            'dependent': world['missing'], 'target': 'grove_circuit:not_declared', 'resolution': 'missing',
            'families': ['world_feature'], 'necessity': 'required', 'certainty': 'proven', 'phase': 'implementation',
            'evidence': {'kind': 'source_reference', 'path': 'features/missing.json',
                         'field': 'places_feature', 'value': 'grove_circuit:not_declared'},
        })
        self.assertNotIn('not_declared', world)
        note, = [key for key, row in by_key.items() if row['path'] == 'notes/design.txt']
        self.assertFalse(any(note in (edge['prerequisite'], edge['dependent']) for edge in inventory['edges']))
        self.assertEqual(by_key[note]['status'], 'manual')
        self.assertEqual(plan['work'][world['missing']]['action'], 'resolve_blocker')
        pair = sorted((world['cycle_a'], world['cycle_b']))
        self.assertEqual(plan['cycles'], {pair[0]: pair, world['loop']: [world['loop']]})
        self.assertEqual(plan['held'][pair[0]], {'reason': 'cycle', 'waiting_on': []})
        self.assertEqual(plan['held'][world['cycle_follow']]['waiting_on'], [pair[0]])
        self.assertEqual(plan['held'][world['missing']], {'reason': 'blocked', 'waiting_on': []})

        wave_of = {key: i for i, wave in enumerate(plan['frontiers']) for key in wave}
        for edge in plan['constraints']['implementation']:
            dependent, prerequisite = edge['dependent'], edge['prerequisite']
            if dependent in wave_of:
                self.assertLess(wave_of[prerequisite], wave_of[dependent])
        anchor, left, right, diamond = [world[name] for name in ('anchor', 'left', 'right', 'diamond')]
        self.assertEqual([wave_of[key] for key in (anchor, left, right, diamond)], [0, 1, 1, 2])
        self.assertEqual(plan['work'][anchor]['impact'], {'count': 7, 'exact': True})
        self.assertEqual(plan['work'][anchor]['direct_unlocks'], 3)
        self.assertEqual(plan['work'][left]['impact'], {'count': 1, 'exact': True})
        self.assertEqual(plan['work'][left]['direct_unlocks'], 0)
        self.assertEqual(plan['work'][right]['direct_unlocks'], 0)
        self.assertIn(anchor, plan['implementation_families']['worldgen'])
        self.assertIn(clip, plan['implementation_families']['animation'])
        self.assertEqual(wave_of[clip], wave_of[anchor])
        self.assertLess(plan['frontiers'][0].index(anchor), plan['frontiers'][0].index(clip))
        self.assertTrue(set(pair + [world['loop'], world['cycle_follow'], world['missing']]).isdisjoint(wave_of))
        self.assertEqual(snapshot(self.root), before)

    def test_existing_host_adapts_actions_but_does_not_verify_fidelity(self):
        before = snapshot(self.root)
        comparison = self.report('compare-project', self.addon, self.host, '--details')
        baseline = self.report('plan-port', self.addon, '--details')
        hosted = self.report('plan-port', self.addon, '--project', self.host, '--details')
        observations = {(row['family'], row.get('id')): row for row in comparison['observations']}
        chip, stylus, visor, biscuit = [observations['item', id_] for id_ in
                                      ('enamelworks:chip', 'enamelworks:stylus', 'enamelworks:visor', ITEM)]
        recipe = observations['recipe', 'enamelworks:tile_recipe']
        tile = observations['block', 'enamelworks:tile']
        for row, status, confidence, evidence in (
            (chip, 'apparent_registration', 'static_call', [{'kind': 'registration_call', 'path': CONTENT, 'line': 10}]),
            (stylus, 'present_resource', 'path_only', [{'kind': 'resource_path', 'path': ITEM_RESOURCE}]),
            (biscuit, 'uncertain_candidate', 'textual_only', [{'kind': 'java_literal', 'path': MANUAL}]),
            (tile, 'missing_or_unobserved', 'none', []),
        ):
            self.assertEqual((row['status'], row['confidence'], row['verification'], row['evidence']),
                             (status, confidence, 'not_run', evidence))
        self.assertEqual(visor['evidence'], [{'kind': 'registration_call', 'path': CONTENT, 'line': line}
                                           for line in (11, 12)])
        self.assertEqual(recipe['evidence'], [{'kind': 'duplicate_host_resource', 'path': f'{root}/{RECIPE}'}
                                             for root in ('src/generated/main/resources', 'src/main/resources')])
        self.assertEqual(comparison['existing_keys'], sorted([chip['key'], stylus['key']]))
        self.assertEqual(comparison['conflict_keys'], sorted([recipe['key'], visor['key']]))
        self.assertEqual(hosted['conflict_keys'], comparison['conflict_keys'])
        self.assertEqual(set(comparison['pending_keys']), set(baseline['work']) - set(comparison['existing_keys']))
        self.assertEqual(hosted['project']['summary'], comparison['summary'])
        self.assertEqual(hosted['constraints'], baseline['constraints'])
        self.assertEqual(hosted['cycles'], baseline['cycles'])
        self.assertTrue(baseline['held'].items() <= hosted['held'].items())
        hosted_wave = {key: index for index, wave in enumerate(hosted['frontiers']) for key in wave}
        press = observations['recipe', 'enamelworks:press_tile']['key']
        self.assertLess(hosted_wave[chip['key']], hosted_wave[press])
        for row in chip, stylus:
            key = row['key']
            self.assertEqual(baseline['work'][key]['action'], 'implement')
            self.assertEqual(hosted['work'][key]['action'], 'review_validate_existing')
            self.assertEqual(hosted['work'][key]['status'], baseline['work'][key]['status'])
            self.assertIn(key, baseline['implementation_families']['item'])
            self.assertNotIn(key, hosted['implementation_families'].get('item', []))
        self.assertEqual(hosted['work'][biscuit['key']]['action'], baseline['work'][biscuit['key']]['action'])
        for row in recipe, visor:
            key = row['key']
            self.assertEqual((row['status'], row['verification']), ('conflict', 'not_run'))
            self.assertEqual(hosted['work'][key]['action'], 'resolve_project_conflict')
            self.assertEqual(hosted['held'][key], {'reason': 'host_conflict', 'waiting_on': []})
        self.assertEqual(snapshot(self.root), before)
