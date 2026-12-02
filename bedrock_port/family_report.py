"""Bounded, read-only slices of the source inventory, not conversion plans."""
from collections import Counter, defaultdict
import json
from itertools import islice

from . import port_inventory, port_relations, reader
from .entity_export import _safe_id
from .family_refs import source_facts
from .planner import _identifier
from .reader import InputError
from .world_features import _resource_id


FAMILIES = port_inventory._FAMILIES
_MAX_IDS = 128
_MAX_FACT_BYTES = 2 * 1024 * 1024
_PLACE = port_relations.BLOCK_PLACER_POINTER


def _selection(family, ids):
    if family not in FAMILIES:
        raise InputError(f'unknown family: {family!r}')
    if isinstance(ids, (str, bytes)):
        raise InputError('invalid ID selector sequence')
    try:
        ids = list(islice(ids, _MAX_IDS + 1))
    except TypeError as exc:
        raise InputError('invalid ID selector sequence') from exc
    if len(ids) > _MAX_IDS:
        raise InputError(f'family report accepts at most {_MAX_IDS} ID selectors')
    if family in {'model', 'animation'}:
        check = _safe_id
    elif family in {'biome', 'worldgen', 'structure', 'loot_table'}:
        check = _resource_id
    else:
        check = _identifier
    if any(not isinstance(identifier, str) or len(identifier) > 512 or not check(identifier) for identifier in ids):
        raise InputError('invalid ID selector; expected an exact source identifier')
    return sorted(set(ids))


def _locator(node):
    return {field: node[field] for field in ('key', 'pack_uuid', 'path', 'source', 'entry', 'id') if field in node}


def _purpose(node, evidence):
    field = evidence.get('field', '')
    if field == _PLACE:
        return 'block_placement'
    if node['family'] == 'recipe':
        if field.startswith('unlock['):
            return 'recipe_unlock'
        if field.startswith(('result', 'output')):
            return 'recipe_result'
        return 'recipe_ingredient'
    if field == 'components.minecraft:loot':
        return 'loot_link'
    if node['family'] == 'loot_table' and field.startswith('pools['):
        return 'loot_entry'
    if evidence['kind'] == 'source_reference':
        return field
    return evidence['kind']


def _links(inventory, nodes, primary, unreadable):
    # A proven replacement item is an additional anchor for its incoming
    # recipe and loot evidence. Do not recursively chase its neighbors.
    replacements = {edge['dependent'] for edge in inventory['edges']
                    if edge['prerequisite'] in primary and edge['certainty'] == 'proven'
                    and edge['evidence'].get('field') == _PLACE}
    related, proven, uncertain = set(), [], []
    for edge in inventory['edges']:
        source, target = edge['dependent'], edge['prerequisite']
        evidence = edge['evidence']
        # The inventory's loot-owner edge is oriented for plan ownership, not
        # for declaration provenance. Keep both orientations explicit.
        if evidence.get('field') == 'components.minecraft:loot':
            source, target = target, source
        purpose = _purpose(nodes[source], evidence)
        incoming = target in replacements and purpose in {
            'recipe_ingredient', 'recipe_result', 'recipe_unlock', 'loot_entry'}
        if not (source in primary or target in primary or incoming):
            continue
        row = dict(edge, locator=_locator(nodes[source]), purpose=purpose)
        if target in unreadable:
            uncertain.append(dict(row, target=target, resolution='unreadable', certainty='uncertain'))
        elif edge['certainty'] == 'proven':
            proven.append(dict(row, resolution='resolved', **{'from': source, 'to': target}))
            related.update((source, target))
        else:
            uncertain.append(dict(row, target=target, resolution='unproven'))
    return related - primary, proven, uncertain


def _requirements(inventory, nodes, shown, primary, graph):
    selected = defaultdict(set)
    for key in primary:
        node = nodes[key]
        if node['family'] in {'loot_table', 'texture'}:
            selected[node['kind'], node['path']].add(node['pack_uuid'])
        if 'id' in node:
            selected[node['kind'], node['id']].add(node['pack_uuid'])
    packs = {nodes[key]['pack_uuid'] for key in shown}
    for index, row in enumerate(inventory['requirements']):
        dependent = row.get('dependent')
        if dependent is None:
            if row['pack_uuid'] in packs:
                yield dict(row, locator=dict(pack_uuid=row['pack_uuid'], path=row['evidence']['path'], entry='$'),
                           purpose=row['evidence']['kind'])
            continue
        node = nodes[dependent]
        target = row['target']
        # A failed incoming reference is useful context, not permission to
        # attach its source. Exact candidate identity and visibility only.
        visible = graph.requirement_scopes.get(index, graph.closures[node['pack_uuid']])
        if dependent in shown or (isinstance(target, str) and any(
                not visible.isdisjoint(selected.get((kind, target), ())) for kind in row['families'])):
            yield dict(row, locator=_locator(node), purpose=_purpose(node, row['evidence']))


def _entry_pointer(node):
    entry = node['entry']
    if node['kind'] == 'model' and entry.startswith('minecraft:geometry['):
        return '/minecraft:geometry/' + entry.removeprefix('minecraft:geometry[').removesuffix(']')
    if node['family'] == 'animation' and '.' in entry:
        field, identifier = entry.split('.', 1)
        return '/' + field + '/' + identifier.replace('~', '~0').replace('/', '~1')
    if node['kind'] == 'model' and entry.startswith('geometry.'):
        return '/' + entry.replace('~', '~0').replace('/', '~1')
    return ''


def _facts(rows, dossier):
    remaining = _MAX_FACT_BYTES
    result = []
    current, projected = None, ()
    for node in sorted(rows, key=lambda row: (row['pack_uuid'], row['path'], row['kind'], row['key'])):
        identity = node['pack_uuid'], node['path']
        group = identity, node['kind']
        locator = _locator(node)
        if group != current:
            current = group
            document = dossier['documents'].get(identity)
            projected = source_facts(node['kind'], document) if (
                document is not None or node['key'] in dossier['unreadable']) else ()
        scope = _entry_pointer(node)
        for row in projected:
            pointer = row['pointer']
            if scope and pointer and pointer != scope and not pointer.startswith(scope + '/'):
                continue
            if not scope and node['entry'] != '$' and pointer:
                continue
            fact = dict(row, locator=locator)
            remaining -= len(json.dumps(fact, ensure_ascii=True, allow_nan=False))
            if remaining < 0:
                return result, True
            result.append(fact)
    return result, False


def _analysis(rows, dossier, shown):
    by_path = {(row['pack_uuid'], row['path']): row for row in rows if row['entry'] == '$'}
    hints, manual = [], []
    for row in rows:
        locator = _locator(row)
        if 'shape_candidate' in row:
            hints.append(dict(kind='stair_shape_candidate', locator=locator, evidence=row['shape_candidate'],
                              status='partial', runtime='not_observed'))
        if native := dossier['native_blocks'].get(row['key']):
            plan, basis = native
            hints.append(dict(kind='validated_native_shape', locator=locator, basis=basis,
                              status='planned' if row['status'] == 'automatic' else 'partial',
                              family=plan.family, candidate_class='RotatedPillarBlock', light=plan.light,
                              fields=['description.traits', 'components', 'permutations'], runtime='not_observed'))
        if row['status'] in {'partial', 'manual', 'blocked'}:
            manual.append(dict(locator=locator, status=row['status'], reason=row.get('reason'),
                               limitations=row.get('limitations', [])))
    for node, pattern in dossier['patterns']:
        if node['key'] in shown:
            hints.append(dict(kind='recognized_script_pattern', locator=_locator(node), runtime='not_observed',
                              **{field: pattern[field] for field in ('trigger', 'guards', 'action', 'spans', 'status',
                                                                     'dependencies', 'generation_status')}))
    for node, site in dossier['registrations']:
        if node['key'] in shown:
            manual.append(dict(locator=_locator(node), status=site['status'], kind='registration_site',
                               span=site['span'], runtime='not_observed'))
    for pack in dossier['scripts']:
        uuid = pack['uuid']
        for asset in pack['items'] + pack['other_content']:
            node = by_path.get((uuid, asset['path']))
            if node is None:
                continue
            for binding in asset['bindings']:
                if binding['status'] != 'resolved':
                    manual.append(dict(kind='component_binding', locator=_locator(node),
                                       **{field: binding[field] for field in ('component', 'status', 'pointer',
                                                                              'line', 'column', 'form')}))
        for script in pack['scripts']:
            node = by_path.get((uuid, script['path']))
            if node is None:
                continue
            for attempt in script['registration_attempts']:
                if attempt['confidence'] == 'candidate':
                    manual.append(dict(kind='registration_attempt', locator=_locator(node), status='observed',
                                       span=attempt['span'], component=attempt['component'], runtime='not_observed'))
    return hints, manual


def _reuse(primary, hints, links):
    groups = defaultdict(dict)
    bindings = defaultdict(list)
    for link in links:
        if link['purpose'] == 'script_binding' and link['from'] in primary:
            bindings[link['to']].append(link['locator'])
    for hint in hints:
        locator = hint['locator']
        if hint['kind'] == 'validated_native_shape' and locator['key'] in primary:
            # Only the constructor/light technique is equal, not the assets.
            basis = {field: hint[field] for field in ('family', 'candidate_class', 'light', 'basis', 'status')}
        elif (hint['kind'] == 'recognized_script_pattern' and hint['generation_status'] == 'eligible'
              and hint['status'] == 'module-closed'):
            basis = {field: hint[field] for field in ('trigger', 'guards')}
            # The recognizer leaves the authored particle setting unknown.
            # Do not treat an unknown value as part of a proven equality.
            basis['action'] = {field: value for field, value in hint['action'].items() if value is not None}
        else:
            continue
        signature = json.dumps(basis, sort_keys=True, separators=(',', ':'))
        members = [locator] if locator['key'] in primary else bindings[locator['key']]
        for member in members:
            groups[hint['kind'], signature][member['key']] = (member, locator)
    candidates = []
    for (kind, signature), members in sorted(groups.items()):
        if len(members) > 1:
            ordered = [members[key] for key in sorted(members)]
            candidates.append(dict(kind=kind, basis=json.loads(signature), members=[member for member, _ in ordered],
                                   evidence=[locator for _, locator in ordered], scope='static_technique_only'))
    return candidates


def family_report(input_path, family, ids=()):
    """Select exact IDs after indexing the whole bounded source snapshot.

    No matches return no_match. Invalid selections and snapshot budget errors
    raise InputError. Reported links are incident to primary rows, with an
    additional incoming recipe/loot hop for proven replacement items.
    Declaration-budget omissions are explicit, never negative proof.
    """
    ids = _selection(family, ids)
    selected = set(ids)
    dossier = dict(documents={}, unreadable={}, native_blocks={})
    inventory = port_inventory._inventory(reader.read_addon(input_path), dossier=dossier)
    nodes = {row['key']: row for row in inventory['nodes']}
    primary = {key for key, row in nodes.items() if row['family'] == family and
               (not selected or row.get('id') in selected)}
    related, links, uncertain = _links(inventory, nodes, primary, dossier['unreadable'])
    shown = primary | related
    rows = [nodes[key] for key in sorted(shown)]
    facts, limited = _facts(rows, dossier)
    hints, manual = _analysis(rows, dossier, shown)
    unresolved = [*uncertain, *_requirements(inventory, nodes, shown, primary, dossier['graph'])]
    fact_gaps = Counter(fact['reason'] for fact in facts if fact['evidence'] == 'coverage')
    relevant_packs = set().union(*(dossier['graph'].closures[uuid] for uuid in {node['pack_uuid'] for node in rows}))
    # An empty selection still needs to expose unreadable sources which could
    # not supply a matching ID. Do not attribute their IDs from file names.
    unreadable = [dict(_locator(nodes[key]), reason=reason) for key, reason in sorted(dossier['unreadable'].items())
                  if nodes[key]['pack_uuid'] in relevant_packs or nodes[key]['family'] == family]
    grouped = defaultdict(list)
    for index, edge in enumerate(links):
        grouped[edge['purpose'], edge['phase']].append(index)
    return dict(status='ok' if primary else 'no_match', selection=dict(family=family, ids=ids,
                unmatched_ids=sorted(selected - {nodes[key].get('id') for key in primary})),
                primary=[nodes[key] for key in sorted(primary)], related=[nodes[key] for key in sorted(related)],
                links=links, unresolved=unresolved, facts=facts, hints=hints, manual=manual,
                evidence_groups=[dict(purpose=purpose, phase=phase, links=indices)
                                 for (purpose, phase), indices in sorted(grouped.items())],
                reuse_candidates=_reuse(primary, hints, links),
                coverage=dict(snapshot_nodes=len(nodes), snapshot_relationships=len(inventory['edges']) +
                              len(inventory['requirements']), omitted_nodes=len(nodes) - len(shown),
                              unreadable=unreadable, fact_limit_reached=limited, fact_gaps=dict(sorted(fact_gaps.items())),
                              scope='primary and direct proven neighbors, plus incoming recipe and loot links for '
                                    'proven replacement items; other source rows omitted',
                              completeness='partial', runtime='not_observed', export='not_performed', parity='not_verified',
                              omitted_claims=['effective permutations', 'guaranteed or default drops',
                                              'callback execution or side effects', 'runtime or fidelity'],
                              limits=dict(input_entries=reader._ENTRY_LIMIT, input_bytes=reader._TOTAL_LIMIT,
                                          input_member_bytes=reader._MEMBER_LIMIT, nodes=port_inventory._MAX_NODES,
                                          relationships=port_relations._MAX_RELATIONS, id_selectors=_MAX_IDS,
                                          fact_bytes=_MAX_FACT_BYTES)))
