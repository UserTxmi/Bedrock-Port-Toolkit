import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from bedrock_port.__main__ import main
from tests.fixtures import build


class PortCliTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.source, self.archive = build(self.root)
        self.host = self.root / 'host'
        self.host.mkdir()
        (self.host / 'fabric.mod.json').write_text('{"schemaVersion":1,"id":"fixture","version":"1"}',
                                                   encoding='utf-8')

    def cli(self, *args):
        return subprocess.run([sys.executable, '-B', '-m', 'bedrock_port', *map(str, args)],
                              text=True, encoding='utf-8', capture_output=True)

    def snapshot(self):
        return {p.relative_to(self.root).as_posix(): p.read_bytes() if p.is_file() else None
                for p in self.root.rglob('*')}

    def report(self, *args):
        result = self.cli(*args)
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        doc = json.loads(result.stdout)
        self.assertEqual(result.stdout, json.dumps(doc, indent=2, sort_keys=True) + '\n')
        return doc

    def test_capabilities_indexes_current_syntax_and_limits(self):
        report = self.report('capabilities')
        self.assertEqual(report, self.report('capabilities'))
        self.assertEqual(set(report['commands']), {
            'capabilities', 'inspect', 'plan-port', 'compare-project', 'convert', 'export-structures',
            'export-models', 'export-animations', 'generate-entity', 'export-behaviors', 'generate-mob',
            'analyze-scripts', 'generate-mechanic', 'export-callback', 'plan-integration', 'stage-integration',
        })
        filtered = self.report('capabilities', '--family', 'planning')
        self.assertEqual(filtered['families'], {'planning': ['plan-port']})
        self.assertEqual(filtered['commands'], {'plan-port': report['commands']['plan-port']})
        self.assertIn('plan-port INPUT [--project HOST] [--priority {impact,family,lexical}] [--details] [--family FAMILY]',
                      filtered['commands']['plan-port']['syntax'])
        self.assertIn('limits', report['commands']['export-animations'])
        for command in ('capabilities', 'inspect', 'plan-port', 'compare-project'):
            result = self.cli(command, '--help')
            self.assertEqual((result.returncode, result.stderr), (0, ''))
            self.assertIn('--family FAMILY', result.stdout)

    def test_capabilities_distinguishes_inventory_and_schedule_limits(self):
        from bedrock_port import port_inventory, port_relations, port_schedule

        commands = self.report('capabilities')['commands']
        inventory = (f'Inventory: {port_inventory._MAX_NODES:,} source nodes and '
                     f'{port_relations._MAX_RELATIONS:,} relationships (including unresolved requirements).')
        schedule = (f'Scheduler: {port_schedule._MAX_NODES:,} nodes or host observations; '
                    f'{port_schedule._MAX_EDGES:,} edges.')
        impact = (f'{port_schedule._IMPACT_PER_NODE:,} edge visits per traversal and '
                  f'{port_schedule._IMPACT_TOTAL:,} total')
        for command in ('inspect', 'plan-port', 'compare-project'):
            with self.subTest(command=command):
                limits = commands[command]['limits']
                self.assertIn(inventory, limits)
                if command == 'plan-port':
                    self.assertIn(schedule, limits)
                    self.assertIn(impact, limits)
                else:
                    self.assertNotIn('Scheduler:', limits)

    def test_unified_inspect_is_deterministic_and_filter_keeps_cross_family_edges(self):
        before = self.snapshot()
        details = self.report('inspect', self.archive, '--unified', '--details')
        self.assertEqual(details, self.report('inspect', self.archive, '--unified', '--details'))
        self.assertIn('texture', {row['family'] for row in details['nodes']})
        self.assertIn('recipe', {row['family'] for row in details['nodes']})
        compact = self.report('inspect', self.archive, '--unified')
        self.assertNotIn('nodes', compact)
        self.assertIn('nodes', compact['omitted'])
        self.assertTrue(compact['limitations'])
        filtered = self.report('inspect', self.archive, '--unified', '--details', '--family', 'recipe')
        selected = {row['key'] for row in details['nodes'] if row['family'] == 'recipe'}
        self.assertEqual({row['key'] for row in filtered['nodes']}, selected)
        self.assertEqual(filtered['edges'], [edge for edge in details['edges']
                         if {edge['prerequisite'], edge['dependent']} & selected])
        nodes = {row['key'] for row in details['nodes']}
        hidden = {edge['prerequisite'] for edge in filtered['edges']} - selected
        self.assertTrue(hidden)
        self.assertLessEqual(hidden, nodes)
        self.assertEqual(self.snapshot(), before)

    def test_compare_and_plan_adapt_to_host_without_dropping_prerequisites(self):
        java = self.host / 'src/main/java/Register.java'
        java.parent.mkdir(parents=True)
        java.write_text('Registry.register(BuiltInRegistries.ITEM,"claylab:chip",chip);', encoding='utf-8')
        block = self.source / 'Logic/blocks/tile.json'
        definition = json.loads(block.read_bytes())
        definition['minecraft:block']['components']['minecraft:loot'] = 'loot_tables/tile.json'
        block.write_text(json.dumps(definition), encoding='utf-8')
        loot = self.source / 'Logic/loot_tables/tile.json'
        loot.parent.mkdir()
        loot.write_text('{"pools":[{"rolls":1,"entries":[{"type":"item","name":"claylab:chip"}]}]}',
                        encoding='utf-8')
        before = self.snapshot()
        comparison = self.report('compare-project', self.source, self.host, '--details')
        self.assertEqual(comparison, self.report('compare-project', self.source, self.host, '--details'))
        chip, = comparison['existing_keys']
        observed = {row['key']: row for row in comparison['observations']}
        self.assertEqual((observed[chip]['id'], observed[chip]['status'], observed[chip]['verification']),
                         ('claylab:chip', 'apparent_registration', 'not_run'))
        compact_compare = self.report('compare-project', self.source, self.host)
        self.assertIn('observations', compact_compare['omitted'])
        self.assertNotIn('observations', compact_compare)
        self.assertIn('Unobserved does not mean absent', compact_compare['scan_limits'])
        comparison_items = self.report('compare-project', self.source, self.host, '--details', '--family', 'item')
        self.assertEqual(comparison_items['observations'], [observed[chip]])
        self.assertEqual(self.snapshot(), before)

        baseline = self.report('plan-port', self.source, '--details', '--priority', 'lexical')
        compact_plan = self.report('plan-port', self.source)
        self.assertIn('constraints', compact_plan['omitted'])
        self.assertTrue(compact_plan['limitations'])
        deps = [edge for edge in baseline['constraints']['implementation'] if edge['prerequisite'] == chip]
        self.assertTrue(deps)
        hosted = self.report('plan-port', self.source, '--project', self.host, '--details')
        self.assertEqual(hosted['work'][chip]['action'], 'review_validate_existing')
        self.assertEqual(hosted['constraints'], baseline['constraints'])
        wave = {key: index for index, row in enumerate(hosted['frontiers']) for key in row}
        for edge in deps:
            self.assertLess(wave[chip], wave[edge['dependent']])
        recipes = self.report('plan-port', self.source, '--project', self.host, '--details', '--family', 'recipe')
        self.assertNotIn(chip, recipes['work'])
        self.assertTrue(set(recipes['work']))
        self.assertTrue(any(edge in recipes['constraints']['implementation'] for edge in deps))
        for index, row in enumerate(hosted['frontiers']):
            self.assertEqual(recipes['frontiers'][index], [key for key in row if key in recipes['work']])
        self.assertEqual(self.snapshot(), before)

        java.write_text(java.read_text(encoding='utf-8') * 2, encoding='utf-8')
        before = self.snapshot()
        comparison = self.report('compare-project', self.source, self.host, '--details')
        self.assertEqual(comparison['conflict_keys'], [chip])
        self.assertEqual(comparison['existing_keys'], [])
        conflicted = self.report('plan-port', self.source, '--project', self.host, '--details')
        self.assertEqual(conflicted, self.report('plan-port', self.source, '--project', self.host, '--details'))
        self.assertEqual(conflicted['constraints'], baseline['constraints'])
        self.assertEqual(conflicted['work'][chip]['status'], baseline['work'][chip]['status'])
        self.assertEqual(conflicted['work'][chip]['action'], 'resolve_project_conflict')
        self.assertEqual(conflicted['held'][chip]['reason'], 'host_conflict')
        scheduled = {key for row in conflicted['frontiers'] for key in row}
        self.assertNotIn(chip, scheduled)
        direct = {edge['dependent'] for edge in deps}
        transitive = [edge for edge in baseline['constraints']['implementation']
                      if edge['prerequisite'] in direct and edge['dependent'] not in direct]
        self.assertTrue(transitive)
        for edge in deps + transitive:
            self.assertNotIn(edge['dependent'], scheduled)
            self.assertIn(edge['prerequisite'], conflicted['held'][edge['dependent']]['waiting_on'])
        self.assertEqual(self.snapshot(), before)

    def test_host_plan_opens_source_archive_once(self):
        before = self.snapshot()
        original = Path.open
        reads = []

        def track(path, *args, **kwargs):
            if path == self.archive:
                reads.append(path)
            return original(path, *args, **kwargs)

        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(Path, 'open', track), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                result = main(['plan-port', str(self.archive), '--project', str(self.host), '--details'])
            except SystemExit as exc:
                result = exc.code
        self.assertEqual((result, stderr.getvalue(), reads), (0, '', [self.archive]))
        doc = json.loads(stdout.getvalue())
        self.assertEqual(stdout.getvalue(), json.dumps(doc, indent=2, sort_keys=True) + '\n')
        self.assertTrue(doc['work'])
        self.assertEqual(self.snapshot(), before)

    def test_errors_preserve_source_and_host(self):
        bad_source = self.root / 'invalid'
        bad_source.mkdir()
        bad_host = self.root / 'not-a-project'
        bad_host.mkdir()
        before = self.snapshot()
        for args, message in (
            (('inspect', bad_source, '--unified'), 'no manifest.json found'),
            (('plan-port', bad_source), 'no manifest.json found'),
            (('compare-project', self.source, bad_host),
             'expected a Fabric project with fabric.mod.json at the root or under src'),
            (('capabilities', '--family', 'unknown'), "unknown capability family: 'unknown'"),
        ):
            with self.subTest(args=args):
                result = self.cli(*args)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (1, '', f'error: {message}\n'))
        for flags, message in (
            (('--details',), '--details and --family require --unified'),
            (('--family', 'item'), '--details and --family require --unified'),
            (('--unified', '--summary'), '--unified cannot be used with --summary or --rotation'),
            (('--unified', '--rotation', '0'), '--unified cannot be used with --summary or --rotation'),
        ):
            with self.subTest(flags=flags):
                result = self.cli('inspect', self.source, *flags)
                help_usage = self.cli('inspect', '--help').stdout.split('\n\n', 1)[0]
                prog = help_usage.splitlines()[0].removeprefix('usage: ').split(' [-h]', 1)[0]
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (2, '', f'{help_usage}\n{prog}: error: {message}\n'))
        self.assertEqual(self.snapshot(), before)

    def test_legacy_rotation_and_summary_are_still_available(self):
        before = self.snapshot()
        legacy = self.cli('inspect', self.source, '--rotation', '90')
        self.assertEqual((legacy.returncode, legacy.stderr), (0, ''))
        doc = json.loads(legacy.stdout)
        self.assertEqual(legacy.stdout, json.dumps(doc, indent=2, sort_keys=True) + '\n')
        self.assertEqual(doc['compatibility_totals'], {'automatic': 3, 'manual': 0, 'unsupported': 0})
        summary = self.cli('inspect', self.source, '--summary', '--rotation', '90')
        self.assertEqual((summary.returncode, summary.stderr), (0, ''))
        self.assertIn('Total analyzed entries: 3\n', summary.stdout)
        self.assertRegex(summary.stdout, r'Analysis duration: \d+\.\d{3} s\n$')
        self.assertEqual(self.snapshot(), before)
