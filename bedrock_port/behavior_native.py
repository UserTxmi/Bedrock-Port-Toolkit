"""Generate a standalone native Fabric mob from a strictly resolved behavior profile."""
from hashlib import sha256
import struct

from . import behavior_dependencies, behavior_java, behavior_source, entity_native
from .reader import InputError


def _float_positive(value):
    return 0 < value <= 3.4028234663852886e38 and struct.unpack(">f", struct.pack(">f", value))[0] > 0


def _validate_native(profile):
    physics = profile["physics"]["values"]
    ai = profile["goals"]["values"]
    goals = ai["goals"]

    def reject(message):
        raise InputError(f"{profile['id']}: {message}")

    health = physics.get("health", {})
    if "max" not in health or "min" in health:
        reject("minecraft:health requires max and does not support min")
    if not _float_positive(health.get("current", health["max"])):
        reject("minecraft:health current must represent positive Java health")
    if "collision_box" not in physics:
        reject("minecraft:collision_box is required")
    flags = physics.get("physics", {})
    if flags.get("has_collision") is False or flags.get("has_gravity") is False:
        reject("minecraft:physics requires ground collision and gravity (has_collision and has_gravity)")
    speed = physics.get("movement_speed", {})
    if "max" in speed or not _float_positive(speed.get("value", 0)):
        reject("minecraft:movement requires positive Java speed and does not support max")
    if "max" in physics.get("knockback_resistance", {}):
        reject("minecraft:knockback_resistance does not support max")
    if (not goals or ai.get("navigation") != "walk" or ai.get("movement") != "basic"
            or ai.get("jump") != "static"):
        reject("native mobs require goals, navigation.walk, movement.basic and jump.static")
    for goal in goals:
        kind = goal["kind"]
        if kind == "nearest_attackable_target":
            if max(goal["max_dist"], goal["within_radius"]) > 16:
                reject("native target max_dist and within_radius must not exceed 16 blocks")
            if goal["entity_type"] == "minecraft:cow" and "cow" in ai.get("families", ()):
                reject("exact vanilla cow selection cannot represent the mob's own cow family")
        elif "speed_multiplier" in goal and not _float_positive(speed["value"] * goal["speed_multiplier"]):
            reject(f"{kind}: speed_multiplier does not produce positive finite Java speed")
        if kind == "melee_attack":
            if not _float_positive(physics.get("attack_damage", 0)):
                reject("melee_attack requires positive minecraft:attack damage")
            if not goal["track_target"]:
                reject("native melee_attack requires track_target: true for pursuit and aim")


def resolve_payload(profile, geometry_id=None, texture_path=None, clip_id=None):
    """Verify the native behavior and visual payload without touching an output project."""
    behavior_source.validate_visual_selection(profile, geometry_id, texture_path, clip_id)
    _validate_native(profile)
    return behavior_dependencies.resolve_visuals(profile, geometry_id, texture_path, clip_id)


def generate_mob(input_path, output_path, entity_id, geometry_id=None, texture_path=None, clip_id=None):
    """Generate one functional, summonable native mob, or reject without writing output."""
    root = entity_native._output(input_path, output_path)
    profile = behavior_source.resolve_mob(input_path, entity_id)
    report, model, clip, texture = resolve_payload(profile, geometry_id, texture_path, clip_id)

    # Snapshot complete validated artifacts in memory, before creating the protected root.
    mod = "bpt_" + sha256(entity_id.encode()).hexdigest()[:48]
    package = f"bedrockport.{mod}"
    sources = behavior_java.sources(profile, mod, package, locomotion=report["animation_policy"] == "locomotion_loop")
    files = entity_native._project_files(model, clip, texture, mod, package, sources, "Bedrock Native Mob")
    entity_native._output(input_path, root)
    entity_native._materialize(root, files)
    return report | {"entity_id": entity_id, "mod_id": mod, "source": profile["source"],
                     "pack_uuid": profile["pack_uuid"], "source_sha256": profile["source_sha256"],
                     "physics": profile["physics"], "goals": profile["goals"]}
