"""Relative generated resource paths for the Java 26.3 / Fabric 0.167.0 codecs.

Use the generator's usual JSON serialization and ownership checks. Exact
holder lists avoid Java tags inheriting vanilla or third-party members. The
Fabric biome modifier is itself the attachment hook; no generated Java or
Overworld biome-source override is needed. The placed feature must not also
be passed to the vanilla attachment emitter.
"""
from .custom_biomes import CustomBiomePlan, CustomBiomeRulePlan


def biome_resources(plan: CustomBiomePlan) -> dict[str, dict]:
    if plan.reason is not None:
        return {}
    namespace, name = plan.id.split(":", 1)
    return {f"data/{namespace}/worldgen/biome/{name}.json": plan.payload}


def custom_rule_resources(plan: CustomBiomeRulePlan) -> dict[str, dict]:
    if plan.reason is not None:
        return {}
    namespace, name = plan.id.split(":", 1)
    return {
        f"data/{namespace}/worldgen/placed_feature/{name}.json": plan.placed_feature,
        # Fabric prefixes custom registry directories with their registry namespace.
        f"data/{namespace}/fabric/biome_modifier/{name}.json": {
            "type": "fabric:add_features",
            "biomes": list(plan.biome_ids),
            "features": [plan.id],
            "step": plan.generation_step.lower(),
        },
    }
