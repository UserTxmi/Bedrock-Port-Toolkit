"""Bounded Bedrock structure_template_feature placement plans for Java 26.3.

Integrate this planner as the template branch of the configured-feature planner.
Resolve a uniquely visible, planned structure Entry through the existing pack
lookup; this module does not reinterpret manifests or re-encode NBT. Keep
``template_id`` as a required *structure* edge, not a configured-feature child.
The same NBT must be emitted at data/<namespace>/structure/<path>.nbt; do not
attach or emit this feature if that edge is ineligible. Apply this same rule to
``block_dependencies`` (Java IDs of non-vanilla blocks in the site predicate).

A successful plan can emit the flat configured-feature JSON. Only existing
placed-feature/biome attachment planning can select it for native decoration.
Propagate limitations (manual-but-planned fidelity), and do not report native
load/generation or source equivalence from a plan alone.
"""
from dataclasses import dataclass
from math import prod

from .structure_states import JavaBlockState, rotate_size
from .template_native import (
    MAX_ALLOWLIST, MAX_DIMENSION, MAX_RADIUS, MAX_VOLUME, TEMPLATE_RUNTIME, TEMPLATE_TYPE,
)
from .world_composition_native import CompositionRuntime
from .world_features import FeatureTranslation, _block, _fields, _FORMAT, _Manual, _require, _resource_id
from .world_rules import _identifier


TEMPLATE_KIND = "minecraft:structure_template_feature"
# Clockwise viewed from above. Bedrock's authored south is retained as-is;
# the NBT converter may already have baked in a clockwise CLI rotation.
_FACINGS = ("south", "west", "north", "east")
_JAVA_ROTATIONS = ("none", "clockwise_90", "180", "counterclockwise_90")
_ALLOWLIST = "constraints.block_intersection.block_allowlist"
_ANCHOR_LOSS = "Java uses a centered X/Z footprint at the input Y; Bedrock anchor and seed-level parity are not verified."
_FACING_LOSS = "Java treats the authored template as south-facing; Bedrock source orientation has not been independently verified."
_GROUND_LOSS = "Java conservatively requires support below every footprint column, measured by a sturdy upper face."
_BURIAL_LOSS = "Java conservatively rejects columns whose world surface is above the footprint base."
_INTERSECTION_LOSS = "Java tests allowed intersection blocks across the entire bounding box, including omitted template cells."
_SEARCH_LOSS = "Java searches same-Y sites by squared horizontal distance; Bedrock search and tie order are not preserved."


@dataclass(frozen=True)
class TemplatePlacementPlan(FeatureTranslation):
    template_id: str | None = None
    block_dependencies: tuple[str, ...] = ()
    runtime: CompositionRuntime | None = None
    limitations: tuple[str, ...] = ()


def _match_blocks(value, resolve_match):
    if value is None or value == []:
        raise _Manual(f"{_ALLOWLIST} must explicitly list blocks")
    _require(isinstance(value, list), f"{_ALLOWLIST} must be an array")
    if len(value) > MAX_ALLOWLIST:
        raise _Manual(f"{_ALLOWLIST} exceeds the supported limit of {MAX_ALLOWLIST}")

    ids = []
    for i, block in enumerate(value):
        label = f"{_ALLOWLIST}[{i}]"

        def resolve(name, states):
            if states:
                raise _Manual(f"{label}: state-specific block matches are not translated")
            if name == "minecraft:air":
                return JavaBlockState(name, {})
            return resolve_match(name, states) if resolve_match is not None else None

        state, _ = _block(block, label, resolve)
        ids.append(state.id)
    return list(dict.fromkeys(ids))


def _template(name, resolve_template):
    entry, problem = resolve_template(name) if resolve_template is not None else (None, None)
    if entry is not None:
        problem = entry.reason or problem
    if (problem or entry is None or entry.kind != "structure" or not isinstance(entry.structure_nbt, bytes)
            or not entry.structure_nbt or not entry.data or entry.data.get("nbt") != "encoded"):
        detail = f" ({problem})" if problem else ""
        raise _Manual(f"structure_name: no emitted Java template for {name}{detail}")
    _require(_resource_id(entry.id) and not entry.id.startswith("minecraft:"),
             f"structure_name: invalid Java template resolution for {name}")
    baked = entry.data.get("rotation")
    try:
        size = rotate_size(entry.data.get("source_size"), baked)
    except ValueError as exc:
        raise _Manual(f"structure_name: unverified baked rotation for {name}") from exc
    actual_size = entry.data.get("size")
    if not isinstance(actual_size, (list, tuple)) or tuple(actual_size) != size:
        raise _Manual(f"structure_name: inconsistent converted footprint for {name}")
    if max(size) > MAX_DIMENSION or prod(size) > MAX_VOLUME:
        raise _Manual(f"structure_name: {name} exceeds the native footprint limit")
    return entry.id, size, baked


def plan_template_placement(document, *, resolve_template=None, resolve_match=None):
    """Plan one decoded feature with caller-scoped template and block resolution.

    ``resolve_template(source_id)`` returns ``(Entry | None, reason | None)``
    from the existing structure lookup. ``resolve_match(source_id, {})``
    returns a JavaBlockState for a verified whole-block match, including all
    states, or None. A source template is expected to be authored facing south.
    """
    identifier = None
    try:
        _require(isinstance(document, dict) and document.keys() == {"format_version", TEMPLATE_KIND},
                 "expected exactly one structure_template_feature definition and format_version")
        version = document["format_version"]
        _require(isinstance(version, str) and _FORMAT.fullmatch(version), "unsupported feature format_version")
        body = document[TEMPLATE_KIND]
        _require(isinstance(body, dict), f"{TEMPLATE_KIND} must be an object")
        description = _fields(body.get("description"), {"identifier"}, "description")
        identifier = _identifier(description.get("identifier"),
                                 "description.identifier must be a custom namespaced feature ID", placed=True)
        _fields(body, {"description", "structure_name", "facing_direction", "adjustment_radius", "constraints"},
                "structure_template_feature")
        name = body.get("structure_name")
        _require(_resource_id(name), "structure_name must be a namespaced template ID")
        # Bedrock documents random as the default, not a fixed authored facing.
        facing = body.get("facing_direction", "random")
        if facing not in (*_FACINGS, "random"):
            raise _Manual("facing_direction: expected an explicit fixed cardinal direction")
        radius = body.get("adjustment_radius", 0)
        _require(type(radius) is int and radius >= 0, "adjustment_radius must be a nonnegative integer")
        if radius > MAX_RADIUS:
            raise _Manual(f"adjustment_radius exceeds the supported limit of {MAX_RADIUS}")

        config = {"type": TEMPLATE_TYPE}
        losses = [_ANCHOR_LOSS, _FACING_LOSS]
        constraints = _fields(body.get("constraints", {}), {"grounded", "unburied", "block_intersection"}, "constraints")
        for key, loss in (("grounded", _GROUND_LOSS), ("unburied", _BURIAL_LOSS)):
            if key in constraints:
                _fields(constraints[key], set(), f"constraints.{key}")
                config[key] = True
                losses.append(loss)
        if "block_intersection" in constraints:
            constraint = _fields(constraints["block_intersection"], {"block_allowlist"}, "constraints.block_intersection")
            config["block_allowlist"] = _match_blocks(constraint.get("block_allowlist"), resolve_match)
            losses.append(_INTERSECTION_LOSS)
        if radius:
            config["adjustment_radius"] = radius
            losses.append(_SEARCH_LOSS)
        target, size, baked = _template(name, resolve_template)
        # A uniform quarter-turn of an already rotated template is still uniform.
        rotation = "random" if facing == "random" else _JAVA_ROTATIONS[(_FACINGS.index(facing) - baked // 90) % 4]
        config.update(template=target, size=list(size), rotation=rotation)
        blocks = tuple(block for block in config.get("block_allowlist", ()) if not block.startswith("minecraft:"))
        return TemplatePlacementPlan(identifier, "automatic", configured_feature=config, template_id=target,
                                     block_dependencies=blocks, runtime=TEMPLATE_RUNTIME, limitations=tuple(losses))
    except _Manual as exc:
        return TemplatePlacementPlan(identifier, "manual", reason=str(exc))
    except ValueError as exc:
        return TemplatePlacementPlan(identifier, "unsupported", reason=str(exc))
