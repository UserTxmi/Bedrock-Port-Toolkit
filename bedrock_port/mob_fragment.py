"""One summonable, strictly linked mob in the ordinary conversion project."""
from dataclasses import dataclass, replace

from .reader import InputError


MOB_PACKAGE = "bedrockport.generated.singlemob"
MOB_NAMESPACE = "bedrock_port_generated"
MOB_JAVA = frozenset(
    f"java/{MOB_PACKAGE.replace('.', '/')}/{name}.java"
    for name in ("PreviewMod", "PreviewClient", "PreviewModel", "PreviewFaces", "ExactTargetGoal",
                 "BoundedPlayerLookGoal", "BoundedRandomLookGoal")
)
MOB_ASSETS = frozenset((f"assets/{MOB_NAMESPACE}/textures/entity/preview.png",
                        f"assets/{MOB_NAMESPACE}/entity/preview.json"))
_REQUIRED_CLASSES = frozenset(path for path in MOB_JAVA if "/Preview" in path)
MOB_CLIENT = f"{MOB_PACKAGE}.PreviewClient"
MOB_INITIALIZE = f"        new {MOB_PACKAGE}.PreviewMod().onInitialize();"
_ASSET_PATHS = frozenset(f"resources/{path}" for path in MOB_ASSETS)


@dataclass(frozen=True)
class MobFragment:
    entity_id: str
    files: tuple[tuple[str, bytes], ...]


def fragment_files(fragment, entity_id):
    if not isinstance(fragment, MobFragment) or fragment.entity_id != entity_id:
        raise InputError(f"missing native mob fragment: {entity_id}")
    files = dict(fragment.files)
    if (len(files) != len(fragment.files)
            or not (_ASSET_PATHS | _REQUIRED_CLASSES) <= files.keys()
            or files.keys() - MOB_JAVA - _ASSET_PATHS
            or any(not isinstance(raw, bytes) or not raw for raw in files.values())):
        raise InputError(f"invalid native mob fragment: {entity_id}")
    return files


def _is_bounded_age_position(clip):
    # resolve_payload already validates the winning definition, its companion
    # pack, the renderer's number range, and every target bone. Admit only a
    # continuous one-second offset ramp that loops or holds its final pose.
    if clip is None or clip["duration_seconds"] != 1 or len(clip["bones"]) != 1:
        return False
    if clip["loop"] is not True and clip["loop"] != "hold_on_last_frame":
        return False
    channels, = clip["bones"].values()
    if channels.keys() != {"position"}:
        return False
    position = channels["position"]
    frames = position.get("keyframes", ())
    if position.get("interpolation") != "linear" or len(frames) != 2:
        return False
    first, last = frames
    return (first["time_seconds"] == 0 and last["time_seconds"] == 1
            and first["pre"] == first["post"] == [0, 0, 0]
            and last["pre"] == last["post"]
            and any(last["post"])
            and all(type(component) in (int, float) for frame in frames for component in frame["post"]))


def plan_single_mob(plan):
    # Delay importing the strict specialist pipeline to keep the planner's module
    # graph acyclic and avoid parsing entities for ordinary item/block add-ons.
    candidates = [(index, entry) for index, entry in enumerate(plan.entries)
                  if entry.kind == "entity" and entry.id is not None
                  and entry.source.lower().endswith(".json")]
    if not candidates:
        return plan
    from . import behavior_java, behavior_native, behavior_source, entity_native

    entries = list(plan.entries)
    records = tuple(behavior_source._candidates(plan.packs))
    # Leave inventories that aren't even in the native format range untouched.
    # They can still be competing declarations and must remain in records.
    entity_origins = {(pack.uuid, row["source"]) for pack, row, doc, *_ in records
                      if behavior_source.supports_mob_version(doc)}
    supported = [(index, entry) for index, entry in candidates
                 if (entry.pack_uuid, entry.source) in entity_origins]
    for index, entry in supported:
        try:
            rival = next((other for _, other, *_ in records if other["id"] is None
                          or (other["pack_uuid"], other["source"]) != (entry.pack_uuid, entry.source)), None)
            if rival is not None:
                raise InputError("ordinary conversion requires exactly one behavior entity; "
                                 f"additional or uncertain entity: {rival['source']}")
            if any(other is not entry and other.id is not None and other.id.casefold() == entry.id.casefold()
                   and other.kind in {"item", "block", "entity"}
                   and (other.pack_uuid, other.source) != (entry.pack_uuid, entry.source)
                   for other in plan.entries):
                raise InputError(f"ambiguous generated identifier: {entry.id}")
            profile = behavior_source.resolve_mob_from_packs(plan.packs, entry.id)
            visual, model, clip, texture = behavior_native.resolve_payload(profile)
            policy = visual["animation_policy"]
            if policy == "entity_age":
                if not _is_bounded_age_position(clip):
                    raise InputError("ordinary mob conversion requires one numeric linear position track "
                                     "with two continuous keyframes spanning one second, "
                                     "and loop true or hold_on_last_frame")
            elif policy != "static" or clip is not None:
                raise InputError("ordinary mob conversion requires static visuals or bounded entity-age playback")
        except InputError as exc:
            entries[index] = replace(entry, reason=str(exc))
            continue

        sources = behavior_java.sources(profile, MOB_NAMESPACE, MOB_PACKAGE, locomotion=False)
        files = {f"java/{MOB_PACKAGE.replace('.', '/')}/{name}": source.encode()
                 for name, source in sources.items()}
        files.update({f"resources/{path}": raw for path, raw in
                      entity_native.model_assets(model, clip, texture, MOB_NAMESPACE).items()})
        fragment = MobFragment(entry.id, tuple(sorted(files.items())))
        fragment_files(fragment, entry.id)
        data = {
            "profile": "summonable_static_mob", "animation_policy": policy, "runtime_validation": "not_run",
            "source_sha256": profile["source_sha256"],
            "client_binding": visual["binding"], "geometry": visual["geometry"], "texture": visual["texture"],
        }
        limitation = "One summonable mob with static rendering; no natural spawn, loot, or active animation."
        if policy == "entity_age":
            data.update(profile="summonable_entity_age_mob", clip=visual["clip"],
                        animation_selection=visual["selection"]["animation"])
            limitation = ("One summonable mob with an unconditional entity-age position loop; "
                          "no natural spawn, loot, locomotion animation, or animation controllers.")
            if clip["loop"] == "hold_on_last_frame":
                data.update(profile="summonable_entity_age_hold_mob", animation_completion="hold_on_last_frame")
                limitation = ("One summonable mob whose unconditional position animation holds its final pose; "
                              "no natural spawn, loot, locomotion animation, or animation controllers.")
        entries[index] = replace(entry, reason=None, manual=True, mob=fragment, data=data,
                                 limitations=(limitation, "Native runtime behavior is not verified by conversion."))
    return replace(plan, entries=tuple(entries))
