"""Bounded Bedrock trees as native Java 26.3 configured features."""
from dataclasses import dataclass

from .reader import InputError
from .structure_states import JavaBlockState
from .world_features import (
    BlockResolver, FeatureTranslation, _FORMAT, _Manual, _block, _block_list,
    _feature_identifier, _fields, _java_state, _matching_blocks, _require,
)


@dataclass(frozen=True)
class TreeTranslation(FeatureTranslation):
    limitations: tuple[str, ...] = ()


def _positive(value, limit, label):
    _require(type(value) is int and value > 0, f"{label} must be a positive integer")
    if value > limit:
        raise _Manual(f"{label}: maximum {value} exceeds the bounded native placement envelope ({limit})")
    return value


def _interval(value, limit, label):
    if isinstance(value, dict):
        _fields(value, {"range_min", "range_max"}, label)
        lo = _positive(value.get("range_min"), limit, f"{label}.range_min")
        hi = _positive(value.get("range_max"), limit, f"{label}.range_max")
        _require(lo <= hi, f"{label} range_min must not exceed range_max")
        return lo, hi
    n = _positive(value, limit, label)
    return n, n


# Java 26.3 ships the vertical birch log/leaves in its birch feature and the
# same moss block ID. Scope these defaults to the new shape.
_FANCY_DEFAULTS = {"minecraft:birch_log": {"axis": "y"}, "minecraft:birch_leaves": {},
                   "minecraft:moss_block": {}}
_PRESERVED_SOILS = {"minecraft:dirt", "minecraft:coarse_dirt", "minecraft:moss_block", "minecraft:podzol"}


def _fancy_trunk_bounds(trunk):
    label = "fancy_trunk"
    _fields(trunk, {"trunk_block", "trunk_height", "trunk_width", "width_scale", "foliage_altitude_factor", "branches"}, label)
    height_label = f"{label}.trunk_height"
    height = _fields(trunk.get("trunk_height"), {"base", "variance", "scale"}, height_label)
    branches = _fields(trunk.get("branches"), {"density", "slope", "min_altitude_factor"}, f"{label}.branches")
    altitude = trunk.get("foliage_altitude_factor")
    _require(type(altitude) in (int, float) and 0 <= altitude <= 1,
             "fancy_trunk.foliage_altitude_factor must be a number from 0 to 1")
    for key in ("density", "slope", "min_altitude_factor"):
        value = branches.get(key)
        _require(type(value) in (int, float) and 0 <= value <= 1,
                 f"fancy_trunk.branches.{key} must be a number from 0 to 1")
    if any(branches.values()):
        raise _Manual("fancy_trunk.branches: only zero branch controls are translated")
    width, width_scale, height_scale = trunk.get("trunk_width"), trunk.get("width_scale"), height.get("scale")
    _require(type(width) is int and width > 0, f"{label}.trunk_width must be a positive integer")
    for path, value in ((f"{label}.width_scale", width_scale), (f"{height_label}.scale", height_scale)):
        _require(type(value) in (float, int) and 0 < value < float("inf"), f"{path} must be a positive finite number")
    if (width, width_scale, height_scale) != (1, 1, 1):
        raise _Manual("fancy_trunk: only unit trunk width and scales are translated")
    lo = _positive(height.get("base"), 15, f"{height_label}.base")
    variance = height.get("variance")
    _require(type(variance) is int and variance >= 0, f"{height_label}.variance must be a nonnegative integer")
    return lo, _positive(lo + variance, 15, height_label)


def _fancy_defaults(resolve):
    def resolve_block(name, states):
        resolved = resolve(name, states) if resolve is not None else None
        if resolved is None and not states and name in _FANCY_DEFAULTS:
            return JavaBlockState(name, _FANCY_DEFAULTS[name])
        return resolved
    return resolve_block


def _tree(body, resolve, match):
    if "mangrove_roots" in body:
        roots = body["mangrove_roots"]
        _require(isinstance(roots, dict), "mangrove_roots must be an object")
        for field in ("root_block", "mud_block", "muddy_root_block"):
            if field in roots:
                _block(roots[field], f"mangrove_roots.{field}", resolve)
        if "above_root" in roots:
            above = roots["above_root"]
            _require(isinstance(above, dict), "mangrove_roots.above_root must be an object")
            _block(above.get("above_root_block"), "mangrove_roots.above_root.above_root_block", resolve)
        if "roots_may_grow_through" in roots:
            _matching_blocks(roots["roots_may_grow_through"], "mangrove_roots.roots_may_grow_through", match)
        raise _Manual("mangrove_roots: native root placement is not translated")
    _fields(body, {"description", "trunk", "fancy_trunk", "pine_canopy", "fancy_canopy", "base_block", "may_grow_on",
                   "may_grow_through", "may_replace"}, "tree_feature")
    canopies = body.keys() & {"pine_canopy", "fancy_canopy"}
    if len(canopies) != 1:
        raise _Manual("tree_feature: expected exactly one pine_canopy or fancy_canopy")
    kind, = canopies
    # VolumeMatchPredicate limits relative coordinates to ±16; Java TreeFeature
    # checks the center column through one block above the sampled trunk height.
    fancy_trunk = "fancy_trunk" in body
    if fancy_trunk:
        if "trunk" in body:
            raise _Manual("tree_feature: trunk and fancy_trunk cannot be combined")
        trunk = body["fancy_trunk"]
        lo, hi = _fancy_trunk_bounds(trunk)
        resolve, match = _fancy_defaults(resolve), _fancy_defaults(match)
        stem, _ = _block(trunk.get("trunk_block"), "fancy_trunk.trunk_block", resolve)
    else:
        trunk = _fields(body.get("trunk"), {"trunk_height", "trunk_block"}, "trunk")
        stem, _ = _block(trunk.get("trunk_block"), "trunk.trunk_block", resolve)
        height = trunk.get("trunk_height")
        if isinstance(height, list):
            _require(bool(height) and all(type(n) is int and n > 0 for n in height),
                     "trunk.trunk_height must be a nonempty array of positive integers")
            if any(n != height[0] for n in height):
                raise _Manual("trunk.trunk_height: nonconstant array sampling is not translated")
            height = height[0]
        lo, hi = _interval(height, 15, "trunk.trunk_height")

    pine = kind == "pine_canopy"
    radius_key, height_key = ("base_radius", "canopy_height") if pine else ("radius", "height")
    canopy = _fields(body[kind], {radius_key, height_key, "leaf_block"}, kind)
    leaf, _ = _block(canopy.get("leaf_block"), f"{kind}.leaf_block", resolve)
    radius = _positive(canopy.get(radius_key), 16 if pine else 15, f"{kind}.{radius_key}")
    if pine:
        low, high = _interval(canopy.get(height_key), 16, f"{kind}.{height_key}")
        foliage_height = low if low == high else {"type": "minecraft:uniform", "min_inclusive": low, "max_inclusive": high}
        # Pine adds up to (trunk height - foliage height) to its radius but
        # starts from zero and grows at most one block outward per layer.
        extent = min(high, radius + hi - low)
    else:
        foliage_height = high = _positive(canopy.get(height_key), 16, f"{kind}.{height_key}")
        extent = radius + 1
    if high > lo:
        raise _Manual(f"{kind}: foliage height may not exceed the minimum trunk height")

    # A bare resource string is a provider registry reference in this codec;
    # explicit block-state objects always select inline simple providers.
    def provider(state):
        encoded = _java_state(state)
        return {"id": encoded} if isinstance(encoded, str) else encoded

    bases = _block_list(body.get("base_block"), "base_block")
    preserve_soil = fancy_trunk and len(bases) > 1
    if preserve_soil:
        soils = _matching_blocks(bases, "base_block", resolve)["blocks"]
        if not _PRESERVED_SOILS.issuperset(soils):
            raise _Manual("base_block: soil preservation requires reviewed vanilla soils")
        # Java 26.3 skips the soil write when a rule-based provider has no matching
        # rule and no fallback. Only accept sites whose soil is already a listed base.
        below_trunk = {"type": "minecraft:rule_based", "rules": []}
    else:
        if len(bases) != 1:
            raise _Manual("base_block: native soil selection requires exactly one source block")
        base, _ = _block(bases[0], "base_block[0]", resolve)
        below_trunk = provider(base)
    ground = _matching_blocks(body.get("may_grow_on"), "may_grow_on", match)
    if preserve_soil:
        ground["blocks"] = [block for block in ground["blocks"] if block in soils]
        if not ground["blocks"]:
            raise _Manual("base_block: no listed soil also satisfies may_grow_on")
    ground["offset"] = [0, -1, 0]
    replacement = _matching_blocks(body.get("may_replace"), "may_replace", match)
    if "minecraft:air" not in replacement["blocks"]:
        raise _Manual("may_replace: native placement requires air in the replacement allowlist")
    through = body.get("may_grow_through", [])
    if through != [] and _matching_blocks(through, "may_grow_through", match)["blocks"] != ["minecraft:air"]:
        raise _Manual("may_grow_through: non-air pass-through is not translated")

    native = {
        "type": "minecraft:tree",
        "trunk_provider": provider(stem),
        "foliage_provider": provider(leaf),
        "below_trunk_provider": below_trunk,
        "trunk_placer": {"type": "minecraft:straight_trunk_placer", "base_height": lo,
                         "height_rand_a": hi - lo, "height_rand_b": 0},
        "foliage_placer": {"type": f"minecraft:{'pine' if pine else 'fancy'}_foliage_placer",
                           "height": foliage_height, "radius": radius, "offset": int(pine)},
        "minimum_size": {"type": "minecraft:two_layers_feature_size", "upper_size": 0},
        "decorators": [], "ignore_vines": False,
    }
    volume = {"type": "minecraft:volume_match", "min": [-extent, 0, -extent], "max": [extent, hi + 1, extent],
              "match": replacement}
    feature = {"type": "minecraft:sequence", "features": [{"feature": native, "placement": [{
        "type": "minecraft:block_predicate_filter", "predicate": {"type": "minecraft:all_of", "predicates": [ground, volume]},
    }]}]}
    width = 2 * extent + 1
    if fancy_trunk:
        trunk_limit = (f"Java samples a {lo}..{hi} block column from base through base + variance; "
                       "Bedrock fancy-trunk height sampling and seed parity are not proven equivalent.")
    else:
        trunk_limit = (f"Trunk column height {lo}..{hi} blocks is retained; "
                       "Java sampling does not preserve Bedrock seed parity.")
    limitations = (
        trunk_limit,
        f"Java {'pine' if pine else 'fancy'} foliage uses up to {high + 1} foliage layers and radius at most "
        f"{extent} blocks; the source outline, corner rules and foliage density are not proven equivalent.",
        f"A conservative {width}×{hi + 2}×{width} replacement check also covers unused cells, so some Bedrock "
        "sites can be rejected. Java may also reject or skip allowed blocks under its native replaceability, "
        "vine and foliage checks and may update leaf distance and waterlogging.",
    )
    if fancy_trunk:
        limitations += ("Java attaches foliage at the trunk tip and places no branch logs; "
                        "Bedrock fancy-trunk branching and foliage_altitude_factor are not reproduced.",)
    if preserve_soil:
        limitations += ("Multiple base choices are not sampled: only existing soil in both source lists is accepted, "
                        "and no base block is written.",)
    return feature, limitations


def translate_tree(document: object, *, resolve_block: BlockResolver | None = None,
                   resolve_match: BlockResolver | None = None) -> TreeTranslation:
    """Translate one decoded `minecraft:tree_feature` without I/O.

    The planner supplies pack-scoped registered block/state resolution as for
    `world_features.translate_feature`. `resolve_match` optionally supplies
    whole-block equivalence for allowlists; otherwise both use `resolve_block`.
    No identifiers, tags or states are guessed. Supports straight trunks with
    bounded heights and pine or fancy foliage. A unit-width, unit-scale fancy
    trunk with explicitly zero branch controls can use the straight Java
    placer as a partial mapping. For that shape, multiple reviewed vanilla
    soil choices restrict the ground predicate instead of replacing soil.
    Roots, decorations, tag expressions, and other trunk or canopy variants
    require manual work. Reserved IDs cannot be safely aliased: a Bedrock
    override and a Java built-in are not equivalent.

    A result with `configured_feature` is a partial emission (`status="manual"`,
    `reason=None`) and the planner must propagate `limitations` to its report.
    Non-emitting results have a `reason`. This neither attaches biomes nor
    certifies runtime load, natural generation, or fidelity.
    """
    identifier = None
    try:
        _require(isinstance(document, dict), "configured feature document must be an object")
        _require(document.keys() - {"format_version"} == {"minecraft:tree_feature"},
                 "expected exactly one minecraft:tree_feature definition")
        version = document.get("format_version")
        _require(isinstance(version, str) and _FORMAT.fullmatch(version), "unsupported feature format_version")
        body = document["minecraft:tree_feature"]
        _require(isinstance(body, dict), "minecraft:tree_feature must be an object")
        description = _fields(body.get("description"), {"identifier"}, "description")
        try:
            identifier = _feature_identifier(description.get("identifier"),
                                             "description.identifier must be a custom namespaced feature ID", placed=True)
        except ValueError as exc:
            raise InputError(str(exc)) from exc
        feature, limitations = _tree(body, resolve_block, resolve_block if resolve_match is None else resolve_match)
        return TreeTranslation(identifier, "manual", configured_feature=feature, limitations=limitations)
    except _Manual as exc:
        return TreeTranslation(identifier, "manual", reason=str(exc))
    except InputError as exc:
        return TreeTranslation(identifier, "unsupported", reason=str(exc))
