"""Plan the bounded worldgen subset against pack-visible converted registries."""
from collections import Counter, defaultdict
from dataclasses import dataclass, replace

from .custom_biomes import CustomBiomeResolver, plan_custom_biome, plan_custom_biome_rule
from .reader import InputError, read_json, safe_path
from .structure_states import CustomBlockDependency, JavaBlockState, translate_palette_entry
from .template_placement import TEMPLATE_KIND, plan_template_placement
from .world_composition import COMPOSITION_KINDS, plan_composition
from .world_features import FeatureTranslation, translate_feature
from .world_graph import FeatureGraph, MAX_FEATURE_WORK, WORK_REASON
from .world_rules import _identifier as _world_identifier, plan_feature_rule
from .world_trees import TreeTranslation, translate_tree


WORLD_KINDS = {"world_feature": "features", "feature_rule": "feature_rules", "biome": "biomes"}
_FOLDERS = {folder: kind for kind, folder in WORLD_KINDS.items()}
_WORLDGEN_REGISTRIES = {"world_feature": "feature", "feature_rule": "placed_feature", "biome": "biome"}
_GRAPH_FAMILIES = COMPOSITION_KINDS | {"minecraft:tree_feature"}
_COMPOUND = {
    "minecraft:sequence_feature": "ordered child placement and failure handling",
    "minecraft:search_feature": "search bounds, traversal and its child feature",
    "minecraft:vegetation_patch_feature": "patch surface, ground replacement and vegetation child placement",
    "minecraft:conditional_list_feature": "conditions, selection order and child features",
}
_ORE_LIMITATION = ("Java vein size uses the source count, but vein shape, exposure sampling and "
                   "seed-level parity are not preserved.")
# Reviewed same-ID defaults, including the vertical axis of basalt/deepslate.
# Do not infer equivalence for partial states or lit/unlit Bedrock redstone ore.
_VANILLA_DEFAULTS = {
    "minecraft:emerald_block", "minecraft:deepslate_coal_ore", "minecraft:deepslate", "minecraft:basalt",
}
# Whole-block identities for single-block predicates, independent of Java's snowy state.
_SINGLE_BLOCK_MATCHES = {"minecraft:grass_block", "minecraft:dirt", "minecraft:podzol"}
# Legacy IDs are resolved only as whole-block matches, not placement defaults.
_PREDICATE_ALIASES = {"minecraft:grass": "minecraft:grass_block", "minecraft:deadbush": "minecraft:dead_bush"}
# Explicit default providers only: unqualified states are not inferred from
# legacy log/leaves aliases. Java 26.3 has these same IDs and an oak axis=y.
_TREE_DEFAULTS = {
    "minecraft:oak_log": {"axis": "y"}, "minecraft:oak_leaves": {},
    "minecraft:dirt": {}, "minecraft:coarse_dirt": {},
}


@dataclass(frozen=True)
class _PortableTree(TreeTranslation):
    # Emission eligibility is separate from the entry's partial fidelity.
    runtime: None = None


def read_world_definition(definition, raw, folder):
    """Discover the source ID even when the planner will refuse its definition."""
    definition.kind = _FOLDERS[folder]
    try:
        document = read_json(raw)
        if not isinstance(document, dict):
            raise InputError("definition must be an object")
        keys = [key for key in document if key.startswith("minecraft:")]
        if definition.kind == "biome" and "minecraft:biome" in document:
            # Retain the explicit declaration as evidence even if the envelope
            # is rejected. Never infer biome identity from another root or the path.
            key = "minecraft:biome"
        else:
            if len(keys) != 1:
                raise InputError("expected exactly one minecraft definition type")
            key, = keys
            if definition.kind == "biome":
                raise InputError(f"unsupported definition type: {key}")
        body = document[key]
        description = body.get("description") if isinstance(body, dict) else None
        if isinstance(description, dict):
            try:
                definition.id = _world_identifier(description.get("identifier"), "invalid worldgen identifier")
            except ValueError:
                pass
        definition.document, definition.body = document, body
        if len(keys) != 1:
            raise InputError("expected exactly one minecraft definition type")
        if definition.kind == "feature_rule" and key != "minecraft:feature_rules":
            raise InputError(f"unsupported definition type: {key}")
    except InputError as exc:
        definition.reason = str(exc)


def _data(definition, *, emission="not_planned", attachment="not_planned", **options):
    data = {"emission": emission, "attachment": attachment, "parity": "not_verified",
            "native_evidence": {"load": "not_run", "natural_generation": "not_run"}, **options}
    if definition.document is not None:
        data["source_type"] = ("minecraft:biome" if definition.kind == "biome"
                               else next(key for key in definition.document if key.startswith("minecraft:")))
    return data


def _lookup(registry, identifier, allowed):
    candidates = registry.get(identifier, ())
    visible = [entry for entry in candidates if entry.pack_uuid in allowed]
    if not visible:
        return None, "not visible through manifest dependencies" if candidates else None
    if len(visible) != 1:
        reasons = {entry.reason for entry in visible}
        return None, (visible[0].reason if len(reasons) == 1 and None not in reasons else "ambiguous registration")
    entry = visible[0]
    return (entry, None) if entry.reason is None else (None, entry.reason)


def _feature(definition, allowed, blocks, structures):
    block_problem, template = None, {}
    key = next(key for key in definition.document if key.startswith("minecraft:"))

    def resolve_block(name, states):
        nonlocal block_problem
        if name.startswith("minecraft:"):
            if not states and name in _VANILLA_DEFAULTS:
                return JavaBlockState(name, {})
            translated = translate_palette_entry(name, states)
            # These structure states do not certify a whole-block feature match.
            if translated.family in {"vanilla_barrel", "vanilla_slab"} or name == "minecraft:enchanting_table":
                return None
            return translated.state
        target, problem = _lookup(blocks, name, allowed)
        if target is None:
            block_problem = problem
            return None
        family = "cube" if target.block_plan is None else target.block_plan.family
        return translate_palette_entry(name, states, resolve_custom=lambda _: CustomBlockDependency(target.id, family)).state

    def resolve_single_block_placement(name, states):
        if not states:
            if name == "minecraft:snow_layer":
                return JavaBlockState("minecraft:snow", {"layers": "1"})
            if name == "minecraft:diamond_block":
                return JavaBlockState(name, {})
        return resolve_block(name, states)

    def resolve_single_block_match(name, states):
        if not states:
            if name in _PREDICATE_ALIASES:
                return JavaBlockState(_PREDICATE_ALIASES[name], {})
            if name in _SINGLE_BLOCK_MATCHES or name == "minecraft:diamond_block":
                return JavaBlockState(name, {})
        return resolve_block(name, states)

    def resolve_tree_block(name, states):
        if not states and name in _TREE_DEFAULTS:
            return JavaBlockState(name, _TREE_DEFAULTS[name])
        return resolve_block(name, states)

    def resolve_tree_match(name, states):
        if not states and name in _SINGLE_BLOCK_MATCHES:
            return JavaBlockState(name, {})
        return resolve_tree_block(name, states)

    if key == "minecraft:tree_feature":
        tree = translate_tree(definition.document, resolve_block=resolve_tree_block, resolve_match=resolve_tree_match)
        status = "automatic" if tree.reason is None else tree.status
        result = _PortableTree(tree.identifier, status, tree.configured_feature, tree.reason, tree.limitations)
    elif key in COMPOSITION_KINDS:
        # Validate and emit with identity IDs, then verify every required child
        # against the owner's visible registry before exposing any plan.
        result = plan_composition(definition.document, resolve_feature=lambda identifier: identifier)
    elif key == TEMPLATE_KIND:
        result = plan_template_placement(definition.document,
                                         resolve_template=lambda name: _lookup(structures, name, allowed),
                                         resolve_match=resolve_single_block_match)
        if result.template_id is not None:
            template.update(template_id=result.template_id, block_dependencies=list(result.block_dependencies))
    else:
        resolve_placement = resolve_single_block_placement if key == "minecraft:single_block_feature" else resolve_block
        result = translate_feature(definition.document, resolve_block=resolve_placement,
                                   resolve_single_block_match=resolve_single_block_match)
    if key in COMPOSITION_KINDS and result.dependencies:
        template["dependencies"] = list(result.dependencies)
    if (key in _COMPOUND and result.identifier is not None and result.status == "unsupported"
            and result.reason == f"configured feature type is not translated: {key}"):
        result = FeatureTranslation(result.identifier, "manual", reason=f"Recreate {_COMPOUND[key]} in Java.")
    if result.reason:
        if block_problem:
            result = replace(result, reason=f"{result.reason} ({block_problem})")
        return definition.entry(world_feature=result, reason=result.reason, manual=result.status == "manual",
                                data=_data(definition, **template))
    limitations = (_ORE_LIMITATION,) if key == "minecraft:ore_feature" else getattr(result, "limitations", ())
    return definition.entry(world_feature=result, data=_data(definition, emission="planned", **template),
                            manual=bool(limitations), limitations=limitations)


def _biome(definition):
    plan = plan_custom_biome(definition.document)
    return definition.entry(custom_biome=plan, reason=plan.reason, manual=plan.reason is None,
                            limitations=plan.limitations,
                            data=_data(definition, emission="planned" if plan.reason is None else "not_planned",
                                       availability=plan.availability, tags=list(plan.tags)))


def _biome_declarations(definition):
    # Index authored membership even for rejected declarations. Otherwise a tag
    # could silently drop an ineligible member (or route to a vanilla tag).
    components = definition.body.get("components") if isinstance(definition.body, dict) else None
    component = components.get("minecraft:tags") if isinstance(components, dict) else None
    tags = component.get("tags") if isinstance(component, dict) else None
    if isinstance(tags, list):
        yield from dict.fromkeys(tag for tag in tags if isinstance(tag, str))


def _selector_leaves(expression):
    pending, budget = [(expression, 0)], 256
    while pending:
        clause, depth = pending.pop()
        budget -= 1
        if budget < 0 or depth > 8:
            return
        if isinstance(clause, list) and len(clause) == 1:
            pending.append((clause[0], depth + 1))
        elif isinstance(clause, dict):
            if clause.keys() in ({"any_of"}, {"all_of"}):
                children = next(iter(clause.values()))
                if isinstance(children, list) and len(children) <= budget:
                    pending.extend((child, depth + 1) for child in reversed(children))
            elif isinstance(clause.get("value"), str):
                yield clause.get("test"), clause["value"]


class _ScopedBiomeResolver(CustomBiomeResolver):
    def __init__(self, references, declarations, allowed):
        plans, self.problem = {}, None
        for test, value in references:
            for entry in declarations.get((test, value), ()):
                label = "tag" if test == "has_biome_tag" else "identifier"
                member = entry.id or entry.source
                if entry.pack_uuid not in allowed:
                    self.problem = f"{member} is not visible through manifest dependencies"
                elif entry.reason is not None:
                    self.problem = f"{member}: {entry.reason}"
                else:
                    plans[entry.id] = entry.custom_biome
                    continue
                self.problem = f"unresolved custom biome {label}: {value} ({self.problem})"
                break
            if self.problem:
                break
        super().__init__(plans.values())

    def select(self, expression):
        if self.problem:
            raise ValueError(self.problem)
        return super().select(expression)


def _rule(definition, features, allowed, biomes):
    target, work, dependency_problem = None, 0, None

    def resolve_feature(identifier):
        nonlocal target, work, dependency_problem
        target, work, dependency_problem = features.resolve(identifier, allowed)
        return target.id if target is not None else None

    conditions = definition.body.get("conditions") if isinstance(definition.body, dict) else None
    expression = conditions.get("minecraft:biome_filter") if isinstance(conditions, dict) else None
    references = tuple(dict.fromkeys((test, value) for test, value in _selector_leaves(expression)
                                     if test in ("has_biome_tag", "is_biome")))
    custom = any(test == "is_biome" or (test, value) in biomes for test, value in references)
    if custom:
        result = plan_custom_biome_rule(definition.document, resolve_feature,
                                        _ScopedBiomeResolver(references, biomes, allowed))
    else:
        result = plan_feature_rule(definition.document, resolve_feature)
    if result.reason is None and definition.body["distribution"]["iterations"] * work > MAX_FEATURE_WORK:
        result = type(result)(result.id, reason=WORK_REASON)
    if result.reason is not None:
        if dependency_problem:
            result = replace(result, reason=f"{result.reason} ({dependency_problem})")
        return definition.entry(world_rule=result, reason=result.reason, manual=result.id is not None,
                                data=_data(definition))
    limitations = tuple(dict.fromkeys((*result.limitations, *target.limitations)))
    selector = {"biome_ids": list(result.biome_ids)} if custom else {"biome_selector": result.biome_selector}
    return definition.entry(world_rule=replace(result, limitations=limitations), manual=True, limitations=limitations,
                            data=_data(definition, emission="planned", attachment="planned", feature_id=result.feature_id,
                                       generation_step=result.generation_step, dimension=result.dimension, **selector))


def plan_world(definitions, indices, entries, closures, issues):
    if not indices:
        return
    blocks, structures = defaultdict(list), defaultdict(list)
    for index, entry in entries.items():
        definition = definitions[index]
        if entry.id is None or definition.pack.kind != "data":
            continue
        if entry.kind == "block" and definition.path.startswith("blocks/"):
            blocks[entry.id].append(entry)
        elif entry.kind == "structure" and definition.is_structure:
            structures[entry.id].append(entry)

    duplicate_keys = Counter((definitions[index].kind, definitions[index].id) for index in indices)
    outputs = {(kind, identifier.replace(":", "/", 1) + ".json"): identifier
               for kind, identifier in duplicate_keys if identifier is not None}
    conflicts = set()
    for (kind, path), identifier in outputs.items():
        # An ID ending in .json can collide with a parent directory of another ID.
        while "/" in path:
            path = path.rsplit("/", 1)[0]
            if parent := outputs.get((kind, path)):
                conflicts.update(((kind, parent), (kind, identifier)))

    features, rules, attached = [], [], set()
    biomes = defaultdict(list)
    for index in indices:
        definition = definitions[index]
        kind, identifier, uuid = definition.kind, definition.id, definition.pack.uuid
        reason = "; ".join(issues[uuid]) or definition.reason
        if not reason and identifier is not None:
            if duplicate_keys[kind, identifier] > 1:
                reason = f"duplicate {kind} identifier: {identifier}"
            elif (kind, identifier) in conflicts:
                reason = f"conflicting Java {kind} output: {identifier}"
            elif (kind == "world_feature" and identifier.startswith("minecraft:")
                  and not definition.document.keys().isdisjoint(_GRAPH_FAMILIES)):
                # Legacy translators already reject vanilla IDs in their own validation order.
                reason = "description.identifier must be a custom namespaced feature ID"
            else:
                namespace, name = identifier.split(":", 1)
                registry = _WORLDGEN_REGISTRIES[kind]
                try:
                    safe_path(f"src/generated/main/resources/data/{namespace}/worldgen/{registry}/{name}.json")
                    if len(name.rsplit("/", 1)[-1] + ".json") > 255:
                        raise InputError("worldgen output filename is too long")
                except InputError as exc:
                    reason = str(exc)
        if reason:
            entry = definition.entry(reason=reason, data=_data(definition))
        elif kind == "world_feature":
            entry = _feature(definition, closures[uuid], blocks, structures)
        elif kind == "biome":
            entry = _biome(definition)
        else:
            rules.append(index)
            continue
        entries[index] = entry
        if kind == "world_feature":
            features.append(index)
        elif kind == "biome":
            if identifier is not None:
                biomes["is_biome", identifier].append(entry)
            for tag in _biome_declarations(definition):
                biomes["has_biome_tag", tag].append(entry)
    graph = FeatureGraph(definitions, entries, features, closures)
    for index in rules:
        definition = definitions[index]
        entry = _rule(definition, graph, closures[definition.pack.uuid], biomes)
        entries[index] = entry
        if entry.reason is None:
            attached.add(entry.world_rule.feature_id)
    for index in indices:
        entry = entries[index]
        if entry.kind == "world_feature" and entry.reason is None and entry.id in attached:
            entries[index] = replace(entry, data={**entry.data, "attachment": "planned"})
