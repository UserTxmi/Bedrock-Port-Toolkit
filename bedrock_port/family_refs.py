"""Bounded declaration projection for the source dossier; no pack access or evaluation.

Within the caller's pack/path/entry occurrence, (pointer, subject) identifies a
fact. Pointers are RFC 6901 paths into the original document (not a converter's
normalized singleton). A condition_pointer identifies the declaration in the
same permutation, not a resolved state or effective component. Space labels
name the authored basis/units; for timeline entries seconds apply to the key.

source_declaration rows carry the literal value with resolution not_evaluated.
coverage rows have null value and unknown resolution; their pointer is the
scope of the gap, not evidence of a source null. No row for an omitted field
means only that no supported declaration was projected, not a default or
proof of absence. Inventory relationships and visibility remain caller-owned.
"""
from math import isfinite

from .animation import _TIMESTAMP


_MAX_STEPS = 4096
_MAX_FACTS = 512
_MAX_POINTER = 512
_MAX_VALUE = 2048  # Aggregate text characters and JSON nodes per fact.
_DIRECTIONS = {'north', 'south', 'east', 'west', 'up', 'down'}
_RECIPES = ('recipe_shaped', 'recipe_shapeless', 'recipe_furnace')


class _Limit(Exception):
    pass


def _pointer(path):
    return ''.join('/' + str(part).replace('~', '~0').replace('/', '~1') for part in path)


def _bounded_copy(value):
    budget = _MAX_VALUE

    def copy(value, depth):
        nonlocal budget
        budget -= 1 + (len(value) if isinstance(value, str) else 0)
        if depth > 8 or budget < 0:
            raise _Limit
        if isinstance(value, list):
            return [copy(item, depth + 1) for item in value]
        if isinstance(value, dict):
            return {copy(key, depth + 1): copy(item, depth + 1) for key, item in value.items()}
        if (value is None or type(value) in (str, bool) or (type(value) is int and value.bit_length() <= 64)
                or (type(value) is float and isfinite(value))):
            return value
        raise ValueError

    return copy(value, 0)


def _number(value):
    return type(value) in (int, float)


def _string(value):
    return isinstance(value, str)


def _vector(size, element=_number):
    return lambda value: isinstance(value, list) and len(value) == size and all(map(element, value))


def _state(value):
    return type(value) in (bool, int, str)


def _animation_value(value):
    return _number(value) or _string(value)


class _Facts:
    def __init__(self):
        self.rows = []
        self.steps = 0

    def add(self, path, subject, value, **attrs):
        if len(self.rows) >= _MAX_FACTS or any(isinstance(p, str) and len(p) > _MAX_POINTER for p in path):
            raise _Limit
        pointer = _pointer(path)
        if len(pointer) > _MAX_POINTER:
            raise _Limit
        self.rows.append(dict(pointer=pointer, subject=subject, value=value, **attrs))

    def unknown(self, path, reason='unsupported'):
        self.add(path, 'coverage', None, evidence='coverage', resolution='unknown', reason=reason)

    def literal(self, path, subject, value, valid, **attrs):
        if not valid(value):
            self.unknown(path)
            return
        try:
            value = _bounded_copy(value)
        except (_Limit, ValueError) as exc:
            self.unknown(path, 'value_limit' if isinstance(exc, _Limit) else 'unsupported')
            return
        self.add(path, subject, value, evidence='source_declaration', resolution='not_evaluated', **attrs)

    def field(self, body, path, key, subject, valid, *, space=None, **attrs):
        if key in body:
            self.literal((*path, key), subject, body[key], valid, **attrs,
                         **({'space': space} if space else {}))

    def object(self, value, path):
        if isinstance(value, dict):
            return value
        self.unknown(path)
        return {}

    def entries(self, value, path, expected=dict):
        if not isinstance(value, expected):
            self.unknown(path)
            return
        for key, item in (value.items() if expected is dict else enumerate(value)):
            self.steps += 1
            if self.steps > _MAX_STEPS or (isinstance(key, str) and len(key) > _MAX_POINTER):
                raise _Limit
            yield key, item, (*path, key)


def _scalars(value, element):
    # Validation must not scan more data than the bounded copy can project.
    return isinstance(value, list) and (len(value) > _MAX_VALUE or all(map(element, value)))


def _box(value):
    return type(value) is bool or (isinstance(value, dict) and value.keys() == {'origin', 'size'}
                                   and all(map(_vector(3), value.values())))


def _components(out, body, path, kind, **attrs):
    if kind == 'block':
        for field in ('collision_box', 'selection_box'):
            key = 'minecraft:' + field
            if key not in body:
                continue
            shape = body[key]
            here = (*path, key)
            out.literal(here, field, shape, _box, space='bedrock_block_pixels', **attrs)
        key = 'minecraft:geometry'
        if isinstance(body.get(key), dict):
            out.field(body[key], (*path, key), 'identifier', 'geometry', _string, **attrs)
            if 'identifier' not in body[key]:
                out.unknown((*path, key))
        else:
            out.field(body, path, key, 'geometry', _string, **attrs)
        key = 'minecraft:material_instances'
        for _, material, here in out.entries(body.get(key, {}), (*path, key)):
            material = out.object(material, here)
            for field in ('texture', 'render_method'):
                out.field(material, here, field, 'material_' + field, _string, **attrs)
        out.field(body, path, 'minecraft:loot', 'loot_link', _string, **attrs)
    if kind == 'item':
        key = 'minecraft:block_placer'
        if key in body:
            here = (*path, key)
            out.field(out.object(body[key], here), here, 'block', 'block_placer', _string)
    key = 'minecraft:interact'
    if key in body:
        here = (*path, key)
        interact = out.object(body[key], here)
        if 'interactions' not in interact:
            return
        entries = interact['interactions']
        items = [(0, entries, (*here, 'interactions'))] if isinstance(entries, dict) else out.entries(
            entries, (*here, 'interactions'), list)
        for _, entry, at in items:
            event = out.object(entry, at).get('on_interact', {})
            at = (*at, 'on_interact')
            event = out.object(event, at)
            out.field(event, at, 'event', 'interaction_event', _string, **attrs)
            out.field(event, at, 'target', 'interaction_target', _string, **attrs)


def _definition(out, doc, kind, identifier):
    path = ('minecraft:' + kind,)
    body = out.object(doc.get(path[0]), path)
    desc = out.object(body.get('description', {}), (*path, 'description'))
    if identifier is not None and desc.get('identifier') != identifier:
        return
    root = (*path, 'components')
    _components(out, out.object(body.get('components', {}), root), root, kind)
    if kind == 'entity':
        for _, group, here in out.entries(body.get('component_groups', {}), (*path, 'component_groups')):
            _components(out, out.object(group, here), here, kind)
    if kind != 'block':
        return
    for field in ('states', 'properties'):
        for _, values, here in out.entries(desc.get(field, {}), (*path, 'description', field)):
            out.literal(here, 'block_state', values, lambda value: _scalars(value, _state))
    for _, perm, here in out.entries(body.get('permutations', []), (*path, 'permutations'), list):
        perm = out.object(perm, here)
        out.field(perm, here, 'condition', 'permutation_condition', _string)
        components = (*here, 'components')
        attrs = {'condition_pointer': _pointer((*here, 'condition'))} if _string(perm.get('condition')) else {}
        _components(out, out.object(perm.get('components', {}), components), components, kind, **attrs)


def _models(out, doc, identifier):
    root = ('minecraft:geometry',)
    for _, model, here in out.entries(doc.get(root[0], []), root, list):
        model = out.object(model, here)
        at = (*here, 'description')
        desc = out.object(model.get('description', {}), at)
        if identifier is not None and desc.get('identifier') != identifier:
            continue
        for key in ('texture_width', 'texture_height'):
            out.field(desc, at, key, key, lambda v: type(v) is int and v > 0, space='texture_pixels')
        for _, bone, at in out.entries(model.get('bones', []), (*here, 'bones'), list):
            bone = out.object(bone, at)
            _model_pose(out, bone, at, 'bone', ('name', 'parent'))
            for field in ('poly_mesh', 'texture_meshes', 'locators'):
                if field in bone:
                    out.unknown((*at, field))
            for _, cube, cu in out.entries(bone.get('cubes', []), (*at, 'cubes'), list):
                cube = out.object(cube, cu)
                _model_pose(out, cube, cu, 'cube', ('origin', 'size', 'inflate'))
                uv = cube.get('uv')
                if isinstance(uv, dict):
                    for face, data, at_uv in out.entries(uv, (*cu, 'uv')):
                        if face not in _DIRECTIONS:
                            out.unknown(at_uv)
                            continue
                        data = out.object(data, at_uv)
                        for key in ('uv', 'uv_size'):
                            out.field(data, at_uv, key, 'face_' + key, _vector(2), space='texture_pixels')
                        out.field(data, at_uv, 'material_instance', 'face_material_instance', _string)
                elif 'uv' in cube:
                    out.literal((*cu, 'uv'), 'cube_box_uv', uv, _vector(2), space='texture_pixels')
    for field, _, here in out.entries(doc, ()):
        if field.startswith('geometry.') and identifier in (None, field):
            out.unknown(here)


def _model_pose(out, body, path, subject, fields):
    for field in (*fields, 'pivot', 'rotation', 'mirror'):
        valid, space = {
            'name': (_string, None), 'parent': (_string, None), 'mirror': (lambda v: type(v) is bool, None),
            'rotation': (_vector(3), 'bedrock_degrees'), 'inflate': (_number, 'bedrock_model_pixels'),
        }.get(field, (_vector(3), 'bedrock_model_pixels'))
        out.field(body, path, field, subject + '_' + field, valid, space=space)


def _item_descriptor(out, value, path, subject):
    if isinstance(value, str):
        out.literal(path, subject, value, _string)
        return
    body = out.object(value, path)
    for field, valid in (('item', _string), ('tag', _string), ('count', _number), ('data', _number)):
        out.field(body, path, field, subject if field == 'item' else subject + '_' + field, valid)
    if isinstance(value, dict) and (not ({'item', 'tag'} & body.keys())
                                    or not body.keys() <= {'item', 'tag', 'count', 'data'}):
        out.unknown(path)


def _recipe(out, doc, kind, identifier):
    path = ('minecraft:' + kind,)
    body = out.object(doc.get(path[0]), path)
    desc = out.object(body.get('description', {}), (*path, 'description'))
    if identifier is not None and desc.get('identifier') != identifier:
        return
    out.field(body, path, 'pattern', 'recipe_pattern', lambda v: _scalars(v, _string))
    for _, value, here in out.entries(body.get('key', {}), (*path, 'key')):
        _item_descriptor(out, value, here, 'recipe_ingredient')
    for _, value, here in out.entries(body.get('ingredients', []), (*path, 'ingredients'), list):
        _item_descriptor(out, value, here, 'recipe_ingredient')
    for field, subject in (('result', 'recipe_result'), ('input', 'recipe_ingredient'), ('output', 'recipe_result')):
        if field not in body:
            continue
        value, here = body[field], (*path, field)
        if isinstance(value, list) and value:
            for _, item, at in out.entries(value, here, list):
                _item_descriptor(out, item, at, subject)
        elif value == []:
            out.unknown(here)
        else:
            _item_descriptor(out, value, here, subject)
    # Declaration projection only: recipe_loot.recipe_unlock owns translation
    # and supported alternatives. Do not invoke it or infer any trigger here.
    unlock = body.get('unlock', [])
    if 'unlock' in body and unlock == []:
        out.literal((*path, 'unlock'), 'recipe_unlock', unlock, lambda _: True)
    here = (*path, 'unlock')
    if isinstance(unlock, dict):
        _unlock_condition(out, unlock, here)
    else:
        for _, condition, at in out.entries(unlock, here, list):
            _unlock_condition(out, condition, at)


def _unlock_condition(out, condition, path):
    if not condition or not isinstance(condition, dict) or not condition.keys() <= {'item', 'context'}:
        out.unknown(path)
    if isinstance(condition, dict):
        for field in ('item', 'context'):
            out.field(condition, path, field, 'recipe_unlock', _string)


def _animations(out, doc, kind, identifier):
    field = 'animations' if kind == 'animation' else 'animation_controllers'
    for name, clip, here in out.entries(doc.get(field, {}), (field,)):
        if identifier not in (None, name):
            continue
        if kind == 'animation_controller':
            out.unknown(here)
            continue
        clip = out.object(clip, here)
        for key, _, at in out.entries(clip, here):
            if key not in {'animation_length', 'loop', 'bones', 'timeline'}:
                out.unknown(at)
        out.field(clip, here, 'animation_length', 'animation_length', _number, space='seconds')
        out.field(clip, here, 'loop', 'animation_loop', lambda v: type(v) is bool or _string(v))
        for time, action, at in out.entries(clip.get('timeline', {}), (*here, 'timeline')):
            if not _timestamp(time):
                out.unknown(at)
            else:
                out.literal(at, 'animation_timeline', action, lambda v: _string(v) or _scalars(v, _string),
                            space='seconds')
        for _, tracks, at in out.entries(clip.get('bones', {}), (*here, 'bones')):
            for channel, value, track in out.entries(tracks, at):
                space = {'position': 'bedrock_local_model_pixels', 'rotation': 'bedrock_local_degrees',
                         'scale': 'scale_multiplier'}.get(channel)
                if space is None:
                    out.unknown(track)
                    continue
                _track(out, value, track, 'animation_' + channel, space)


def _timestamp(value):
    if not _TIMESTAMP.fullmatch(value):
        return False
    seconds = float(value)
    return seconds >= 0 and isfinite(seconds)


def _track(out, value, track, subject, space):
    def valid(v):
        return _animation_value(v) or _vector(3, _animation_value)(v)

    if not isinstance(value, dict):
        out.literal(track, subject, value, valid, space=space)
        return
    if not value:
        out.unknown(track)
    for time, frame, here in out.entries(value, track):
        if not _timestamp(time):
            out.unknown(here)
        elif not isinstance(frame, dict):
            out.literal(here, subject, frame, valid, space=space)
        else:
            for key in ('pre', 'post'):
                out.field(frame, here, key, subject, valid, space=space)
            out.field(frame, here, 'lerp_mode', 'animation_lerp_mode', _string)
            if not ({'pre', 'post'} & frame.keys()) or not frame.keys() <= {'pre', 'post', 'lerp_mode'}:
                out.unknown(here)


def _loot(out, document):
    for _, pool, here in out.entries(document.get('pools', []), ('pools',), list):
        pool = out.object(pool, here)
        for _, entry, at in out.entries(pool.get('entries', []), (*here, 'entries'), list):
            entry = out.object(entry, at)
            for key in ('type', 'name'):
                out.field(entry, at, key, 'loot_entry_' + key, _string)


def _flipbooks(out, document, identifier):
    for _, entry, here in out.entries(document, (), list):
        entry = out.object(entry, here)
        if identifier not in (None, entry.get('atlas_tile')):
            continue
        for key in ('atlas_tile', 'flipbook_texture'):
            out.field(entry, here, key, key, _string)
        out.field(entry, here, 'ticks_per_frame', 'flipbook_ticks_per_frame', _number, space='ticks')
        frames = entry.get('frames', [])
        if 'frames' in entry and frames == []:
            out.literal((*here, 'frames'), 'flipbook_frames', [], lambda _: True)
        for _, frame, at in out.entries(frames, (*here, 'frames'), list):
            if isinstance(frame, dict):
                out.field(frame, at, 'index', 'flipbook_frame', lambda v: type(v) is int)
                out.field(frame, at, 'time', 'flipbook_frame_time', _number, space='ticks')
                if 'index' not in frame or not frame.keys() <= {'index', 'time'}:
                    out.unknown(at)
            else:
                out.literal(at, 'flipbook_frame', frame, lambda v: type(v) is int)


def source_facts(kind, document, *, identifier=None):
    """Project bounded fields for an inventory kind; retain all matching occurrences.

    Pass the original parsed JSON, or None when a source document is unreadable.
    The flipbook alias accepts textures/flipbook_textures.json (also the list
    shape of inventory's texture_atlas kind). Other atlas relationships and
    script registrations belong to the existing inventory. Per invocation at
    most 512 facts plus one document coverage marker are returned.
    """
    out = _Facts()
    try:
        if kind == 'texture' and document is None:
            out.unknown(())  # Inventory texture nodes are binary, not unreadable JSON.
        elif document is None:
            out.unknown((), 'unreadable')
        elif kind == 'flipbook' or (kind == 'texture_atlas' and isinstance(document, list)):
            _flipbooks(out, document, identifier)
        elif not isinstance(document, dict):
            out.unknown(())
        elif kind in ('block', 'entity', 'item'):
            _definition(out, document, kind, identifier)
        elif kind == 'loot_table':
            _loot(out, document)
        elif kind == 'model':
            _models(out, document, identifier)
        elif kind in ('animation', 'animation_controller'):
            _animations(out, document, kind, identifier)
        elif kind in _RECIPES or kind == 'recipe':
            recipes = ([key for key in _RECIPES if 'minecraft:' + key in document]
                       if kind == 'recipe' else [kind])
            if not recipes:
                out.unknown(())
            for recipe in recipes:
                _recipe(out, document, recipe, identifier)
        else:
            out.unknown(())
    except _Limit:
        out.rows.append(dict(pointer='', subject='coverage', value=None, evidence='coverage',
                             resolution='unknown', reason='document_limit'))
    return out.rows
