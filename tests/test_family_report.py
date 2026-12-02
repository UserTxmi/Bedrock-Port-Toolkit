import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from bedrock_port.family_report import family_report
from bedrock_port.reader import InputError
from tests.fixtures import _png


MAIN = '00000000-0000-4000-8000-000000000010'
OTHER = '00000000-0000-4000-8000-000000000020'


class FamilyReportTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name) / 'input'
        self.pack('logic', MAIN)

    def put(self, path, document):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(document, bytes):
            target.write_bytes(document)
        else:
            target.write_text(document if isinstance(document, str) else json.dumps(document), encoding='utf-8')

    def pack(self, name, uuid, *, dependencies=(), scripted=False, kind='data'):
        modules = [{'type': kind, 'uuid': uuid[:-1] + '1', 'version': [1, 0, 0]}]
        links = [{'uuid': key, 'version': [1, 0, 0]} for key in dependencies]
        if scripted:
            modules.append({'type': 'script', 'language': 'javascript', 'entry': 'scripts/main.js',
                            'uuid': uuid[:-1] + '2', 'version': [1, 0, 0]})
            links.append({'module_name': '@minecraft/server', 'version': '2.0.0'})
        self.put(f'{name}/manifest.json', {'format_version': 2,
                 'header': {'name': name, 'description': name, 'uuid': uuid, 'version': [1, 0, 0],
                            'min_engine_version': [1, 21, 0]}, 'modules': modules, 'dependencies': links})

    def definition(self, path, kind, identifier, **body):
        self.put(path, {'format_version': '1.21.20', f'minecraft:{kind}': {
            'description': {'identifier': identifier}, **body}})

    def recipe(self, name, item, *, unlock=None):
        body = dict(tags=['crafting_table'], ingredients=[{'item': 'minecraft:stick'}], result={'item': item})
        if unlock is not None:
            body['unlock'] = unlock
        self.definition(f'logic/recipes/{name}.json', 'recipe_shapeless', f'craft:{name}', **body)

    def contents(self):
        return {path.relative_to(self.root).as_posix(): path.read_bytes()
                for path in self.root.rglob('*') if path.is_file()}

    def test_exact_selection_preserves_occurrences_and_matches_archive(self):
        self.pack('other', OTHER)
        self.definition('logic/items/first.json', 'item', 'craft:piece', components={})
        self.definition('logic/items/second.json', 'item', 'craft:piece', components={})
        self.definition('other/items/first.json', 'item', 'craft:piece', components={})
        self.definition('logic/items/next.json', 'item', 'craft:piece_extra', components={})
        self.assertEqual(len(family_report(self.root, 'item')['primary']), 4)
        before = self.contents()
        archive = self.root.parent / 'input.mcaddon'
        with zipfile.ZipFile(archive, 'w') as stream:
            for path, data in reversed(list(before.items())):
                stream.writestr(path, data)
        ids = ('craft:piece', 'craft:missing', 'craft:piece')
        report = family_report(self.root, 'item', ids)
        self.assertEqual(report, family_report(archive, 'item', ids))
        self.assertEqual(report, family_report(self.root, 'item', reversed(ids)))
        self.assertEqual(self.contents(), before)
        self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)
        self.assertEqual(report['selection']['unmatched_ids'], ['craft:missing'])
        self.assertEqual({(row['pack_uuid'], row['path']) for row in report['primary']}, {
            (MAIN, 'items/first.json'), (MAIN, 'items/second.json'), (OTHER, 'items/first.json')})
        self.assertEqual(len({row['key'] for row in report['primary']}), 3)

    def test_proven_incoming_links_keep_purpose_and_declarations(self):
        self.definition('logic/items/object.json', 'item', 'craft:target', components={
            'minecraft:block_placer': {'block': 'craft:wall'}})
        self.definition('logic/items/wall.json', 'item', 'craft:wall', components={})
        self.definition('logic/blocks/wall.json', 'block', 'craft:wall', components={
            'minecraft:loot': 'loot_tables/pool.json', 'minecraft:collision_box': False})
        self.recipe('result', 'craft:target')
        self.recipe('unlock', 'minecraft:stick', unlock=[{'item': 'craft:target'}])
        self.recipe('unused', 'minecraft:stick')
        self.put('logic/loot_tables/pool.json', {'pools': [{'entries': [{'type': 'item', 'name': 'craft:target'}]}]})
        self.put('logic/else/note.txt', 'craft:wall craft:target')
        report = family_report(self.root, 'item', ('craft:target',))
        root, = report['primary']
        self.assertEqual({row['path'] for row in report['related']}, {
            'blocks/wall.json', 'recipes/result.json', 'recipes/unlock.json', 'loot_tables/pool.json'})
        links = {link['purpose']: link for link in report['links']}
        for purpose in ('block_placement', 'recipe_result', 'recipe_unlock', 'loot_entry'):
            self.assertIn(purpose, links)
            self.assertIn(root['key'], (links[purpose]['from'], links[purpose]['to']))
            self.assertEqual(links[purpose]['locator']['pack_uuid'], MAIN)
        self.assertEqual(links['block_placement']['from'], root['key'])
        self.assertEqual(links['recipe_unlock']['phase'], 'validation')
        self.assertEqual(links['loot_entry']['phase'], 'validation')
        place, = [row for row in report['facts'] if row['subject'] == 'block_placer']
        self.assertEqual((place['value'], place['locator']['key']), ('craft:wall', root['key']))
        self.assertFalse({row['subject'] for row in report['facts']} & {'drop', 'no_drops', 'callback_execution'})
        self.assertEqual(report['coverage']['runtime'], 'not_observed')
        block = family_report(self.root, 'block')
        self.assertIn(('loot_link', 'blocks/wall.json'), {(edge['purpose'], edge['locator']['path'])
                                                        for edge in block['links']})
        self.assertEqual({row['path'] for row in block['related']}, {
            'items/object.json', 'recipes/result.json', 'recipes/unlock.json', 'loot_tables/pool.json'})

    def test_shaped_unlock_alternatives_are_validation_evidence(self):
        for name in ('one', 'two', 'result', 'unused'):
            self.definition(f'logic/items/{name}.json', 'item', f'craft:{name}', components={})
        self.definition('logic/recipes/shape.json', 'recipe_shaped', 'craft:shape',
                        tags=['crafting_table'], pattern=['AB'],
                        key={'A': {'item': 'minecraft:stick'}, 'B': {'item': 'minecraft:stone'},
                             'C': {'item': 'craft:unused'}}, result={'item': 'craft:result'},
                        unlock=[{'item': 'craft:one'}, {'item': 'craft:two'}])
        report = family_report(self.root, 'recipe')
        related = {row['key']: row['id'] for row in report['related']}
        self.assertEqual({(related[link['to']], link['purpose'], link['phase']) for link in report['links']}, {
            ('craft:one', 'recipe_unlock', 'validation'), ('craft:two', 'recipe_unlock', 'validation'),
            ('craft:result', 'recipe_result', 'implementation')})
        self.assertEqual({row['value'] for row in report['facts'] if row['subject'] == 'recipe_unlock'},
                         {'craft:one', 'craft:two'})

    def test_unknown_ambiguous_and_outside_visibility_are_not_edges(self):
        for name, identifier in (('one', 'craft:ambiguous'), ('two', 'craft:ambiguous')):
            self.definition(f'logic/items/{name}.json', 'item', identifier, components={})
        self.pack('other', OTHER)
        self.definition('other/items/other.json', 'item', 'craft:invisible', components={})
        self.put('logic/items/opaque.json', '{ unreadable')
        for name in ('ambiguous', 'invisible', 'opaque'):
            self.recipe(name, f'craft:{name}')
        report = family_report(self.root, 'recipe')
        self.assertEqual(report['related'], [])
        self.assertEqual(report['links'], [])
        self.assertEqual({row['target']: row['resolution'] for row in report['unresolved']}, {
            'craft:ambiguous': 'ambiguous', 'craft:invisible': 'unknown', 'craft:opaque': 'unknown',
            'minecraft:stick': 'external'})
        self.assertEqual([row['path'] for row in report['coverage']['unreadable']], ['items/opaque.json'])
        item = family_report(self.root, 'item', ('craft:ambiguous',))
        self.assertEqual(item['related'], [])
        ambiguous, = [row for row in item['unresolved'] if row['target'] == 'craft:ambiguous']
        self.assertEqual(ambiguous['locator']['path'], 'recipes/ambiguous.json')
        self.definition('logic/items/opaque.json', 'item', 'craft:unrelated', components={})
        after = family_report(self.root, 'recipe')
        self.assertEqual({row['target']: row['resolution'] for row in after['unresolved']}['craft:invisible'], 'not_visible')

    def test_model_occurrences_never_share_authored_variant_evidence(self):
        self.put('logic/models/duplicate.geo.json', {'format_version': '1.12.0', 'minecraft:geometry': [
            {'description': {'identifier': 'geometry.equal_name', 'texture_width': 32, 'texture_height': 32},
             'bones': [{'name': 'base', 'pivot': [0, 0, 0], 'cubes': [{'origin': [0, 0, 0], 'size': [5, 6, 7], 'uv': [0, 0]}]}]},
            {'description': {'identifier': 'geometry.equal_name', 'texture_width': 32, 'texture_height': 32},
             'bones': [{'name': 'base', 'pivot': [0, 0, 0], 'cubes': [{'origin': [0, 0, 0], 'size': [8, 6, 7], 'uv': [0, 0]}]}]},
        ]})
        report = family_report(self.root, 'model', ('geometry.equal_name',))
        self.assertEqual(len(report['primary']), 2)
        self.assertEqual({(row['locator']['entry'], tuple(row['value'])) for row in report['facts']
                          if row['subject'] == 'cube_size'}, {
            ('minecraft:geometry[0]', (5, 6, 7)), ('minecraft:geometry[1]', (8, 6, 7))})
        self.assertEqual(report['reuse_candidates'], [])

    def test_patterns_group_equal_scoped_techniques_not_unknown_callbacks(self):
        self.pack('logic', MAIN, scripted=True)
        for name in ('a', 'b', 'different', 'unregistered'):
            self.definition(f'logic/items/{name}.json', 'item', f'craft:{name}',
                            components={f'craft:component_{name}': {}})
        script = ['import { system } from "@minecraft/server";',
                  'system.beforeEvents.startup.subscribe(({ itemComponentRegistry }) => {']
        for name, ticks in (('a', 40), ('b', 40), ('different', 60)):
            script.append(f"itemComponentRegistry.registerCustomComponent('craft:component_{name}', {{"
                          " onConsume(event) { const eater = event.source; if (!eater?.isValid) return;"
                          f" eater.addEffect('minecraft:speed', {ticks}, {{ amplifier: 0 }}); }}, }});")
        self.put('logic/scripts/main.js', '\n'.join([*script, '});']))
        report = family_report(self.root, 'item')
        # Only normalization of a statically validated branch can support equality.
        groups = report['reuse_candidates']
        self.assertEqual(len(groups), 1)
        self.assertEqual({member['id'] for member in groups[0]['members']}, {'craft:a', 'craft:b'})
        self.assertEqual(groups[0]['basis']['action']['duration_ticks'], 40)
        self.assertNotIn('show_particles', groups[0]['basis']['action'])
        self.assertEqual({row['id'] for row in groups[0]['evidence']}, {'craft:component_a', 'craft:component_b'})
        self.assertEqual(groups[0]['scope'], 'static_technique_only')
        proved = family_report(self.root, 'script')
        self.assertEqual({edge['purpose'] for edge in proved['links']}, {'script_registration'})
        self.assertEqual({row['locator']['id'] for row in report['hints']
                          if row['kind'] == 'recognized_script_pattern'},
                         {'craft:component_a', 'craft:component_b', 'craft:component_different'})
        binding = {row['locator']['id']: row['status'] for row in report['manual']
                   if row.get('kind') == 'component_binding'}
        self.assertEqual(binding, {'craft:unregistered': 'blocked'})
        self.assertNotIn('charge', json.dumps(report))
        script.append("itemComponentRegistry.registerCustomComponent('craft:component_opaque', {});")
        self.put('logic/scripts/main.js', '\n'.join([*script, '});']))
        observed = family_report(self.root, 'script')
        site, = [row for row in observed['manual'] if row.get('kind') == 'registration_attempt'
                 and row['component'] == 'craft:component_opaque']
        self.assertEqual((site['status'], site['runtime']), ('observed', 'not_observed'))
        self.assertFalse(any(edge['purpose'] == 'script_registration' for edge in observed['links']))
        self.assertTrue(any(row['resolution'] == 'unproven' for row in observed['unresolved']))

    def test_unreadable_loot_and_truncated_facts_never_become_claims(self):
        self.definition('logic/blocks/block.json', 'block', 'craft:slab', components={
            'minecraft:loot': 'loot_tables/absent.json', 'minecraft:collision_box': False})
        self.put('logic/loot_tables/absent.json', '{ invalid')
        self.recipe('neighbor', 'craft:slab')
        with patch('bedrock_port.family_report._MAX_FACT_BYTES', 0):
            report = family_report(self.root, 'block')
        self.assertEqual(report['facts'], [])
        self.assertTrue(report['coverage']['fact_limit_reached'])
        self.assertEqual([row['path'] for row in report['related']], ['recipes/neighbor.json'])
        finding, = [row for row in report['unresolved'] if row['target'] == 'loot_tables/absent.json']
        self.assertEqual((finding['resolution'], finding['locator']['path']), ('unreadable', 'blocks/block.json'))
        self.assertEqual(report['hints'], [])  # Its identifier does not prove a native slab.

    def test_pillar_hint_requires_validated_traits_and_permutations(self):
        self.pack('art', OTHER, kind='resources')
        self.pack('logic', MAIN, dependencies=(OTHER,), scripted=True)
        self.put('art/textures/terrain_texture.json', {'texture_name': 'atlas.terrain',
                  'texture_data': {'surface': {'textures': 'textures/pillar'}}})
        self.put('art/textures/pillar.png', _png((12, 60, 240)))
        for name, east_faces in (('column', ('east', 'west')), ('conflict', ('east', 'north'))):
            self.definition(f'logic/blocks/{name}.json', 'block', f'craft:{name}',
                 description={'identifier': f'craft:{name}', 'traits': {
                     'minecraft:placement_position': {'enabled_states': ['minecraft:block_face']}}},
                 components={'minecraft:geometry': 'minecraft:geometry.full_block',
                             'minecraft:material_instances': {'*': {'texture': 'surface', 'render_method': 'opaque'}}},
                 permutations=[{'condition': ' || '.join(f"q.block_state('minecraft:block_face') == '{face}'"
                                                         for face in faces),
                                'components': {'minecraft:transformation': {'rotation': rotation}}}
                               for faces, rotation in ((east_faces, [0, 0, 90]), (('north', 'south'), [90, 0, 0]))])
        report = family_report(self.root, 'block')
        self.assertEqual(len(report['hints']), 1, report['primary'])
        hint, = report['hints']
        self.assertEqual((hint['locator']['id'], hint['candidate_class'], hint['runtime']),
                         ('craft:column', 'RotatedPillarBlock', 'not_observed'))
        self.assertEqual(hint['status'], 'partial')
        self.assertEqual(hint['basis'], 'declarative_only')
        self.assertEqual(report['reuse_candidates'], [])
        conflict, = [row for row in report['primary'] if row['id'] == 'craft:conflict']
        self.assertIn('block_face north does not rotate the pillar to the supported axis', conflict['standalone_reason'])

    def test_proven_placement_is_pack_visible_and_does_not_depend_on_item_name(self):
        self.pack('other', OTHER)
        self.definition('other/blocks/one.json', 'block', 'craft:block', components={})
        self.definition('logic/items/unrelated_name.json', 'item', 'craft:item', components={
            'minecraft:block_placer': {'block': 'craft:block'}})
        blocked = family_report(self.root, 'item')
        self.assertEqual(blocked['links'], [])
        self.assertEqual([(row['target'], row['resolution']) for row in blocked['unresolved']],
                         [('craft:block', 'not_visible')])
        self.pack('logic', MAIN, dependencies=(OTHER,))
        resolved = family_report(self.root, 'item')
        related, = resolved['related']
        self.assertEqual((related['pack_uuid'], related['path']), (OTHER, 'blocks/one.json'))
        self.definition('logic/blocks/collision.json', 'block', 'craft:block', components={})
        ambiguous = family_report(self.root, 'item')
        self.assertEqual((ambiguous['links'], ambiguous['related']), ([], []))
        self.assertEqual([(row['target'], row['resolution']) for row in ambiguous['unresolved']],
                         [('craft:block', 'ambiguous')])

    def test_shared_inventory_retains_existing_recipe_and_loot_projection(self):
        from bedrock_port.port_inventory import unified_inventory

        self.definition('logic/items/test.json', 'item', 'craft:test', components={})
        self.recipe('previous', 'craft:test')
        self.definition('logic/blocks/owner.json', 'block', 'craft:owner', components={
            'minecraft:loot': 'loot_tables/unreadable.json'})
        self.put('logic/loot_tables/unreadable.json', '{ invalid')
        baseline = unified_inventory(self.root)
        family_report(self.root, 'recipe')
        self.assertEqual(baseline, unified_inventory(self.root))
        paths = {row['key']: row['path'] for row in baseline['nodes']}
        self.assertEqual([(paths[edge['prerequisite']], paths[edge['dependent']], edge['evidence']['field'])
                          for edge in baseline['edges']], [
            ('blocks/owner.json', 'loot_tables/unreadable.json', 'components.minecraft:loot'),
            ('items/test.json', 'recipes/previous.json', 'result'),
        ])

    def test_selection_and_snapshot_limits_are_not_silent(self):
        self.recipe('only', 'minecraft:stick')
        empty = family_report(self.root, 'block')
        self.assertEqual((empty['status'], empty['primary'], empty['related']), ('no_match', [], []))
        with self.assertRaisesRegex(InputError, 'unknown family'):
            family_report(self.root, 'unsupported')
        with self.assertRaisesRegex(InputError, 'invalid ID selector'):
            family_report(self.root, 'recipe', ('craft:*',))
        with self.assertRaisesRegex(InputError, '128 ID selectors'):
            family_report(self.root, 'recipe', ('craft:only' for _ in range(129)))
        with patch('bedrock_port.port_inventory._MAX_NODES', 0):
            with self.assertRaisesRegex(InputError, 'inventory exceeds 0 reference nodes'):
                family_report(self.root, 'item', ('craft:no_match',))
        with patch('bedrock_port.port_relations._MAX_RELATIONS', 0):
            with self.assertRaisesRegex(InputError, 'inventory exceeds 0 relationships'):
                family_report(self.root, 'item')
