"""Pure Java resource locations shared by emission and diagnostics."""


def block_loot_location(block_id):
    """Return the Java loot-table ID and resource-relative path for a registered block."""
    namespace, name = block_id.split(":", 1)
    loot_name = f"blocks/{name}"
    return f"{namespace}:{loot_name}", f"data/{namespace}/loot_table/{loot_name}.json"
