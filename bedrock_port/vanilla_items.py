"""Exact Bedrock-to-Java 26.3 item mappings verified for conversion."""

_ITEMS_26_3 = {
    # Java's Items.DYE registration keeps DataComponents' default max stack of 64.
    "minecraft:black_dye": ("minecraft:black_dye", 64),
}


def resolve_vanilla_item(identifier: str) -> tuple[str, int] | None:
    """Return the Java ID and stack limit for a known namespaced Bedrock item."""
    return _ITEMS_26_3.get(identifier)
