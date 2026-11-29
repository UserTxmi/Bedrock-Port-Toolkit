"""Registry-only custom biomes and exact feature-rule selection for Java 26.3.

The caller owns manifest visibility, output collisions and graph-work limits.
Build one resolver from the successfully emitted biomes visible to a rule's
owner. This API never falls back to vanilla; keep the existing vanilla rule
planner separate. In particular, a declared tag shared with vanilla selects
only these custom IDs on this route. Do not catch custom selector errors and
retry through the vanilla planner. A rule that resolves here attaches even to
registry-only biomes, but does not make them available in the default Overworld.
"""
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
import re

from .reader import safe_path
from .world_rules import FeatureRulePlan, _VERSION, _identifier, plan_feature_rule


_BIOME = "minecraft:biome"
_CLIMATE = "minecraft:climate"
_TAGS = "minecraft:tags"
_RULE = "minecraft:feature_rules"
_FILTER = "minecraft:biome_filter"
_TAG = re.compile(r"[a-z0-9_][a-z0-9_.-]*(?::[a-z0-9_./-]+)?")
_REGISTRY_LIMIT = "Registry-only; natural Overworld availability is not provided or verified."


@dataclass(frozen=True)
class CustomBiomePlan:
    id: str | None
    payload: dict | None = None
    tags: tuple[str, ...] = ()
    reason: str | None = None
    limitations: tuple[str, ...] = ()

    @property
    def status(self) -> str:
        return "manual" if self.reason is not None else "planned"

    @property
    def availability(self) -> str:
        return "registry_only" if self.payload is not None else "not_planned"


def _biome_id(value):
    identifier = _identifier(value, "invalid custom biome identifier", placed=True)
    namespace, name = identifier.split(":", 1)
    safe_path(f"src/generated/main/resources/data/{namespace}/worldgen/biome/{name}.json")
    return identifier


def _tag(value):
    if not isinstance(value, str) or len(value) > 255 or not _TAG.fullmatch(value):
        raise ValueError("invalid custom biome tag")
    return value


def _number(climate, key, default, low, high):
    value = climate.get(key, default)
    if type(value) not in (int, float) or not low <= value <= high:
        raise ValueError(f"invalid custom biome {key}")
    return value


def plan_custom_biome(document: object) -> CustomBiomePlan:
    """Map base climate and retain declared tag membership for exact selection.

    Unmapped components stay diagnostics; no opaque source data becomes Java
    fields or dependencies. This is a partial registry definition, not a
    translated surface builder, spawning configuration, or biome source.
    """
    identifier = None
    try:
        if not isinstance(document, dict) or document.keys() != {"format_version", _BIOME}:
            raise ValueError("expected a minecraft:biome document")
        body = document[_BIOME]
        description = body.get("description") if isinstance(body, dict) else None
        if not isinstance(description, dict) or description.keys() != {"identifier"}:
            raise ValueError("expected custom biome description.identifier")
        identifier = _biome_id(description["identifier"])
        version = document["format_version"]
        if not isinstance(version, str) or not _VERSION.fullmatch(version):
            raise ValueError("unsupported custom biome format_version")
        if body.keys() != {"description", "components"} or not isinstance(body["components"], dict):
            raise ValueError("expected custom biome components")
        components = body["components"]
        climate = components.get(_CLIMATE, {})
        if not isinstance(climate, dict):
            raise ValueError("invalid custom biome climate")
        temperature = _number(climate, "temperature", 0.5, -2, 2)
        downfall = _number(climate, "downfall", 0.5, 0, 1)
        tag_component = components.get(_TAGS, {"tags": []})
        if (not isinstance(tag_component, dict) or tag_component.keys() != {"tags"}
                or not isinstance(tag_component["tags"], list)):
            raise ValueError("invalid custom biome tags")
        try:
            tags = tuple(sorted({_tag(value) for value in tag_component["tags"]}))
        except ValueError as exc:
            raise ValueError("invalid custom biome tags") from exc
    except ValueError as exc:
        return CustomBiomePlan(identifier, reason=str(exc))

    limitations = [
        _REGISTRY_LIMIT,
        "Base climate values are approximate; Java precipitation is inferred from nonzero downfall.",
        "Uses a placeholder water color; source surface, terrain, carvers, mob spawns and client appearance are not recreated.",
    ]
    missing = {"temperature", "downfall"} - climate.keys()
    if missing:
        limitations.append(f"Uses Java placeholder defaults for missing climate fields: {', '.join(sorted(missing))}.")
    climate_controls = climate.keys() - {"temperature", "downfall"}
    if climate_controls:
        limitations.append(f"Untranslated climate controls: {', '.join(sorted(climate_controls))}.")
    other = components.keys() - {_CLIMATE, _TAGS}
    if other:
        limitations.append(f"Untranslated biome components: {', '.join(sorted(other))}.")
    return CustomBiomePlan(identifier, {
        "temperature": temperature, "downfall": downfall, "has_precipitation": downfall > 0,
        "effects": {"water_color": "#3f76e4"}, "carvers": [], "features": [],
    }, tags, limitations=tuple(limitations))


class CustomBiomeResolver:
    """Resolve an expression against only its caller-supplied, visible biomes."""

    def __init__(self, plans: Iterable[CustomBiomePlan]):
        self._ids = set()
        self._tags = defaultdict(set)
        for plan in plans:
            if plan.status != "planned":
                continue
            if plan.id in self._ids:
                raise ValueError(f"duplicate custom biome identifier: {plan.id}")
            self._ids.add(plan.id)
            for tag in plan.tags:
                self._tags[tag].add(plan.id)

    def select(self, filter_: object) -> tuple[str, ...]:
        """Resolve positive has_biome_tag / is_biome leaves (exact equality).

        Singleton array wrappers and explicit any_of/all_of combine leaves.
        Every leaf must resolve; an empty final selection is also rejected.
        """
        budget = 256

        def visit(clause, depth):
            nonlocal budget
            budget -= 1
            if budget < 0 or depth > 8:
                raise ValueError("unsupported custom biome filter")
            if isinstance(clause, list) and len(clause) == 1:
                return visit(clause[0], depth + 1)
            if isinstance(clause, dict) and clause.keys() in ({"all_of"}, {"any_of"}):
                operator, children = next(iter(clause.items()))
                if not isinstance(children, list) or not 0 < len(children) <= budget:
                    raise ValueError("unsupported custom biome filter")
                matches = set(visit(children[0], depth + 1))
                for child in children[1:]:
                    other = visit(child, depth + 1)
                    if operator == "all_of":
                        matches.intersection_update(other)
                    else:
                        matches.update(other)
                return matches
            if (not isinstance(clause, dict) or not {"test", "value"} <= clause.keys() <= {"test", "value", "operator"}
                    or clause.get("operator", "==") not in ("==", "equals")):
                raise ValueError("unsupported custom biome filter")
            if clause["test"] == "has_biome_tag":
                tag = _tag(clause["value"])
                if tag not in self._tags:
                    raise ValueError(f"unresolved custom biome tag: {tag}")
                return self._tags[tag]
            if clause["test"] == "is_biome":
                identifier = _biome_id(clause["value"])
                if identifier not in self._ids:
                    raise ValueError(f"unresolved custom biome identifier: {identifier}")
                return {identifier}
            raise ValueError("unsupported custom biome filter")

        matches = visit(filter_, 0)
        if not matches:
            raise ValueError("custom biome filter matches no visible biome")
        return tuple(sorted(matches))


@dataclass(frozen=True)
class CustomBiomeRulePlan(FeatureRulePlan):
    biome_ids: tuple[str, ...] = ()


def plan_custom_biome_rule(document: object, resolve_feature: Callable[[str], str | None],
                          resolver: CustomBiomeResolver) -> CustomBiomeRulePlan:
    """Reuse legacy rule placement validation, but emit only exact custom IDs.

    The private adapter's sentinel is never exposed as a selector or emitted.
    Do not send this plan to the vanilla Java attachment generator.
    """
    body = document.get(_RULE) if isinstance(document, dict) else None
    conditions = body.get("conditions") if isinstance(body, dict) else None
    wrapped = document
    if isinstance(conditions, dict) and _FILTER in conditions:
        wrapped = {**document, _RULE: {**body, "conditions": {
            **conditions, _FILTER: {"test": "has_biome_tag", "value": "desert"},
        }}}
    biome_ids = ()
    selection_error = None

    def resolve(identifier):
        nonlocal biome_ids, selection_error
        try:
            biome_ids = resolver.select(conditions[_FILTER])
        except ValueError as exc:
            selection_error = str(exc)
            return None
        return resolve_feature(identifier)

    rule = plan_feature_rule(wrapped, resolve)
    if rule.reason is not None:
        return CustomBiomeRulePlan(rule.id, reason=selection_error or rule.reason)
    return CustomBiomeRulePlan(
        rule.id, rule.feature_id, rule.placed_feature, dimension=rule.dimension,
        generation_step=rule.generation_step, biome_ids=biome_ids,
        limitations=(rule.limitations[0], "Decoration stage order is approximate. The exact biome attachment "
                     "does not enforce dimension identity if a custom world reuses these registrations.",
                     "Selected biomes are registry-only; this attachment does not enable natural generation."),
    )
