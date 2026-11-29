"""Translate Bedrock configured features to Java 26.3 worldgen/feature JSON.

Java 26.3 uses flat feature codecs (no `config` wrapper). An automatic result
only means the configured feature can be emitted: it does not supply a placed
feature, biome selection, generation settings, or evidence of natural spawning.
"""
from collections.abc import Callable, Mapping
from dataclasses import dataclass
import re

from .block_rules import _block_id
from .reader import InputError, safe_path
from .structure_states import JavaBlockState
from .world_rules import _identifier as _feature_identifier


BlockResolver = Callable[[str, Mapping[str, object]], JavaBlockState | None]
StructureResolver = Callable[[str, str], str | None]

_FORMAT = re.compile(r"1\.[0-9]+\.[0-9]+")
_RESOURCE = re.compile(r"[a-z0-9_.-]+:[a-z0-9_./-]+")
# Reviewed modern Bedrock/Java 26.3 whole-block identities and default states.
# These mappings certify the block, not any placement or survival rules.
_STATELESS_PLANTS = {
    "minecraft:short_grass", "minecraft:fern", "minecraft:dandelion",
    "minecraft:poppy", "minecraft:pink_tulip", "minecraft:blue_orchid",
}


@dataclass(frozen=True)
class FeatureTranslation:
    identifier: str | None
    status: str
    configured_feature: dict | None = None
    reason: str | None = None


class _Manual(ValueError):
    pass


def _require(condition, reason):
    if not condition:
        raise InputError(reason)


def _fields(value, allowed, label):
    _require(isinstance(value, dict), f"{label} must be an object")
    extra = value.keys() - allowed
    if extra:
        raise _Manual(f"unsupported {label} fields: {', '.join(sorted(extra))}")
    return value


def _resource_id(value):
    if not isinstance(value, str) or not _RESOURCE.fullmatch(value):
        return False
    try:
        safe_path(value.replace(":", "/", 1))
    except InputError:
        return False
    return True


def _block(value, label, resolve):
    states = {}
    if isinstance(value, dict):
        spec = _fields(value, {"name", "states"}, label)
        name, states = spec.get("name"), spec.get("states", {})
        _require(isinstance(states, dict) and all(type(v) in (bool, int, str) for v in states.values()),
                 f"{label}.states must be an object of string, integer, or boolean values")
    elif isinstance(value, list):
        raise _Manual(f"{label}: weighted block choices are not translated")
    else:
        name = value
    if isinstance(name, str) and ":" not in name:
        name = f"minecraft:{name}"
    _require(_block_id(name), f"{label}: invalid Bedrock block identifier")
    state = resolve(name, dict(states)) if resolve is not None else None
    if state is None:
        raise _Manual(f"{label}: unresolved block {name}")
    _require(isinstance(state, JavaBlockState) and _resource_id(state.id)
             and isinstance(state.properties, Mapping) and all(isinstance(k, str) and isinstance(v, str)
                                                                for k, v in state.properties.items()),
             f"{label}: invalid Java block resolution for {name}")
    return state, bool(states)


def _java_state(state):
    return {"id": state.id, "properties": dict(state.properties)} if state.properties else state.id


def _block_list(value, label):
    if value is None or value == []:
        raise _Manual(f"{label} must explicitly list blocks")
    _require(isinstance(value, list), f"{label} must be an array")
    return value


def _ore(body, resolve):
    _fields(body, {"description", "count", "discard_chance_on_air_exposure", "replace_rules"}, "ore_feature")
    size = body.get("count")
    _require(type(size) is int and 1 <= size <= 64, "count must be an integer from 1 to 64")
    # In 26.3, the size-1 and size-2 ellipsoids cannot reach a block center.
    if size < 3:
        raise _Manual(f"count={size}: Java ore veins of this size cannot place blocks")
    chance = body.get("discard_chance_on_air_exposure", 0.0)
    _require(type(chance) in (int, float) and 0 <= chance <= 1,
             "discard_chance_on_air_exposure must be a number from 0 to 1")
    rules = body.get("replace_rules")
    if rules is None or rules == []:
        raise _Manual("replace_rules must explicitly list ore replacement rules")
    _require(isinstance(rules, list), "replace_rules must be an array")
    targets, seen = [], {}
    for i, value in enumerate(rules):
        path = f"replace_rules[{i}]"
        rule = _fields(value, {"places_block", "may_replace"}, path)
        state, _ = _block(rule.get("places_block"), f"{path}.places_block", resolve)
        output = _java_state(state)
        for j, value in enumerate(_block_list(rule.get("may_replace"), f"{path}.may_replace")):
            label = f"{path}.may_replace[{j}]"
            match, exact = _block(value, label, resolve)
            properties = tuple(sorted(match.properties.items())) if exact else None
            prior = seen.setdefault(match.id, set())
            # Each matching Java target can independently retry the air check.
            if None in prior or (prior and properties is None) or properties in prior:
                raise _Manual(f"{label}: target overlaps an earlier replacement rule")
            prior.add(properties)
            predicate = ({"predicate_type": "minecraft:blockstate_match", "block_state": _java_state(match)}
                         if exact else {"predicate_type": "minecraft:block_match", "block": match.id})
            targets.append({"target": predicate, "state": output})
    return {"type": "minecraft:ore", "size": size, "discard_chance_on_air_exposure": float(chance),
            "targets": targets}


def _matching_blocks(value, label, resolve):
    ids = []
    for i, value in enumerate(_block_list(value, label)):
        path = f"{label}[{i}]"
        state, exact = _block(value, path, resolve)
        if exact:
            raise _Manual(f"{path}: state-specific placement predicates are not translated")
        ids.append(state.id)
    return {"type": "minecraft:matching_blocks", "blocks": list(dict.fromkeys(ids))}


def _with_vegetation(resolve):
    def resolve_block(name, states):
        state = resolve(name, states) if resolve is not None else None
        if state is None and not states and name in _STATELESS_PLANTS:
            return JavaBlockState(name, {})
        return state
    return resolve_block


def _single_block(body, resolve, resolve_match):
    _fields(body, {"description", "places_block", "enforce_placement_rules", "enforce_survivability_rules",
                   "may_replace", "may_attach_to"}, "single_block_feature")
    for field, reason in (
        ("enforce_placement_rules", "Bedrock placement rules are not translated"),
        ("enforce_survivability_rules", "equivalent Java survival rules are not proven"),
    ):
        flag = body.get(field)
        _require(type(flag) is bool, f"{field} must be a boolean")
        if flag:
            raise _Manual(f"{field}: {reason}")
    state, _ = _block(body.get("places_block"), "places_block", _with_vegetation(resolve))
    resolve_match = _with_vegetation(resolve_match)
    predicate = _matching_blocks(body.get("may_replace"), "may_replace", resolve_match)
    if "may_attach_to" in body:
        attachment = body["may_attach_to"]
        _require(isinstance(attachment, dict), "may_attach_to must be an object")
        if "bottom" not in attachment or attachment.keys() - {"bottom", "top"}:
            raise _Manual("may_attach_to: only a bottom attachment is translated")
        predicates = [predicate]
        for face, dy in (("bottom", -1), ("top", 1)):
            if face not in attachment:
                continue
            blocks = attachment[face]
            if isinstance(blocks, str):
                blocks = [blocks]
            neighbor = _matching_blocks(blocks, f"may_attach_to.{face}", resolve_match)
            neighbor["offset"] = [0, dy, 0]
            predicates.append(neighbor)
        predicate = {"type": "minecraft:all_of", "predicates": predicates}
    # SimpleBlockFeature always checks canSurvive; ReplaceBlockFeature doesn't.
    # Filter as a placed child so a failed predicate also fails the feature.
    return {"type": "minecraft:sequence", "features": [{
        "feature": {"type": "minecraft:replace_single_block", "targets": [
            {"target": {"predicate_type": "minecraft:always_true"}, "state": _java_state(state)},
        ]},
        "placement": [{"type": "minecraft:block_predicate_filter", "predicate": predicate}],
    }]}


def _structure(body, resolve):
    _fields(body, {"description", "structure_name", "facing_direction", "adjustment_radius", "constraints"},
            "structure_template_feature")
    name = body.get("structure_name")
    _require(_resource_id(name), "structure_name must be a namespaced template ID")
    constraints = body.get("constraints", {})
    _require(isinstance(constraints, dict), "constraints must be an object")
    if constraints:
        raise _Manual("constraints: native template placement cannot enforce " + ", ".join(sorted(constraints)))
    radius = body.get("adjustment_radius", 0)
    _require(type(radius) is int and radius >= 0, "adjustment_radius must be a nonnegative integer")
    if radius:
        raise _Manual("adjustment_radius: native template placement does not search for a site")
    facing = body.get("facing_direction")
    if facing not in ("north", "east", "south", "west"):
        raise _Manual("facing_direction: a fixed cardinal facing must be explicit and verified")
    target = resolve(name, facing) if resolve is not None else None
    if target is None:
        raise _Manual(f"structure_name: no template with verified Java anchor and facing for {name}")
    _require(_resource_id(target), f"structure_name: invalid Java template resolution for {name}")
    return {"type": "minecraft:template", "templates": [{"data": {"id": target, "rotations": ["none"]}, "weight": 1}]}


def translate_feature(document: object, *, resolve_block: BlockResolver | None = None,
                      resolve_structure: StructureResolver | None = None,
                      resolve_single_block_match: BlockResolver | None = None) -> FeatureTranslation:
    """Translate one decoded Bedrock feature document without reading or writing files.

    Resolve blocks in the owning pack's dependency scope. Reuse verified block
    rules (e.g. translate_palette_entry where applicable), never string-match
    unverified registrations. The callback receives a namespaced Bedrock ID and
    requested states ({} when omitted). Return the Java default/placed state
    for unspecified states; for name-only predicates, certify the mapped ID
    covers the same block and all its states. Nonempty state predicates require
    an exact full-state equivalence, not a partial match filled with defaults.
    Return None when any applicable equivalence cannot be established.

    Ore count becomes Java vein size, not an exact block count: vein shape,
    exposure sampling, and seed-level parity are not preserved. Single-block
    placement requires both enforcement flags to be explicitly false and a
    whole-block replacement allowlist. An optional bottom attachment may also
    require a top match; both neighbor checks and the replacement must pass.
    Rotation, side/count constraints, and state-specific matches are not lowered.
    Supply resolve_single_block_match when single-block predicate equivalence
    differs from placement equivalence. If omitted, resolve_block handles both.
    If the resolver returns None, reviewed stateless vanilla plants may resolve
    directly; custom IDs and explicit states always need the supplied resolver.

    Resolve templates only when the converted NBT is available, has the requested
    fixed facing already baked in, and Java's centered X/Z placement origin and
    Y offset are verified against the source. An ID from NBT conversion alone
    is not that proof. Constrained templates would need a registered feature
    codec that checks the footprint (grounding, burial and intersections) and
    preserves site search and facing before placing the existing Java NBT.
    """
    identifier = None
    try:
        _require(isinstance(document, dict), "configured feature document must be an object")
        keys = document.keys() - {"format_version"}
        _require(len(keys) == 1 and _block_id(next(iter(keys))),
                 "expected exactly one namespaced configured feature definition")
        kind, = keys
        version = document.get("format_version")
        _require(isinstance(version, str) and _FORMAT.fullmatch(version), "unsupported feature format_version")
        body = document[kind]
        _require(isinstance(body, dict), f"{kind} must be an object")
        description = _fields(body.get("description"), {"identifier"}, "description")
        try:
            identifier = _feature_identifier(description.get("identifier"),
                                             "description.identifier must be a custom namespaced feature ID", placed=True)
        except ValueError as exc:
            raise InputError(str(exc)) from exc
        if kind == "minecraft:ore_feature":
            result = _ore(body, resolve_block)
        elif kind == "minecraft:single_block_feature":
            resolve_match = resolve_block if resolve_single_block_match is None else resolve_single_block_match
            result = _single_block(body, resolve_block, resolve_match)
        elif kind == "minecraft:structure_template_feature":
            result = _structure(body, resolve_structure)
        elif kind == "minecraft:tree_feature":
            raise _Manual("tree_feature: equivalent trunk, canopy, and growth rules are not proven")
        elif kind in {"minecraft:biome", "minecraft:client_biome", "minecraft:feature_rules"}:
            raise InputError(f"{kind.split(':', 1)[1]} is not a configured feature")
        else:
            raise InputError(f"configured feature type is not translated: {kind}")
        return FeatureTranslation(identifier, "automatic", configured_feature=result)
    except _Manual as exc:
        return FeatureTranslation(identifier, "manual", reason=str(exc))
    except InputError as exc:
        return FeatureTranslation(identifier, "unsupported", reason=str(exc))
