"""Resolve native-mob visuals from the validated resource-pack companion."""
from . import behavior_source, entity_native
from .reader import InputError


def resolve_visuals(profile, geometry_id=None, texture_path=None, clip_id=None):
    behavior_source.validate_visual_selection(profile, geometry_id, texture_path, clip_id)
    binding = profile["binding"]
    resource_pack = profile["resource_pack"]
    selection = {
        "geometry": "client default geometry" if geometry_id is None else "explicit match to client default geometry",
        "texture": "client default texture" if texture_path is None else "explicit match to client default texture",
    }
    if clip_id is not None:
        policy = "locomotion_loop"
        selection["animation"] = (
            "explicit --clip uses native walk progress instead of the unconditional scripts.animate trigger"
            if binding["animate"] else "explicit --clip opts into native walk progress"
        )
    elif binding["animate"]:
        alias, = binding["animate"]
        clip_id = binding["animations"][alias]
        policy = "entity_age"
        selection["animation"] = f"unconditional scripts.animate alias {alias!r}; playback follows entity age"
    else:
        policy = "static"
        selection["animation"] = "no scripts.animate trigger; declared aliases are not played"

    # Passing only the linked pack to the existing visual loader guarantees that
    # each winning pack-relative source path belongs to this pack, not a fallback.
    report, model, clip, texture = entity_native._visuals(
        binding["geometry_id"], binding["texture_path"], clip_id, lambda: (resource_pack,),
    )
    if policy == "locomotion_loop" and (clip["loop"] is not True or clip["duration_seconds"] <= 0):
        raise InputError("native locomotion requires a positive-duration looping clip")
    for kind in ("geometry", "texture", "clip"):
        if (ref := report[kind]) is not None:
            provenance = behavior_source._provenance(resource_pack, ref["source"])
            ref.update(pack_uuid=provenance["pack_uuid"], source_sha256=provenance["source_sha256"])
    return (report | {"binding": binding, "selection": selection, "animation_policy": policy},
            model, clip, texture)
