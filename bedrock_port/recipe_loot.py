"""Translate a strict subset of Bedrock recipes and block loot into Java 26.3 JSON data.

Inputs are decoded JSON; call the reader first to reject duplicate keys. These
helpers do not read files or register items. The caller must scope resolution to
visible dependencies and return only known Java items (including block items).
Unsupported input raises InputError; no partial payload is returned.
"""
from collections.abc import Callable
import re

from .reader import InputError, safe_path


_ITEM_ID = re.compile(r"[a-z0-9_][a-z0-9_.-]*:[a-z0-9_][a-z0-9_.-]*")
_JAVA_ITEM_ID = re.compile(r"[a-z0-9_.-]+:[a-z0-9_./-]+")
_FORMAT = re.compile(r"1\.[0-9]+\.[0-9]+")
_SHAPELESS = "minecraft:recipe_shapeless"
_FURNACE = "minecraft:recipe_furnace"
_JAVA_INT_MAX = 2**31 - 1
# Java loot number providers store roll numbers as floats, even for int rolls.
_MAX_EXACT_ROLL = 2**24

ItemResolver = Callable[[str], tuple[str, int] | None]
TableResolver = Callable[[str], object]


def _require(condition, message):
    if not condition:
        raise InputError(message)


def _fields(value, allowed, label):
    _require(isinstance(value, dict), f"{label} must be an object")
    extra = sorted(value.keys() - allowed)
    _require(not extra, f"unsupported {label} fields: {', '.join(extra)}")
    return value


def _int_between(value, minimum, maximum):
    return type(value) is int and minimum <= value <= maximum


def _item(value, resolve_item, label, *, unresolved="unresolved item"):
    source = f"minecraft:{value}" if isinstance(value, str) and ":" not in value else value
    _require(isinstance(source, str) and len(source) <= 255 and _ITEM_ID.fullmatch(source),
             f"invalid {label} item identifier")
    target = resolve_item(source)
    _require(target is not None, f"{unresolved}: {source}")
    _require(isinstance(target, tuple) and len(target) == 2 and isinstance(target[0], str)
             and _JAVA_ITEM_ID.fullmatch(target[0]) and target[0] != "minecraft:air"
             and _int_between(target[1], 1, 99), f"invalid Java item resolution: {source}")
    return target


def _count(value, limit, label):
    _require(_int_between(value, 1, limit), f"{label} count must be an integer from 1 to the target stack limit")
    return value


def valid_definition_version(kind: str, version: object) -> bool:
    return isinstance(version, str) and (
        _FORMAT.fullmatch(version) is not None
        or (version == "1.12" and kind in {"minecraft:recipe_shaped", _SHAPELESS})
    )


def recipe_unlock(identifier: str, unlock: object, resolve_item: ItemResolver) -> dict:
    """Use one item predicate whose holder set matches any one alternative."""
    _require(isinstance(unlock, list) and bool(unlock), "expected a nonempty unlock array")
    items = {}
    for condition in unlock:
        _require(isinstance(condition, dict) and condition.keys() == {"item"},
                 "expected a simple item unlock condition")
        item, _ = _item(condition["item"], resolve_item, "unlock", unresolved="unresolved unlock item")
        items[item] = None
    return {
        "parent": "minecraft:recipes/root",
        "criteria": {"has_item": {"trigger": "minecraft:inventory_changed",
                                 "conditions": {"items": [{"items": list(items)}]}}},
        "requirements": [["has_item"]],
        "rewards": {"recipes": [identifier]},
    }


def convert_recipe(document: object, resolve_item: ItemResolver) -> tuple[str, dict]:
    """Return (recipe ID, Java recipe JSON) for shapeless crafting or regular smelting.

    resolve_item receives the namespaced Bedrock item ID (bare IDs default to
    minecraft) and returns (registered Java item ID, max stack size) or None.
    Smelting uses a single output, the normal 200-tick time, and no XP.
    """
    _require(isinstance(document, dict), "recipe definition must be an object")
    kinds = document.keys() & {_SHAPELESS, _FURNACE}
    _require(len(kinds) == 1, "expected one supported recipe definition")
    kind, = kinds
    _fields(document, {"format_version", kind}, "recipe definition")
    version = document.get("format_version")
    _require(valid_definition_version(kind, version), "unsupported recipe format_version")
    fields = {"ingredients", "result", "group"} if kind == _SHAPELESS else {"input", "output"}
    body = _fields(document[kind], fields | {"description", "tags"}, "recipe")
    description = _fields(body.get("description"), {"identifier"}, "recipe description")
    identifier = description.get("identifier")
    _require(isinstance(identifier, str) and len(identifier) <= 255 and _ITEM_ID.fullmatch(identifier)
             and not identifier.startswith("minecraft:"), "expected a custom namespaced recipe identifier")
    if kind == _FURNACE:
        _require(body.get("tags") == ["furnace"], "expected only the furnace recipe tag")
        for key in ("input", "output"):
            _require(isinstance(body.get(key), str), f"furnace {key} must be an item identifier")
        ingredient, _ = _item(body["input"], resolve_item, "furnace input")
        result, _ = _item(body["output"], resolve_item, "furnace output")
        return identifier, {"type": "minecraft:smelting", "ingredient": ingredient,
                            "result": {"id": result, "count": 1}, "cookingtime": 200, "experience": 0.0}

    _require(body.get("tags") == ["crafting_table"], "expected only the crafting_table recipe tag")
    ingredients = body.get("ingredients")
    _require(isinstance(ingredients, list) and 1 <= len(ingredients) <= 9,
             "shapeless ingredients must contain 1 to 9 entries")
    java_ingredients = []
    for ingredient in ingredients:
        if not isinstance(ingredient, str):
            ingredient = _fields(ingredient, {"item"}, "ingredient").get("item")
        java_ingredients.append(_item(ingredient, resolve_item, "ingredient")[0])
    result = body.get("result")
    if isinstance(result, str):
        result = {"item": result}
    # Mojang's red_dye_from_poppy uses the exact legacy minecraft:dye/data=1 pair.
    # Keep it result-only; unsupported metadata must still surface as an error.
    result_fields = {"item", "count"}
    legacy_red = (isinstance(result, dict) and result.get("item") == "minecraft:dye"
                  and _int_between(result.get("data"), 1, 1)
                  and result.keys() <= result_fields | {"data"})
    result = _fields(result, result_fields | {"data"} if legacy_red else result_fields, "result")
    if legacy_red or result.get("item") in ("red_dye", "minecraft:red_dye"):
        target, limit = "minecraft:red_dye", 64
    else:
        target, limit = _item(result.get("item"), resolve_item, "result")
    count = _count(result.get("count", 1), limit, "result")
    payload = {"type": "minecraft:crafting_shapeless", "ingredients": java_ingredients,
               "result": {"id": target, "count": count}}
    if "group" in body:
        group = body["group"]
        _require(isinstance(group, str) and not re.search(r"[\ud800-\udfff]", group),
                 "recipe group must be a valid Unicode string")
        if group:
            # Java groups globally by string; do not join vanilla or unrelated namespaces.
            namespace, _ = identifier.split(":", 1)
            payload["group"] = f"{namespace}:{group}"
    return identifier, payload


def _rolls(value, label):
    message = f"{label} must be an integer from 0 to {_MAX_EXACT_ROLL}"
    if isinstance(value, dict):
        _fields(value, {"min", "max"}, label)
        low, high = value.get("min"), value.get("max")
        _require(all(_int_between(bound, 0, _MAX_EXACT_ROLL) for bound in (low, high)), message)
        _require(low <= high, f"{label} minimum exceeds maximum")
        return {"type": "minecraft:uniform", "min": low, "max": high}
    _require(_int_between(value, 0, _MAX_EXACT_ROLL), message)
    return value


def _loot_entry(source, resolve_item, label):
    _fields(source, {"type", "name", "weight", "functions"}, label)
    kind = source.get("type")
    _require(kind == "item", f"unsupported {label} type: {kind!r}")
    item, limit = _item(source.get("name"), resolve_item, label)
    entry = {"type": "minecraft:item", "name": item}
    if "weight" in source:
        weight = source["weight"]
        _require(_int_between(weight, 1, _JAVA_INT_MAX), f"{label} weight must be a positive Java integer")
        entry["weight"] = weight
    if "functions" in source:
        functions = source["functions"]
        _require(isinstance(functions, list) and len(functions) <= 1,
                 f"{label} supports at most one set_count function")
        if functions:
            function = functions[0]
            _require(isinstance(function, dict), f"{label} function must be an object")
            kind = function.get("function")
            _require(kind == "set_count", f"unsupported {label} function: {kind!r}")
            _fields(function, {"function", "count"}, f"{label} function")
            entry["modifier"] = {"type": "minecraft:set_count",
                                 "count": _count(function.get("count"), limit, label)}
    return entry


def convert_block_loot(reference: object, resolve_table: TableResolver, resolve_item: ItemResolver) -> dict:
    """Read one minecraft:loot reference through a caller-supplied lookup and return its Java JSON.

    resolve_table receives an exact safe pack-relative loot_tables/...json path.
    It returns decoded JSON, None for missing data, or raises InputError for an
    ambiguous/unreadable reference. The caller chooses the output path for the
    owning Java block. Item resolution follows convert_recipe's contract.
    """
    message = "expected a loot_tables/*.json reference"
    _require(isinstance(reference, str), message)
    path = safe_path(reference)
    _require(path.startswith("loot_tables/") and path.endswith(".json"), message)
    table = resolve_table(path)
    _require(table is not None, f"unresolved loot table: {path}")
    pools = _fields(table, {"pools"}, "loot table").get("pools")
    _require(isinstance(pools, list) and bool(pools), "loot table pools must be a nonempty list")
    java_pools = []
    for index, pool in enumerate(pools, 1):
        label = f"loot pool {index}"
        _fields(pool, {"rolls", "entries"}, label)
        rolls = _rolls(pool.get("rolls"), f"{label} rolls")
        entries = pool.get("entries")
        _require(isinstance(entries, list) and bool(entries), f"{label} entries must be a nonempty list")
        java_entries = [_loot_entry(row, resolve_item, f"{label} entry {number}")
                        for number, row in enumerate(entries, 1)]
        _require(sum(row.get("weight", 1) for row in java_entries) <= _JAVA_INT_MAX,
                 f"{label} total weight exceeds the Java integer limit")
        java_pools.append({"rolls": rolls, "entries": java_entries})
    return {"type": "minecraft:block", "pools": java_pools}
