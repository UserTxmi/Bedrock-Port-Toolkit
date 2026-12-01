"""Exact plain Bedrock item stacks supported in Java 26.3 structures."""
from dataclasses import dataclass

from .vanilla_items import resolve_vanilla_item


# The names below occur as Damage=0, tag-free items in Bedrock barrels.
# Java 26.3 registers the corresponding items with the default stack limit of 64.
_PLAIN_ITEMS = {
    "minecraft:cooked_chicken": ("minecraft:cooked_chicken", 64),
    "minecraft:cooked_fish": ("minecraft:cooked_cod", 64),  # legacy Bedrock cod
    "minecraft:cookie": ("minecraft:cookie", 64),
    "minecraft:emerald": ("minecraft:emerald", 64),
    "minecraft:muttoncooked": ("minecraft:cooked_mutton", 64),
}


@dataclass(frozen=True)
class JavaStructureItem:
    slot: int
    id: str
    count: int


def resolve_plain_item(name: str, damage: int) -> tuple[str, int] | None:
    if damage == 0:
        return _PLAIN_ITEMS.get(name) or resolve_vanilla_item(name)
    return None
