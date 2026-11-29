"""Plan Bedrock composition features for the flat Java 26.3 feature registry.

Emit the returned JSON at data/<java_namespace>/worldgen/feature/<java_path>.json
using the caller's mapped ID. Children must already be available in that same
registry. Only aggregate early-out modes need the returned runtime artifact;
no composition requires additional JSON files. A plan is not a biome attachment,
runtime test, or guarantee of seed/terrain equivalence.

Limits: nonempty lists of at most 256 children and positive integer weights
with signed-32-bit total. Scatter accepts 0..4096 iterations, integer local
offsets or inclusive integer uniform extents within -16..16, all six axis
orders, and a single gate per invocation (whole percentage or exact rational
with signed-32-bit reduced denominator). Molang, floor projection and other
distributions are not lowered. Aggregate success means at least one attempted
child succeeds; Java uses declared list order for side effects and early-out.
"""
from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction

from .world_composition_native import AGGREGATE_RUNTIME, AGGREGATE_TYPE, CompositionRuntime, MAX_FEATURES
from .world_features import _fields, _FORMAT, _Manual, _require
from .world_rules import _identifier, _integer


WEIGHTED = "minecraft:weighted_random_feature"
SCATTER = "minecraft:scatter_feature"
AGGREGATE = "minecraft:aggregate_feature"
COMPOSITION_KINDS = frozenset((WEIGHTED, SCATTER, AGGREGATE))

_MAX_WEIGHT = 2_147_483_647  # WeightedRandom#getTotalWeight
_MAX_ITERATIONS = 4096  # CountPlacement codec
_MAX_OFFSET = 16  # OffsetPlacement codec
_SCATTER_CONTROLS = {"iterations", "x", "y", "z", "scatter_chance", "coordinate_eval_order", "project_input_to_floor"}


@dataclass(frozen=True)
class CompositionPlan:
    identifier: str | None
    status: str
    dependencies: tuple[str, ...] = ()
    configured_feature: dict | None = None
    reason: str | None = None
    runtime: CompositionRuntime | None = None
    limitations: tuple[str, ...] = ()


def _document(document):
    _require(isinstance(document, dict) and len(document) == 2 and "format_version" in document,
             "expected exactly one composition feature definition and format_version")
    kind, = document.keys() - {"format_version"}
    _require(kind in COMPOSITION_KINDS, "not a supported composition feature family")
    version = document["format_version"]
    _require(isinstance(version, str) and _FORMAT.fullmatch(version), "unsupported feature format_version")
    body = document[kind]
    _require(isinstance(body, dict), f"{kind} must be an object")
    description = body.get("description")
    _require(isinstance(description, dict), "description must be an object")
    # The owning pack may override a minecraft:* Bedrock feature. Only the
    # emitter/graph decides the safe Java ID, never this source identifier.
    identifier = _identifier(description.get("identifier"), "description.identifier must be a namespaced feature ID")
    return kind, body, identifier


def _references(kind, body):
    if kind == SCATTER:
        return (_identifier(body.get("places_feature"), "places_feature must be a namespaced feature ID"),)
    features = body.get("features")
    _require(isinstance(features, list) and features, "features must be a nonempty array")
    if len(features) > MAX_FEATURES:
        raise _Manual(f"features exceeds the limit of {MAX_FEATURES} entries")
    refs = []
    for i, value in enumerate(features):
        field = f"features[{i}]"
        if kind == WEIGHTED:
            _require(isinstance(value, list) and len(value) == 2, f"{field} must be a [feature ID, weight] pair")
            value = value[0]
            field += "[0]"
        refs.append(_identifier(value, f"{field} must be a namespaced feature ID"))
    return tuple(refs)


def composition_dependencies(document: object) -> tuple[str, ...]:
    """Return first-seen distinct source child IDs, or raise ValueError atomically.

    Validate the document envelope and reference fields, not other behavioral
    controls. Unknown controls do not hide known edges, but also cannot create
    edges. Call plan_composition for eligibility; ordering and multiplicity
    are preserved in the configured feature, not in this graph edge list.
    """
    kind, body, _ = _document(document)
    return tuple(dict.fromkeys(_references(kind, body)))


def _weights(body):
    weights = []
    for i, (_, weight) in enumerate(body["features"]):
        _require(type(weight) is int and weight > 0, f"features[{i}][1] must be a positive integer weight")
        weights.append(weight)
    if sum(weights) > _MAX_WEIGHT:
        raise _Manual(f"sum of weights exceeds {_MAX_WEIGHT}")
    return weights


def _placed(ref, *placement):
    return {"feature": ref, "placement": list(placement)}


def _weighted(placements, weights):
    return {"type": "minecraft:weighted_random_selector", "features": [
        {"data": child, "weight": weight} for child, weight in zip(placements, weights, strict=True)
    ]}


def _chance(value):
    if isinstance(value, str):
        raise _Manual("scatter_chance: Molang is not translated")
    if type(value) is float:
        # Do not infer a rational from a decoded floating-point percentage.
        raise _Manual("scatter_chance: floating-point percentages are not translated")
    if type(value) is int:
        numerator, denominator = value, 100
    else:
        value = _fields(value, {"numerator", "denominator"}, "scatter_chance")
        numerator, denominator = value.get("numerator"), value.get("denominator")
    _require(type(denominator) is int and denominator > 0 and _integer(numerator, 0, denominator),
             "invalid scatter_chance probability")
    chance = Fraction(numerator, denominator)
    if chance.denominator > _MAX_WEIGHT:
        raise _Manual(f"scatter_chance: reduced denominator exceeds {_MAX_WEIGHT}")
    return chance


def _axis(axis, value):
    if isinstance(value, str):
        raise _Manual(f"{axis}: Molang is not translated")
    if type(value) is int:
        low = high = value
    else:
        _require(isinstance(value, dict) and isinstance(value.get("distribution"), str),
                 f"{axis} must be an integer or a distribution")
        mode = value["distribution"]
        if mode != "uniform":
            raise _Manual(f"{axis}: distribution {mode} is not translated")
        extent = _fields(value, {"distribution", "extent"}, axis).get("extent")
        _require(isinstance(extent, list) and len(extent) == 2 and all(type(n) is int for n in extent)
                 and extent[0] <= extent[1], f"{axis}.extent must be two ordered integers")
        low, high = extent
    if not -_MAX_OFFSET <= low <= high <= _MAX_OFFSET:
        raise _Manual(f"{axis}: offsets must be within -{_MAX_OFFSET}..{_MAX_OFFSET}")
    return low if type(value) is int else {"type": "minecraft:uniform", "min_inclusive": low, "max_inclusive": high}


def _count(count):
    return {"type": "minecraft:count", "count": count}


def _scatter_controls(body):
    if "distribution" in body:
        if body.keys() & _SCATTER_CONTROLS:
            raise _Manual("cannot mix nested and top-level scatter controls")
        _fields(body, {"description", "places_feature", "distribution"}, "scatter_feature")
        controls = _fields(body["distribution"], _SCATTER_CONTROLS, "distribution")
    else:
        controls = _fields(body, {"description", "places_feature"} | _SCATTER_CONTROLS, "scatter_feature")
    count = controls.get("iterations")
    if isinstance(count, str):
        raise _Manual("iterations: Molang is not translated")
    _require(type(count) is int and count >= 0, "iterations must be a nonnegative integer")
    if count > _MAX_ITERATIONS:
        raise _Manual(f"iterations exceeds the limit of {_MAX_ITERATIONS}")
    projection = controls.get("project_input_to_floor", False)
    _require(type(projection) is bool, "project_input_to_floor must be a boolean")
    if projection:
        raise _Manual("project_input_to_floor is not translated")
    order = controls.get("coordinate_eval_order", "xzy")
    _require(isinstance(order, str) and len(order) == 3 and set(order) == set("xyz"),
             "coordinate_eval_order must be a permutation of xyz")
    axes = {axis: _axis(axis, controls.get(axis)) for axis in order}
    chance = _chance(controls.get("scatter_chance", 100))
    # An offset modifier samples X,Y,Z. Put just one axis in each modifier
    # when a provider is random so declared evaluation order is retained.
    if all(type(value) is int for value in axes.values()):
        offsets = [{"type": "minecraft:offset", **axes}]
    else:
        offsets = [{"type": "minecraft:offset", "x": 0, "y": 0, "z": 0, axis: value}
                   for axis, value in axes.items() if value != 0]
    return chance, [_count(count), *offsets]


def _scatter(child, chance, modifiers):
    attempt = _placed(child, *(modifiers if chance else [_count(0)]))
    if chance in (0, 1):
        return {"type": "minecraft:overlay", "features": [attempt]}
    # The rejected branch must return false: no_op itself returns true,
    # whereas count=0 never invokes it and the placer returns false instead.
    skip = _placed({"type": "minecraft:no_op"}, _count(0))
    return _weighted((attempt, skip), (chance.numerator, chance.denominator - chance.numerator))


def plan_composition(document: object, *, resolve_feature: Callable[[str], str | None]) -> CompositionPlan:
    """Plan one decoded composition, without file I/O or recursive resolution.

    Resolve each distinct source ID in the owning pack's visibility scope to
    an eligible Java configured-feature ID (or None). The caller owns cycles,
    cumulative work/depth budgets, ID ownership, and compatible child success
    semantics. Child positions are local to this invocation; this planner
    does not create placed-feature registry entries or biome attachments.
    """
    identifier, dependencies = None, ()
    try:
        kind, body, identifier = _document(document)
        refs = _references(kind, body)
        dependencies = tuple(dict.fromkeys(refs))
        _fields(body["description"], {"identifier"}, "description")
        runtime = None
        limitations = ("Java and Bedrock terrain, random streams, and resulting placements can differ.",)
        if kind == WEIGHTED:
            _fields(body, {"description", "features"}, "weighted_random_feature")
            weights = _weights(body)
        elif kind == SCATTER:
            chance, modifiers = _scatter_controls(body)
        else:
            _fields(body, {"description", "features", "early_out"}, "aggregate_feature")
            mode = body.get("early_out", "none")
            if mode not in ("none", "first_success", "first_failure"):
                raise _Manual("unsupported aggregate early_out")
            limitations += ("Java uses feature-list order for aggregates; Bedrock does not guarantee sibling order. "
                            "Order-sensitive interactions can differ.",)

        targets = {}
        for ref in dependencies:
            target = resolve_feature(ref)
            if target is None:
                raise _Manual(f"unresolved configured feature: {ref}")
            targets[ref] = _identifier(target, f"invalid Java configured feature ID for {ref}")
        children = [targets[ref] for ref in refs]
        if kind == WEIGHTED:
            configured = _weighted(map(_placed, children), weights)
        elif kind == SCATTER:
            configured = _scatter(children[0], chance, modifiers)
        elif mode == "none":
            configured = {"type": "minecraft:overlay", "features": list(map(_placed, children))}
        else:
            runtime = AGGREGATE_RUNTIME
            configured = {"type": AGGREGATE_TYPE, "features": children, "early_out": mode}
        return CompositionPlan(identifier, "automatic", dependencies, configured, runtime=runtime, limitations=limitations)
    except _Manual as exc:
        return CompositionPlan(identifier, "manual", dependencies, reason=str(exc))
    except ValueError as exc:
        return CompositionPlan(identifier, "unsupported", dependencies, reason=str(exc))
