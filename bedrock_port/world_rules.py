"""Standalone feature rule planning for Minecraft Java 26.3.

Only positive matches for reviewed vanilla biome tags are translated. A custom
Bedrock biome (including one that replaces an existing biome) needs separate
Java biome registration, climate/surface integration and tag membership; an ID
or tag alone doesn't register it. Tree types, weighted choices and template
features likewise need a converted configured feature before attaching a rule.
No registry, file, or Fabric code is changed here.
"""
from collections.abc import Callable
from dataclasses import dataclass
import re

from .reader import safe_path


_RULE = "minecraft:feature_rules"
_FILTER = "minecraft:biome_filter"
_ID = re.compile(r"([a-z0-9_][a-z0-9_.-]*):([a-z0-9_./-]+)")
_VERSION = re.compile(r"1\.[0-9]{1,3}\.[0-9]{1,3}")
_HEIGHTMAP = re.compile(r"(?:query|q)\.heightmap\(\s*(?:variable|v)\.worldx,\s*(?:variable|v)\.worldz\s*\)")
# Recognize the reported fallback form for diagnostics only, not as a Molang evaluator.
_PRE_Z_HEIGHTMAP = re.compile(
    r"(?:query|q)\.heightmap\(\s*\(\s*(?:variable|v)\.worldx\s*\?\?\s*0\s*\),"
    r"\s*\(\s*(?:variable|v)\.worldz\s*\?\?\s*0\s*\)\s*\)\s*(?:\+\s*-?[0-9]+)?"
)
_XYZ_HEIGHTMAP_REASON = ("unsupported coordinate evaluation order xyz: heightmap reads worldz before Z scatter; "
                         "Java heightmap reads the scattered Z")
_BIOMES = {"desert": "minecraft:desert", "overworld": "#minecraft:is_overworld"}
_STAGES = {
    "surface_pass": "VEGETAL_DECORATION",
    "after_surface_pass": "VEGETAL_DECORATION",
    "underground_pass": "UNDERGROUND_ORES",
}
_STAGE_BLOCKERS = {
    "first_pass": "first_pass must precede Bedrock underground passes; Java RAW_GENERATION already follows terrain generation",
    "before_surface_pass": ("before_surface_pass must follow underground passes and precede surface_pass; "
                            "Java terrain surfaces already exist before UNDERGROUND_ORES"),
    "final_pass": ("final_pass must follow Bedrock after_sky_pass; Java TOP_LAYER_MODIFICATION has no verified "
                   "sky-pass counterpart or end-of-pass hook"),
}


@dataclass(frozen=True)
class FeatureRulePlan:
    """A Java placed-feature payload and attachment spec, or a manual diagnostic.

    The selector is an exact biome ID or a '#'-prefixed Java biome tag. The
    generation step names a Java GenerationStep.Decoration enum member.
    Dimension is an applicability constraint, not a Fabric biome selector;
    Fabric's biome modification applies to matching biome registrations,
    including if another dimension reuses them.
    """

    id: str | None
    feature_id: str | None = None
    placed_feature: dict | None = None
    biome_selector: str | None = None
    dimension: str | None = None
    generation_step: str | None = None
    reason: str | None = None
    limitations: tuple[str, ...] = ()

    @property
    def status(self) -> str:
        return "manual" if self.reason is not None else "planned"


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _identifier(value, reason, *, placed=False):
    match = _ID.fullmatch(value) if isinstance(value, str) and len(value) <= 255 else None
    _require(match, reason)
    namespace, path = match.groups()
    _require(not placed or namespace != "minecraft", reason)
    try:
        safe_path(f"{namespace}/{path}")
    except ValueError as exc:
        raise ValueError(reason) from exc
    return value


def _biome_selector(filter_):
    # A singleton array, all_of, or any_of does not change its leaf predicate.
    # Bound nesting even though decoded documents are already size limited.
    for _ in range(8):
        if isinstance(filter_, dict) and filter_.keys() in ({"all_of"}, {"any_of"}):
            filter_ = next(iter(filter_.values()))
        elif not isinstance(filter_, list):
            break
        _require(isinstance(filter_, list) and len(filter_) == 1, "unsupported biome filter")
        filter_ = filter_[0]
    _require(isinstance(filter_, dict) and {"test", "value"} <= filter_.keys() <= {"test", "value", "operator"}
             and filter_["test"] == "has_biome_tag" and filter_.get("operator", "==") in ("==", "equals")
             and isinstance(filter_["value"], str), "unsupported biome filter")
    tag = filter_["value"]
    _require(tag in _BIOMES, f"unmapped biome tag: {tag}")
    return _BIOMES[tag]


def _integer(value, low, high):
    return type(value) is int and low <= value <= high


def _uniform_extent(value):
    if isinstance(value, dict) and value.keys() == {"distribution", "extent"} and value["distribution"] == "uniform":
        extent = value["extent"]
        if isinstance(extent, list) and len(extent) == 2 and all(type(x) is int for x in extent):
            return extent
    return None


def _rarity(value):
    if type(value) is int:
        numerator, denominator = value, 100
    elif isinstance(value, dict) and value.keys() == {"numerator", "denominator"}:
        numerator, denominator = value["numerator"], value["denominator"]
    else:
        raise ValueError("invalid scatter_chance")
    _require(_integer(denominator, 1, 2_147_483_647) and _integer(numerator, 1, denominator),
             "invalid scatter_chance")
    chance, remainder = divmod(denominator, numerator)
    _require(remainder == 0, "scatter_chance must be an exact reciprocal probability")
    return chance


def _height(value):
    if isinstance(value, str) and _HEIGHTMAP.fullmatch(value):
        return {"type": "minecraft:heightmap", "heightmap": "WORLD_SURFACE_WG"}
    if _integer(value, -64, 319):
        height = {"absolute": value}
    else:
        extent = _uniform_extent(value)
        _require(extent is not None and -64 <= extent[0] <= extent[1] <= 319, "unsupported y distribution")
        height = {"type": "minecraft:uniform", "min_inclusive": {"absolute": extent[0]},
                  "max_inclusive": {"absolute": extent[1]}}
    return {"type": "minecraft:height_range", "height": height}


def _pre_z_heightmap(distribution):
    if isinstance(distribution, dict) and distribution.get("coordinate_eval_order") == "xyz":
        y = distribution.get("y")
        return isinstance(y, str) and _PRE_Z_HEIGHTMAP.fullmatch(y) is not None
    return False


def _placement(distribution):
    required = {"iterations", "x", "y", "z"}
    _require(isinstance(distribution, dict) and required <= distribution.keys()
             <= required | {"scatter_chance", "coordinate_eval_order"}, "unsupported feature rule distribution fields")
    order = distribution.get("coordinate_eval_order", "xzy")
    y = distribution["y"]
    if order == "xyz":
        _require(not _pre_z_heightmap(distribution), _XYZ_HEIGHTMAP_REASON)
        # Java's in_square samples both horizontal axes before the height modifier.
        # Reordering independent heights preserves the distribution, not RNG order.
        try:
            height = _height(y)
        except ValueError:
            raise ValueError("unsupported coordinate evaluation order") from None
        _require(height["type"] == "minecraft:height_range", "unsupported coordinate evaluation order")
    else:
        _require(order == "xzy", "unsupported coordinate evaluation order")
    count = distribution["iterations"]
    _require(_integer(count, 1, 256), "iterations must be an integer from 1 to 256")
    for axis in ("x", "z"):
        _require(_uniform_extent(distribution[axis]) in ([0, 15], [0, 16]), f"{axis} must use chunk-wide uniform scatter")
    chance = _rarity(distribution["scatter_chance"]) if "scatter_chance" in distribution else 1
    # Gate once before fanning out the attempts, not once per attempt.
    modifiers = [{"type": "minecraft:rarity_filter", "chance": chance}] if chance > 1 else []
    return [*modifiers, {"type": "minecraft:count", "count": count}, {"type": "minecraft:in_square"},
            height if order == "xyz" else _height(y), {"type": "minecraft:biome"}]


def plan_feature_rule(document: object, resolve_feature: Callable[[str], str | None]) -> FeatureRulePlan:
    """Plan one decoded rule; resolve_feature returns a visible Java configured-feature ID or None.

    The caller owns pack visibility, collision checks, and attachment of the
    placed feature to the matching biomes before Java world generation.
    """
    id_ = None
    try:
        _require(isinstance(document, dict) and document.keys() == {"format_version", _RULE}
                 and isinstance(document[_RULE], dict), "expected a minecraft:feature_rules document")
        body = document[_RULE]
        description = body.get("description")
        _require(isinstance(description, dict) and description.keys() == {"identifier", "places_feature"},
                 "expected identifier and places_feature")
        id_ = _identifier(description["identifier"], "invalid placed feature identifier", placed=True)
        version = document["format_version"]
        _require(isinstance(version, str) and _VERSION.fullmatch(version), "unsupported feature rule format_version")
        _require(body.keys() == {"description", "conditions", "distribution"}, "unsupported feature rule fields")
        source = _identifier(description["places_feature"], "invalid places_feature identifier")
        conditions = body["conditions"]
        _require(isinstance(conditions, dict) and conditions.keys() == {"placement_pass", _FILTER},
                 "expected placement_pass and minecraft:biome_filter")
        stage = conditions["placement_pass"]
        if isinstance(stage, str) and stage in _STAGE_BLOCKERS:
            reason = f"unsupported feature rule placement pass: {_STAGE_BLOCKERS[stage]}"
            if _pre_z_heightmap(body["distribution"]):
                reason += f"; {_XYZ_HEIGHTMAP_REASON}"
            raise ValueError(reason)
        _require(isinstance(stage, str) and stage in _STAGES, "unsupported feature rule placement pass")
        selector = _biome_selector(conditions[_FILTER])
        placement = _placement(body["distribution"])
    except ValueError as exc:
        return FeatureRulePlan(id_, reason=str(exc))
    feature = resolve_feature(source)
    if feature is None:
        return FeatureRulePlan(id_, reason=f"unresolved configured feature: {source}")
    try:
        _identifier(feature, "invalid configured feature identifier")
    except ValueError as exc:
        return FeatureRulePlan(id_, reason=str(exc))
    return FeatureRulePlan(
        id_, feature, {"feature": feature, "placement": placement}, selector, "minecraft:overworld", _STAGES[stage],
        limitations=(
            "Attempt counts and nominal chance are per eligible Java decoration origin, not guaranteed placements. "
            "Java samples integer chunk offsets 0..15 even for a Bedrock [0,16] extent; biome boundaries, random "
            "streams, heightmap and terrain can differ. Identical seed, positions and densities are not promised.",
            "Decoration stage order is approximate; the Overworld dimension scope assumes vanilla biome use. "
            "The Fabric biome attachment and Java biome filter do not enforce dimension identity in custom worlds.",
        ),
    )
