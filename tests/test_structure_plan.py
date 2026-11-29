import gzip
import io
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

from bedrock_port.planner import plan_addon
from tests.fixtures import _bytes, _pack, _uuid, _zip
from tests.structure_fixture import build, encode_structure


class StructurePlanTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)

    def write(self, relative, value):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(_bytes(value))
        return path

    def snapshot(self):
        return {path.relative_to(self.root).as_posix(): path.read_bytes()
                for path in self.root.rglob('*') if path.is_file()}

    def cli(self, *args):
        return subprocess.run([sys.executable, '-B', '-m', 'bedrock_port', *map(str, args)],
                              text=True, encoding='utf-8', capture_output=True)

    def inspect(self, path, *args):
        before = self.snapshot()
        result = self.cli('inspect', path, *args)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual((result.returncode, result.stderr), (0, ''), result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(result.stdout, json.dumps(report, indent=2, sort_keys=True) + '\n')
        return report

    def test_batch_archive_reports_rotated_sibling_and_rejects_bad_palette_and_layer(self):
        source = build(self.root)
        valid = encode_structure((2, 1, 3), [
            ('minecraft:obsidian', {}), ('minecraft:air', {}), ('minecraft:obsidian', {}),
            ('minecraft:bone_block', {'deprecated': False, 'pillar_axis': 'x'}),
            ('minecraft:carved_pumpkin', {'minecraft:cardinal_direction': 'north'}),
        ], {(0, 0, 0): 0, (0, 0, 1): 1, (1, 0, 0): 2, (1, 0, 1): 3, (1, 0, 2): 4})
        unused = encode_structure((1, 1, 1), [('minecraft:obsidian', {}), ('minecraft:air', {'extra': 0})],
                                  {(0, 0, 0): 0})
        layer = encode_structure((1, 1, 1), [('minecraft:obsidian', {})], {(0, 0, 0): 0})
        # Equal-sized one-cell integer lists; replacing the second layer index leaves valid NBT.
        layer = layer.replace(b'\x03\x01\0\0\0\xff\xff\xff\xff', b'\x03\x01\0\0\0\0\0\0\0')
        files = {p.relative_to(source).as_posix(): p.read_bytes() for p in source.rglob('*') if p.is_file()}
        files.update({'structures/structure_lab/nested/good.mcstructure': valid,
                      'structures/structure_lab/unused.mcstructure': unused,
                      'structures/structure_lab/layer.mcstructure': layer,
                      'structures/bare.mcstructure': valid,
                      'structures/structure_lab/Upper.mcstructure': valid,
                      'other/ignored.mcstructure': valid})
        inner = io.BytesIO()
        _zip(files, inner)
        archive = self.root / 'packed.mcaddon'
        _zip({'folder/logic.mcpack': inner.getvalue(), 'structures/structure_lab/orphan.mcstructure': valid}, archive)
        report = self.inspect(archive, '--rotation', 90)
        rows = {entry['source'].split('!')[1]: entry for entry in report['entries']}
        self.assertEqual(set(rows), files.keys() - {'manifest.json'})
        prefix = 'structures/structure_lab/'
        good = rows[prefix + 'nested/good.mcstructure']
        self.assertEqual((good['type'], good['id'], good['compatibility'], good['status']),
                         ('structure', 'structure_lab:nested/good', 'automatic', 'planned'))
        self.assertEqual(good['source'], 'folder/logic.mcpack!' + prefix + 'nested/good.mcstructure')
        self.assertEqual({k: good['data'][k] for k in ('source_size', 'size', 'rotation', 'nbt', 'fidelity', 'worldgen')},
                         {'source_size': [2, 1, 3], 'size': [3, 1, 2], 'rotation': 90, 'nbt': 'encoded',
                          'fidelity': 'not_verified', 'worldgen': 'out_of_scope'})
        self.assertEqual([row['id'] for row in good['data']['dependencies']], [
            'minecraft:obsidian', 'minecraft:air', 'minecraft:bone_block', 'minecraft:carved_pumpkin'])
        for name, size in (('axis_sample', [4, 2, 3]), ('nested/stone_sample', [2, 1, 1])):
            entry = rows[prefix + name + '.mcstructure']
            self.assertEqual((entry['id'], entry['compatibility'], entry['status']),
                             ('structure_lab:' + name, 'automatic', 'planned'))
            self.assertEqual((entry['data']['size'], entry['data']['nbt']), (size, 'encoded'))
            self.assertIn({'id': 'minecraft:stone', 'status': 'automatic', 'java_id': 'minecraft:stone'},
                          entry['data']['dependencies'])
        for name, compatibility, reason in (
                ('unused', 'manual', 'block_palette[1]: minecraft:air: expected no states'),
                ('missing_dependency', 'manual', 'block_palette[0]: structure_lab:missing_block: no block definition'),
                ('layer', 'unsupported', 'secondary block layer is not empty at offset 0'),
                ('malformed', 'unsupported', 'truncated NBT'),
                ('Upper', 'unsupported', 'invalid Java structure path: structures/structure_lab/Upper.mcstructure')):
            entry = rows[prefix + name + '.mcstructure']
            self.assertEqual((entry['compatibility'], entry['status'], entry['reason'], entry['data']['nbt']),
                             (compatibility, 'unsupported', reason, 'not_encoded'))
        self.assertEqual(rows[prefix + 'unused.mcstructure']['data']['dependencies'], [
            {'id': 'minecraft:obsidian', 'status': 'automatic', 'java_id': 'minecraft:obsidian'},
            {'id': 'minecraft:air', 'status': 'manual', 'reason': 'minecraft:air: expected no states'},
        ])
        self.assertEqual(rows['structures/bare.mcstructure']['reason'],
                         'invalid Java structure path: structures/bare.mcstructure')
        self.assertEqual(rows['other/ignored.mcstructure']['reason'], 'unsupported data content: other')
        self.assertEqual(report['compatibility_totals'], {'automatic': 3, 'manual': 2, 'unsupported': 5})
        planned, = (entry for entry in plan_addon(archive, rotation=90).planned if entry.id == good['id'])
        self.assertEqual(planned.report(), good)
        expected = (b'\x0a\0\0\x03\0\x0bDataVersion' + struct.pack('>i', 5023)
                    + b'\x09\0\x04size\x03' + struct.pack('>iiii', 3, 3, 1, 2)
                    + b'\x09\0\x07palette\x0a' + struct.pack('>i', 4))
        for name, property_ in ((b'minecraft:obsidian', None), (b'minecraft:air', None),
                                (b'minecraft:bone_block', (b'axis', b'z')),
                                (b'minecraft:carved_pumpkin', (b'facing', b'east'))):
            expected += b'\x08\0\x04Name' + struct.pack('>H', len(name)) + name
            if property_:
                key, value = property_
                expected += (b'\x0a\0\x0aProperties\x08' + struct.pack('>H', len(key)) + key
                             + struct.pack('>H', len(value)) + value + b'\0')
            expected += b'\0'
        expected += b'\x09\0\x06blocks\x0a' + struct.pack('>i', 5)
        for x, z, index in ((0, 1, 3), (1, 0, 1), (1, 1, 2), (2, 0, 0), (2, 1, 0)):
            expected += (b'\x09\0\x03pos\x03' + struct.pack('>iiii', 3, x, 0, z)
                         + b'\x03\0\x05state' + struct.pack('>i', index) + b'\0')
        expected += b'\x09\0\x08entities\x0a\0\0\0\0\0'
        self.assertEqual(gzip.decompress(planned.structure_nbt), expected)

    def test_pack_visible_custom_blocks_require_successful_registration(self):
        bp, rp = _pack('art', 'Art Lab', 100, extra=True)
        plain, _ = _pack('plain', 'Plain Lab', 200, extra=False)
        linked, _ = _pack('linked', 'Linked Lab', 300, extra=False)
        plain['manifest.json']['dependencies'] = []
        linked['manifest.json']['dependencies'] = [{'uuid': _uuid(100), 'version': [1, 0, 0]}]
        stair = json.loads(json.dumps(bp['blocks/tile.json']))
        stair['minecraft:block']['description'] = {'identifier': 'art:step', 'traits': {
            'minecraft:placement_direction': {'enabled_states': ['minecraft:cardinal_direction']},
        }}
        bp['blocks/step.json'] = stair
        for pack, pack_files in (('bp', bp), ('rp', rp), ('linked', linked), ('plain', plain)):
            for name, data in pack_files.items():
                if name == 'manifest.json' or pack in ('bp', 'rp'):
                    self.write(f'{pack}/{name}', data)
        for pack, name, block in (('linked', 'tile', 'tile'), ('plain', 'invisible', 'tile'),
                                  ('linked', 'broken', 'marked'), ('linked', 'manual', 'step'),
                                  ('linked', 'missing', 'missing'), ('linked', 'item', 'chip')):
            self.write(f'{pack}/structures/art/{name}.mcstructure', encode_structure(
                (1, 1, 1), [(f'art:{block}', {})], {(0, 0, 0): 0}))
        report = self.inspect(self.root)
        rows = {entry['id']: entry for entry in report['entries'] if entry['type'] == 'structure'}
        self.assertEqual(set(rows), {f'art:{name}' for name in ('tile', 'invisible', 'broken', 'manual', 'missing', 'item')})
        for source, block, status, compatibility in (
                ('tile', 'tile', 'automatic', 'automatic'), ('invisible', 'tile', 'missing', 'manual'),
                ('broken', 'marked', 'unsupported', 'unsupported'), ('manual', 'step', 'manual', 'manual'),
                ('missing', 'missing', 'missing', 'manual'), ('item', 'chip', 'missing', 'manual')):
            row = rows[f'art:{source}']
            dep, = row['data']['dependencies']
            self.assertEqual((row['compatibility'], dep['id'], dep['status']), (compatibility, f'art:{block}', status))
            if source == 'tile':
                self.assertEqual((row['status'], dep['java_id'], row['data']['rotation']), ('planned', 'art:tile', 0))
            else:
                self.assertEqual((row['status'], row['data']['nbt']), ('unsupported', 'not_encoded'))
                self.assertIn(dep['reason'], row['reason'])
        self.assertIn('not visible', rows['art:invisible']['reason'])
        self.assertIn('components: tag:marked', rows['art:broken']['reason'])

    def test_collisions_and_pack_guards_leave_valid_siblings(self):
        raw = encode_structure((1, 1, 1), [('minecraft:obsidian', {})], {(0, 0, 0): 0})
        for pack, number, kind in (('a', 100, 'data'), ('b', 200, 'data'), ('script', 300, 'data'),
                                   ('art', 400, 'resources')):
            bp, rp = _pack('lab', 'Lab', number, extra=False)
            manifest = (bp if kind == 'data' else rp)['manifest.json']
            manifest.pop('dependencies', None)
            if pack == 'script':
                manifest['modules'].append({'type': 'script'})
            self.write(f'{pack}/manifest.json', manifest)
        for pack, name in (('a', 'same'), ('b', 'same'), ('a', 'nested'), ('b', 'nested.nbt/inside'),
                           ('a', 'good'), ('script', 'guarded'), ('art', 'good')):
            self.write(f'{pack}/structures/lab/{name}.mcstructure', raw)
        report = self.inspect(self.root)
        self.assertEqual(report['compatibility_totals'], {'automatic': 1, 'manual': 0, 'unsupported': 6})
        for row in report['entries']:
            name = row['source']
            if name.startswith('script/'):
                self.assertEqual(row['reason'], 'unsupported manifest module: script')
            elif name.startswith('art/'):
                self.assertEqual(row['reason'], 'unsupported resources content: structures')
            elif name.endswith('/good.mcstructure'):
                self.assertEqual((row['status'], row['id']), ('planned', 'lab:good'))
            else:
                self.assertEqual(row['status'], 'unsupported')
                self.assertIn('conflicting Java structure output', row['reason'])

    def test_convert_emits_and_regenerates_only_supported_templates(self):
        source = build(self.root)
        template = self.write('structure-lab/structures/structure_lab/nested/supported.mcstructure', encode_structure(
            (2, 1, 3), [('minecraft:obsidian', {})], {(0, 0, 1): 0, (1, 0, 2): 0}))
        destination = self.root / 'java'
        generated = destination / 'src/generated/main/resources/data/structure_lab/structure'
        instances = (destination / 'src/generated/gametest/resources/data/bedrock_port_gametest/test_instance'
                     / 'structure/structure_lab')
        stone_templates = {'axis_sample', 'nested/stone_sample'}
        names = stone_templates | {'nested/supported'}
        before = {path: data for path, data in self.snapshot().items() if path.startswith('structure-lab/')}
        report = self.inspect(source, '--rotation', 270)
        result = self.cli('convert', source, destination, '--rotation', 270)
        self.assertEqual((result.returncode, result.stderr), (0, ''), result.stderr)
        converted = json.loads(result.stdout)
        self.assertEqual(result.stdout, json.dumps(converted, indent=2, sort_keys=True) + '\n')
        self.assertEqual(converted['inventory'], report)
        self.assertEqual(converted['counts'], {'planned': 3, 'emitted': 3, 'unsupported': 2})
        inventory = {row['id']: row['data'] for row in converted['inventory']['entries']}
        self.assertEqual(converted['emitted'], [
            {'type': 'structure', 'id': 'structure_lab:' + name,
             'placement_validation': {'status': 'not_run',
                                      'game_test': f'bedrock_port_gametest:structure/structure_lab/{name}/-place'}}
            for name in sorted(names)
        ])
        for name in names:
            data = inventory['structure_lab:' + name]
            self.assertEqual((data['nbt'], data['fidelity'], data['worldgen']),
                             ('encoded', 'not_verified', 'out_of_scope'))
        self.assertEqual({path.relative_to(generated).as_posix() for path in generated.rglob('*.nbt')},
                         {name + '.nbt' for name in names})
        self.assertEqual({path.relative_to(instances).as_posix() for path in instances.rglob('*.json')},
                         {name + '/-place.json' for name in names})
        for entry in plan_addon(source, rotation=270).planned:
            name = entry.id.split(':', 1)[1]
            self.assertEqual((generated / (name + '.nbt')).read_bytes(), entry.structure_nbt)
        snapshot = self.snapshot()
        repeated = self.cli('convert', source, destination, '--rotation', 270)
        self.assertEqual((repeated.returncode, repeated.stdout, repeated.stderr), (0, result.stdout, ''))
        self.assertEqual(self.snapshot(), snapshot)
        template.write_bytes(b'\x0a\0\0\x03')
        updated = self.cli('convert', source, destination, '--rotation', 270)
        self.assertEqual((updated.returncode, updated.stderr), (0, ''), updated.stderr)
        updated_report = json.loads(updated.stdout)
        self.assertEqual(updated.stdout, json.dumps(updated_report, indent=2, sort_keys=True) + '\n')
        self.assertEqual(updated_report['counts'], {'planned': 2, 'emitted': 2, 'unsupported': 3})
        self.assertEqual(updated_report['emitted'], [row for row in converted['emitted']
                                                     if row['id'].split(':', 1)[1] in stone_templates])
        self.assertEqual({path.relative_to(generated).as_posix() for path in generated.rglob('*.nbt')},
                         {name + '.nbt' for name in stone_templates})
        self.assertEqual({path.relative_to(instances).as_posix() for path in instances.rglob('*.json')},
                         {name + '/-place.json' for name in stone_templates})
        before[template.relative_to(self.root).as_posix()] = b'\x0a\0\0\x03'
        self.assertEqual({path: data for path, data in self.snapshot().items() if path.startswith('structure-lab/')},
                         before)

    def test_cli_rejects_non_quarter_turn_without_writing(self):
        source = build(self.root)
        before = self.snapshot()
        for command, args, positional in (('inspect', (source,), 'input'),
                                          ('convert', (source, self.root / 'out'), 'input output')):
            with self.subTest(command=command):
                help_result = self.cli(command, '--help')
                self.assertEqual((help_result.returncode, help_result.stderr), (0, ''))
                usage = help_result.stdout.split('\n\n', 1)[0]
                self.assertIn(f'{command} [-h] [--rotation {{0,90,180,270}}] {positional}', ' '.join(usage.split()))
                result = self.cli(command, *args, '--rotation', 45)
                self.assertEqual((result.returncode, result.stdout), (2, ''))
                prog = usage.split(' [-h]', 1)[0].removeprefix('usage: ')
                diagnostic = f'{usage}\n{prog}: error: argument --rotation: invalid choice: '
                # Python 3.14 quotes integer choices; 3.11–3.13 print them unquoted.
                self.assertIn(result.stderr, (diagnostic + '45 (choose from 0, 90, 180, 270)\n',
                                              diagnostic + "'45' (choose from '0', '90', '180', '270')\n"))
                self.assertEqual(self.snapshot(), before)
                self.assertFalse((self.root / 'out').exists())
