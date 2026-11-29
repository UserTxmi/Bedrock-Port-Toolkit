"""Plan the bounded worldgen subset against pack-visible converted registries."""
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
import re

from .reader import InputError, read_json, safe_path
from .structure_states import CustomBlockDependency, JavaBlockState, translate_palette_entry
from .world_composition import COMPOSITION_KINDS, plan_composition
from .world_features import FeatureTranslation, translate_feature
from .world_graph import FeatureGraph, MAX_FEATURE_WORK, WORK_REASON
from .world_rules import _identifier as _world_identifier, plan_feature_rule
from .world_trees import TreeTranslation, translate_tree


WORLD_KINDS = {"world_feature": "features", "feature_rule": "feature_rules", "biome": "biomes"}
_FOLDERS = {folder: kind for kind, folder in WORLD_KINDS.items()}
_VERSION = re.compile(r"1\.[0-9]+\.[0-9]+")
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
        if len(keys) != 1:
            raise InputError("expected exactly one minecraft definition type")
        key, = keys
        body = document[key]
        description = body.get("description") if isinstance(body, dict) else None
        if isinstance(description, dict):
            try:
                definition.id = _world_identifier(description.get("identifier"), "invalid worldgen identifier")
            except ValueError:
                pass
        definition.document, definition.body = document, body
        if ((definition.kind == "biome" and key != "minecraft:biome")
                or (definition.kind == "feature_rule" and key != "minecraft:feature_rules")):
            raise InputError(f"unsupported definition type: {key}")
    except InputError as exc:
        definition.reason = str(exc)


def _data(definition, *, emission="not_planned", attachment="not_planned", **options):
    data = {"emission": emission, "attachment": attachment, "parity": "not_verified",
            "native_evidence": {"load": "not_run", "natural_generation": "not_run"}, **options}
    if definition.document is not None:
        data["source_type"] = next(key for key in definition.document if key.startswith("minecraft:"))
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
            return translate_palette_entry(name, states).state
        target, problem = _lookup(blocks, name, allowed)
        if target is None:
            block_problem = problem
            return None
        family = "cube" if target.block_plan is None else target.block_plan.family
        return translate_palette_entry(name, states, resolve_custom=lambda _: CustomBlockDependency(target.id, family)).state

    def resolve_single_block_placement(name, states):
        if name == "minecraft:snow_layer" and not states:
            return JavaBlockState("minecraft:snow", {"layers": "1"})
        return resolve_block(name, states)

    def resolve_single_block_match(name, states):
        if not states and name in _SINGLE_BLOCK_MATCHES:
            return JavaBlockState(name, {})
        return resolve_block(name, states)

    def resolve_structure(name, facing):
        target, problem = _lookup(structures, name, allowed)
        if target is not None and target.structure_nbt:
            template["template_candidate"] = target.id
        elif problem:
            template["template_dependency_reason"] = problem
        # NBT and CLI rotation do not certify the worldgen anchor or facing.
        return None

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
    else:
        resolve_placement = resolve_single_block_placement if key == "minecraft:single_block_feature" else resolve_block
        result = translate_feature(definition.document, resolve_block=resolve_placement,
                                   resolve_structure=resolve_structure, resolve_single_block_match=resolve_single_block_match)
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
    version = definition.document.get("format_version")
    if (not isinstance(version, str) or not _VERSION.fullmatch(version) or definition.id is None
            or definition.id.startswith("minecraft:") or not isinstance(definition.body.get("components"), dict)):
        return definition.entry(reason="expected a custom minecraft:biome with a supported format and components",
                                data=_data(definition))
    return definition.entry(reason="Manually register a Java biome and recreate its climate, terrain, surfaces and tag membership.",
                            manual=True, data=_data(definition))


def _rule(definition, features, allowed):
    target, work, dependency_problem = None, 0, None

    def resolve_feature(identifier):
        nonlocal target, work, dependency_problem
        target, work, dependency_problem = features.resolve(identifier, allowed)
        return target.id if target is not None else None

    result = plan_feature_rule(definition.document, resolve_feature)
    if result.reason is None and definition.body["distribution"]["iterations"] * work > MAX_FEATURE_WORK:
        result = replace(result, reason=WORK_REASON, placed_feature=None)
    if result.reason is not None:
        if dependency_problem:
            result = replace(result, reason=f"{result.reason} ({dependency_problem})")
        return definition.entry(world_rule=result, reason=result.reason, manual=result.id is not None,
                                data=_data(definition))
    limitations = tuple(dict.fromkeys((*result.limitations, *target.limitations)))
    return definition.entry(world_rule=replace(result, limitations=limitations), manual=True, limitations=limitations,
                            data=_data(definition, emission="planned", attachment="planned", feature_id=result.feature_id,
                                       biome_selector=result.biome_selector,
                                       generation_step=result.generation_step, dimension=result.dimension))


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
               for kind, identifier in duplicate_keys if identifier is not None and kind != "biome"}
    conflicts = set()
    for (kind, path), identifier in outputs.items():
        # An ID ending in .json can collide with a parent directory of another ID.
        while "/" in path:
            path = path.rsplit("/", 1)[0]
            if parent := outputs.get((kind, path)):
                conflicts.update(((kind, parent), (kind, identifier)))

    features, rules, attached = [], [], set()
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
            elif kind != "biome":
                namespace, name = identifier.split(":", 1)
                registry = "feature" if kind == "world_feature" else "placed_feature"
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
    graph = FeatureGraph(definitions, entries, features, closures)
    for index in rules:
        definition = definitions[index]
        entry = _rule(definition, graph, closures[definition.pack.uuid])
        entries[index] = entry
        if entry.reason is None:
            attached.add(entry.world_rule.feature_id)
    for index in indices:
        entry = entries[index]
        if entry.kind == "world_feature" and entry.reason is None and entry.id in attached:
            entries[index] = replace(entry, data={**entry.data, "attachment": "planned"})
