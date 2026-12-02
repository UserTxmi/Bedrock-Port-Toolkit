import copy
import json
import unittest

# The test oracle uses literal source documents, expected values, and an
# independent JSON pointer lookup; it does not use the inventory or converters.
from bedrock_port.family_refs import source_facts


def lookup(document, pointer):
    for token in pointer.split('/')[1:]:
        key = token.replace('~1', '/').replace('~0', '~')
        document = document[int(key)] if isinstance(document, list) else document[key]
    return document


class SourceFactsTests(unittest.TestCase):
    def facts(self, kind, document, identifier=None):
        prior = copy.deepcopy(document)
        rows = source_facts(kind, document, identifier=identifier)
        self.assertEqual(document, prior)
        self.assertEqual(rows, json.loads(json.dumps(rows, allow_nan=False)))
        self.assertNotIn('runtime', {row['evidence'] for row in rows})
        for row in rows:
            self.assertNotIn(row['subject'], {'drop', 'no_drops', 'callback_execution', 'no_callback', 'fidelity'})
            if row['evidence'] == 'source_declaration':
                self.assertEqual(lookup(document, row['pointer']), row['value'])
                self.assertEqual(row['resolution'], 'not_evaluated')
        return rows

    def check(self, rows, subject, pointer, value, **extra):
        matches = [row for row in rows if (row['subject'], row['pointer']) == (subject, pointer)]
        self.assertEqual(len(matches), 1, (subject, pointer))
        row, = matches
        self.assertEqual(row['value'], value)
        for key, expected in extra.items():
            self.assertEqual(row[key], expected)

    def test_block_permutation_mutation_and_distinct_shape_coordinates(self):
        root = '/minecraft:block'
        doc = {'minecraft:block': {
            'description': {'states': {'demo:angle~/test': [0, 1]}},
            'components': {'minecraft:collision_box': False,
                           'minecraft:selection_box': {'origin': [-8, 0, -8], 'size': [16, 7, 16]},
                           'minecraft:loot': 'loot_tables/test.json'},
            'permutations': [
                {'condition': "q.block_state('demo:angle~/test') == 1", 'components': {
                    'minecraft:geometry': {'identifier': 'geometry.lean'},
                    'minecraft:material_instances': {'up': {'texture': 'lean', 'render_method': 'alpha_test'}}}},
                {'condition': 'unrecognized() && true', 'components': {'minecraft:geometry': 'geometry.lean'}},
            ],
        }}
        rows = self.facts('block', doc)
        self.check(rows, 'block_state', root + '/description/states/demo:angle~0~1test', [0, 1])
        base = root + '/components/minecraft:'
        self.check(rows, 'collision_box', base + 'collision_box', False, space='bedrock_block_pixels')
        self.check(rows, 'selection_box', base + 'selection_box', {'origin': [-8, 0, -8], 'size': [16, 7, 16]},
                   space='bedrock_block_pixels')
        self.check(rows, 'loot_link', base + 'loot', 'loot_tables/test.json')
        perm = root + '/permutations/0'
        self.check(rows, 'permutation_condition', perm + '/condition', "q.block_state('demo:angle~/test') == 1")
        self.check(rows, 'geometry', perm + '/components/minecraft:geometry/identifier', 'geometry.lean',
                   condition_pointer=perm + '/condition')
        self.check(rows, 'material_texture', perm + '/components/minecraft:material_instances/up/texture', 'lean',
                   condition_pointer=perm + '/condition')
        changed = copy.deepcopy(doc)
        changed['minecraft:block']['permutations'][0]['condition'] = 'false'
        after = self.facts('block', changed)
        # Only the literal condition changed: no short circuit, no proven effective override.
        self.assertEqual([row for row in rows if row['pointer'] != perm + '/condition'],
                         [row for row in after if row['pointer'] != perm + '/condition'])
        self.check(after, 'permutation_condition', perm + '/condition', 'false')
        del changed['minecraft:block']['components']['minecraft:collision_box']
        self.assertNotIn('collision_box', {row['subject'] for row in self.facts('block', changed)})

    def test_model_faces_and_duplicate_occurrences_keep_source_coordinates(self):
        def model(identifier, u):
            return {'description': {'identifier': identifier, 'texture_width': 64, 'texture_height': 32},
                    'bones': [{'name': 'base', 'cubes': [{'origin': [-6, 1, 7], 'size': [8, 9, 2],
                        'uv': {'north': {'uv': [u, 4], 'uv_size': [-5, 2], 'material_instance': 'front'},
                               'south': {'uv': [1, 1]}}}]}]}
        doc = {'minecraft:geometry': [model('geometry.panel', 20), model('geometry.neighbor', 16),
                                     model('geometry.panel', 24)]}
        rows = self.facts('model', doc, 'geometry.panel')
        base = '/minecraft:geometry/0'
        cube = base + '/bones/0/cubes/0'
        self.check(rows, 'texture_width', base + '/description/texture_width', 64, space='texture_pixels')
        self.check(rows, 'texture_height', base + '/description/texture_height', 32, space='texture_pixels')
        self.check(rows, 'cube_origin', cube + '/origin', [-6, 1, 7], space='bedrock_model_pixels')
        self.check(rows, 'face_uv', cube + '/uv/north/uv', [20, 4], space='texture_pixels')
        self.check(rows, 'face_uv_size', cube + '/uv/north/uv_size', [-5, 2], space='texture_pixels')
        self.check(rows, 'face_material_instance', cube + '/uv/north/material_instance', 'front')
        self.check(rows, 'face_uv', '/minecraft:geometry/2/bones/0/cubes/0/uv/north/uv', [24, 4])
        self.assertFalse(any(row['pointer'].startswith('/minecraft:geometry/1/')
                             or row['pointer'].endswith('/south/uv_size') for row in rows))
        changed = copy.deepcopy(doc)
        changed['minecraft:geometry'][0]['bones'][0]['cubes'][0]['uv']['north']['uv_size'][0] = 5
        self.check(self.facts('model', changed, 'geometry.panel'), 'face_uv_size', cube + '/uv/north/uv_size', [5, 2])
        self.check(rows, 'face_uv_size', cube + '/uv/north/uv_size', [-5, 2])
        self.check(self.facts('model', {'geometry.legacy': {}}), 'coverage', '/geometry.legacy', None,
                   resolution='unknown', reason='unsupported')

    def test_recipe_order_quantities_and_unlocks_are_authored(self):
        shaped = '/minecraft:recipe_shaped'
        doc = {'minecraft:recipe_shaped': {'pattern': [' A', 'AA'], 'key': {'A': {'item': 'demo:tile'}},
               'result': [{'item': 'demo:target', 'count': 4}, {'item': 'demo:neighbor'}]}}
        rows = self.facts('recipe_shaped', doc)
        self.check(rows, 'recipe_pattern', shaped + '/pattern', [' A', 'AA'])
        self.check(rows, 'recipe_ingredient', shaped + '/key/A/item', 'demo:tile')
        self.check(rows, 'recipe_result', shaped + '/result/0/item', 'demo:target')
        self.check(rows, 'recipe_result_count', shaped + '/result/0/count', 4)
        self.check(rows, 'recipe_result', shaped + '/result/1/item', 'demo:neighbor')
        self.assertFalse(any(row['pointer'].endswith('/result/1/count') for row in rows))
        root = '/minecraft:recipe_shapeless'
        doc = {'minecraft:recipe_shapeless': {'ingredients': ['demo:unrelated'], 'result': 'demo:target',
               'unlock': [{'item': 'demo:first'}, {'item': 'demo:second'}, {'context': 'AlwaysUnlocked'}]}}
        rows = self.facts('recipe', doc)
        self.check(rows, 'recipe_unlock', root + '/unlock/0/item', 'demo:first')
        self.check(rows, 'recipe_unlock', root + '/unlock/1/item', 'demo:second')
        self.check(rows, 'recipe_unlock', root + '/unlock/2/context', 'AlwaysUnlocked')
        self.assertNotIn('demo:unrelated', [row['value'] for row in rows if row['subject'] == 'recipe_unlock'])
        doc['minecraft:recipe_shapeless']['unlock'] = {'context': 'AlwaysUnlocked'}
        self.check(self.facts('recipe_shapeless', doc), 'recipe_unlock', root + '/unlock/context', 'AlwaysUnlocked')
        del doc['minecraft:recipe_shapeless']['unlock']
        self.assertNotIn('recipe_unlock', {row['subject'] for row in self.facts('recipe_shapeless', doc)})
        self.check(self.facts('recipe', {'minecraft:recipe_brewing_mix': {}}), 'coverage', '', None,
                   resolution='unknown', reason='unsupported')

    def test_animation_and_flipbook_order_duration_and_implicit_values(self):
        root = '/animations/animation.panel'
        doc = {'animations': {'animation.panel': {'animation_length': 2, 'loop': False,
               'timeline': {'0.25': ['first', 'second'], 'nonsense': 'fake'}, 'anim_time_update': 'query.life_time',
               'bones': {'arm': {'position': {'0.10': [2, 0, 0],
               '1.20': {'pre': [1, 2, 3], 'post': ['query.anim_time', 0, 1]}}}}}}}
        rows = self.facts('animation', doc, 'animation.panel')
        self.check(rows, 'animation_length', root + '/animation_length', 2, space='seconds')
        self.check(rows, 'animation_timeline', root + '/timeline/0.25', ['first', 'second'], space='seconds')
        self.check(rows, 'coverage', root + '/anim_time_update', None, resolution='unknown', reason='unsupported')
        self.check(rows, 'coverage', root + '/timeline/nonsense', None, resolution='unknown', reason='unsupported')
        self.assertNotIn('fake', {row['value'] for row in rows if row['subject'] == 'animation_timeline'
                                 and isinstance(row['value'], str)})
        self.check(rows, 'animation_position', root + '/bones/arm/position/1.20/post', ['query.anim_time', 0, 1],
                   space='bedrock_local_model_pixels')
        del doc['animations']['animation.panel']['animation_length']
        self.assertNotIn('animation_length', {row['subject'] for row in self.facts('animation', doc)})
        doc = [{'atlas_tile': 'panel', 'flipbook_texture': 'textures/panel_anim',
                'ticks_per_frame': 3, 'frames': [2, {'index': 0, 'time': 7}, 2]},
               {'atlas_tile': 'neighbor', 'flipbook_texture': 'textures/neighbor'}]
        rows = self.facts('texture_atlas', doc)
        self.check(rows, 'flipbook_ticks_per_frame', '/0/ticks_per_frame', 3, space='ticks')
        self.check(rows, 'flipbook_frame', '/0/frames/0', 2)
        self.check(rows, 'flipbook_frame', '/0/frames/1/index', 0)
        self.check(rows, 'flipbook_frame_time', '/0/frames/1/time', 7, space='ticks')
        self.check(rows, 'flipbook_frame', '/0/frames/2', 2)
        self.assertFalse(any(row['pointer'].startswith('/1/frames') for row in rows))

    def test_declared_interaction_is_not_a_callback_claim_and_unknowns_stay_unknown(self):
        doc = {'minecraft:entity': {'component_groups': {'demo:glow': {'minecraft:interact': {'interactions': [
            {'on_interact': {'event': 'demo:blink', 'target': 'self'}}, {'text': 'on_interact: demo:fake'}]}}},
            'components': {'demo:custom': {}, 'minecraft:nameable': {'on_interact': {'event': 'demo:fake'}}}}}
        rows = self.facts('entity', doc)
        self.check(rows, 'interaction_event', '/minecraft:entity/component_groups/demo:glow/minecraft:interact/'
                   'interactions/0/on_interact/event', 'demo:blink')
        self.assertNotIn('demo:fake', {row['value'] for row in rows if row['subject'] == 'interaction_event'})
        self.assertEqual(self.facts('entity', {'minecraft:entity': {}}), [])
        self.check(self.facts('block', None), 'coverage', '', None, resolution='unknown', reason='unreadable')
        self.check(self.facts('animation_controller', {'animation_controllers': {'controller.animation.panel': {}}},
                             'controller.animation.panel'), 'coverage',
                   '/animation_controllers/controller.animation.panel', None, resolution='unknown', reason='unsupported')

    def test_item_placement_and_loot_entries_are_declarations(self):
        doc = {'minecraft:item': {'description': {'identifier': 'demo:tile'}, 'components': {
            'minecraft:block_placer': {'block': 'demo:wall'}, 'demo:text': 'demo:wall'}}}
        rows = self.facts('item', doc, 'demo:tile')
        self.assertEqual(len(rows), 1)
        self.check(rows, 'block_placer', '/minecraft:item/components/minecraft:block_placer/block', 'demo:wall')
        doc = {'pools': [{'rolls': 2, 'entries': [{'type': 'item', 'name': 'demo:tile', 'weight': 3},
                    {'type': 'loot_table', 'name': 'loot_tables/other.json'}, {'type': 'empty'}]}]}
        rows = self.facts('loot_table', doc)
        self.check(rows, 'loot_entry_name', '/pools/0/entries/0/name', 'demo:tile')
        self.check(rows, 'loot_entry_name', '/pools/0/entries/1/name', 'loot_tables/other.json')
        self.check(rows, 'loot_entry_type', '/pools/0/entries/2/type', 'empty')
        self.assertFalse(any(row['subject'] in {'drop_count', 'drop_chance'} for row in rows))

    def test_limits_are_visible_and_deterministic(self):
        doc = {'minecraft:block': {'description': {'states': {'large': ['x' * 100_000]}},
                                   'permutations': [{'condition': 'true'} for _ in range(2000)]}}
        rows = self.facts('block', doc)
        self.check(rows, 'coverage', '/minecraft:block/description/states/large', None,
                   resolution='unknown', reason='value_limit')
        self.check(rows, 'coverage', '', None, resolution='unknown', reason='document_limit')
        self.assertLess(len(rows), 2000)
        self.assertEqual(rows, self.facts('block', doc))
