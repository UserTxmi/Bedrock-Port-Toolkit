"""Plan Bedrock behavior profiles without running events or scripts."""
from collections import Counter
from hashlib import sha256

from .entity_events import analyze_events
from .partial_export import _companion_edges
from .planner import _dependencies, _identifier, _source
from .reader import InputError, read_addon, read_definition_json, safe_path


_ENTITY = "minecraft:entity"
_CLIENT = "minecraft:client_entity"
_DEFAULT_RENDER_CONTROLLER = "controller.render.default"
_ENTITY_FORMATS = {"1.8.0", "1.10.0", "1.12.0", "1.16.0", "1.20.0", "1.21.0", "1.21.40", "1.21.70", "1.21.110", "1.26.0"}
_CLIENT_FORMATS = {"1.8.0", "1.10.0"}
_DESCRIPTION_FLAGS = {"is_spawnable", "is_summonable", "is_experimental"}


def validate_entity_id(identifier, option):
    if _identifier(identifier):
        namespace, name = identifier.split(":")
        if namespace != "minecraft" and len(f"{name}.physics.json") <= 255:
            try:
                safe_path(f"{namespace}/{name}.physics.json")
                return
            except InputError:
                pass
    raise InputError(f"{option} must be a safe explicit custom entity identifier")


def _identifier_in(entity):
    description = entity.get("description") if isinstance(entity, dict) else None
    identifier = description.get("identifier") if isinstance(description, dict) else None
    return identifier if isinstance(identifier, str) else None


def _documents(pack, folder):
    for path in sorted(pack.files):
        if path.lower().startswith(folder + "/") and path.lower().endswith(".json"):
            try:
                yield path, read_definition_json(pack, path), None
            except InputError as exc:
                yield path, None, str(exc)


def _provenance(pack, path):
    return {"source": _source(pack, path), "pack_uuid": pack.uuid,
            "source_sha256": sha256(pack.files[path]).hexdigest()}


def _render_controller_blocker(pack):
    for path, document, error in _documents(pack, "render_controllers"):
        source = _source(pack, path)
        controllers = document.get("render_controllers") if isinstance(document, dict) else None
        if isinstance(controllers, dict) and any(name.casefold() == _DEFAULT_RENDER_CONTROLLER for name in controllers):
            return f"linked resource pack redeclares {_DEFAULT_RENDER_CONTROLLER}: {source}"
        if (error or not isinstance(controllers, dict) or document.keys() != {"format_version", "render_controllers"}
                or not isinstance(document["format_version"], str)
                or any(not name.startswith("controller.render.") or not isinstance(value, dict)
                       for name, value in controllers.items())):
            return f"cannot validate render controllers: {source}"
    return None


def _manifest_context(packs):
    closures, issues = _dependencies(packs)
    by_id = {pack.uuid: pack for pack in packs}
    scripts = {pack.uuid for pack in packs if any(path.lower().startswith("scripts/") for path in pack.files)}
    linked = {uuid for pack in packs if pack.kind == "data" for uuid, version in pack.dependencies
              if uuid in by_id and by_id[uuid].kind == "resources" and by_id[uuid].version == version}
    render_blockers = {uuid: _render_controller_blocker(by_id[uuid]) for uuid in sorted(linked)}
    return by_id, closures, issues, scripts, render_blockers


def _manifest_blockers(pack, context):
    by_id, closures, issues, scripts, render_blockers = context
    blockers = list(issues[pack.uuid])
    if scripts & closures[pack.uuid]:
        blockers.append("script files are not converted")
    if not issues[pack.uuid]:
        _, reason = _companion_edges(pack, by_id)
        if reason:
            blockers.append(reason)
    for uuid, _ in pack.dependencies:
        if reason := render_blockers.get(uuid):
            blockers.append(reason)
    return blockers


def supports_mob_version(document):
    version = document.get("format_version") if isinstance(document, dict) else None
    return isinstance(version, str) and version in _ENTITY_FORMATS


def _document_blockers(document, entity):
    if not isinstance(entity.get("components", {}), dict):
        raise InputError("components must be an object")
    blockers = []
    if unknown := sorted(document.keys() - {"format_version", _ENTITY}):
        blockers.append("unsupported entity document fields: " + ", ".join(unknown))
    if not supports_mob_version(document):
        raise InputError("unsupported behavior entity format_version")
    if unknown := sorted(entity.keys() - {"description", "components", "component_groups", "events"}):
        blockers.append("unsupported entity fields: " + ", ".join(unknown))
    description = entity["description"]  # A valid identifier already proves this is an object.
    if unknown := sorted(description.keys() - {"identifier"} - _DESCRIPTION_FLAGS):
        blockers.append("unsupported entity description fields: " + ", ".join(unknown))
    for field in sorted(description.keys() & _DESCRIPTION_FLAGS):
        value = description[field]
        if type(value) is not bool:
            blockers.append(f"description.{field} must be a boolean")
        elif value != (field != "is_experimental"):
            blockers.append(f"description.{field} is unsupported at this value")
    return blockers


def _spawn_blockers(packs):
    blockers, uncertainty = {}, None
    for pack in packs:
        if pack.kind != "data":
            continue
        for path, document, error in _documents(pack, "spawn_rules"):
            entity = document.get("minecraft:spawn_rules") if isinstance(document, dict) else None
            name = _identifier_in(entity)
            source = _source(pack, path)
            if error or name is None:
                uncertainty = uncertainty or f"cannot validate spawn rule {source}"
            else:
                blockers.setdefault(name.casefold(), []).append(f"spawn rules are not converted: {source}")
    return blockers, uncertainty


def _candidates(packs):
    for pack in packs:
        if pack.kind != "data":
            continue
        for path, doc, error in _documents(pack, "entities"):
            entity = doc.get(_ENTITY) if isinstance(doc, dict) else None
            row = _provenance(pack, path) | {"id": _identifier_in(entity)}
            yield pack, row, doc, entity, error


def _custom_family_members(records):
    # Two distinct witnesses suffice: one may be the selected entity itself.
    members = {"cow": {}, "player": {}}
    for _, row, _, entity, _ in records:
        name = row["id"]
        if not _identifier(name) or name.startswith("minecraft:"):
            continue
        groups = entity.get("component_groups")
        base = entity.get("components")
        for components in (base, *(groups.values() if isinstance(groups, dict) else ())):
            family = components.get("minecraft:type_family") if isinstance(components, dict) else None
            values = family.get("family") if isinstance(family, dict) else None
            if isinstance(values, list):
                for kind, witnesses in members.items():
                    if len(witnesses) < 2 and kind in values:
                        witnesses.setdefault(name, row["source"])
    return members


def _family_blockers(profiles, name, members):
    blockers = []
    for goal in profiles["goals"]["values"]["goals"]:
        if goal["kind"] == "nearest_attackable_target":
            family = goal["family"]
            for member, source in members.get(family, {}).items():
                if member != name:
                    blockers.append(f"exact {goal['entity_type']} target would narrow family {family!r}: {member} in {source}")
                    break
    return blockers


def _profiles(row, doc, entity, pack_blockers, spawn, members):
    name = row["id"]
    by_entity, uncertainty = spawn
    common = pack_blockers + _document_blockers(doc, entity)
    event = analyze_events(entity)
    base = event
    if event["initial_state"] is None or event["spawn_event"]:
        base = analyze_events({"components": entity.get("components", {})})
    profiles = {kind: base["initial_state"][kind] for kind in ("physics", "goals")}
    event_blockers = []
    if event["spawn_event"]:
        event_blockers.append(f"{event['spawn_event']}: native spawn initialization, external dispatch, "
                              "and reload equivalence are not proven")
    external = list(by_entity.get(name.casefold(), ()))
    if uncertainty:
        external.append(uncertainty)
    blockers = list(dict.fromkeys(common + event_blockers + base["blockers"] + event["blockers"]
                                  + external + _family_blockers(profiles, name, members)))
    postspawn = None
    if event["spawn_event"] and not event["blockers"]:
        state = event["initial_state"]
        effective = {kind: state[kind] for kind in profiles}
        lifecycle = {"spawn_event": event["spawn_event"], "active_groups": state["active_groups"],
                     "transitions": event["transitions"],
                     "blockers": common + event_blockers + external + _family_blockers(effective, name, members)}
        postspawn = lifecycle, effective
    return profiles, blockers, postspawn


def plan_behavior_exports(input_path, identifier):
    """Return selected base/conditional profiles, rejections, and whether the requested ID exists."""
    return plan_pack_behaviors(read_addon(input_path), identifier)


def plan_pack_behaviors(packs, identifier=None):
    """Analyze behavior profiles from an existing read_addon snapshot."""
    context = _manifest_context(packs)
    records = list(_candidates(packs))
    spawn, members = _spawn_blockers(packs), _custom_family_members(records)
    counts = Counter(row["id"].casefold() for _, row, _, _, _ in records if row["id"] is not None)
    selected, rejected, matched = [], [], False
    pack_profiles = {}
    for pack, row, doc, entity, error in records:
        name = row["id"]
        if name is not None and identifier is not None and name != identifier:
            continue
        matched |= name is not None and name == identifier
        try:
            if error:
                raise InputError(error)
            validate_entity_id(name, "description.identifier")
            if counts[name.casefold()] != 1:
                raise InputError("conflicting behavior entity identifier")
            if pack.uuid not in pack_profiles:
                pack_profiles[pack.uuid] = _manifest_blockers(pack, context)
            profiles, blockers, postspawn = _profiles(row, doc, entity, pack_profiles[pack.uuid], spawn, members)
            if not postspawn and not any(profile["accepted"] for profile in profiles.values()):
                raise InputError("no supported base behavior pieces" + (": " + "; ".join(blockers) if blockers else ""))
        except InputError as exc:
            rejected.append(row | {"reason": str(exc)})
        else:
            selected.append((row | {"blockers": blockers}, profiles, postspawn))
    return selected, rejected, matched


def _resolve_binding(resource_pack, identifier):
    matches = []
    for path, document, error in _documents(resource_pack, "entity"):
        client = document.get(_CLIENT) if isinstance(document, dict) else None
        name = _identifier_in(client)
        if error or name is None:
            raise InputError(f"cannot validate client entity {_source(resource_pack, path)}")
        if name.casefold() == identifier.casefold():
            matches.append((path, document, client, name))
    if len(matches) != 1 or matches[0][3] != identifier:
        raise InputError(f"{identifier}: expected one exact client entity in the linked resource pack")
    path, document, client, _ = matches[0]
    version = document.get("format_version")
    if (document.keys() != {"format_version", _CLIENT} or not isinstance(version, str)
            or version not in _CLIENT_FORMATS or client.keys() != {"description"}):
        raise InputError(f"{identifier}: unsupported client entity document")
    description = client["description"]
    if (description.keys() - {"identifier", "geometry", "textures", "materials", "render_controllers", "animations", "scripts"}
            or description.get("materials", {"default": "entity"}) not in ({"default": "entity"}, {"default": "entity_alphatest"})
            or description.get("render_controllers", [_DEFAULT_RENDER_CONTROLLER]) != [_DEFAULT_RENDER_CONTROLLER]):
        raise InputError(f"{identifier}: unsupported client entity description")
    bindings = {}
    for field, prefix in (("geometry", "geometry."), ("textures", "textures/")):
        mapping = description.get(field)
        value = mapping.get("default") if isinstance(mapping, dict) else None
        if not isinstance(value, str) or not value.startswith(prefix) or mapping.keys() != {"default"}:
            raise InputError(f"{identifier}: expected a single default client {field} binding")
        bindings[field] = value
    animations = description.get("animations", {})
    if not isinstance(animations, dict) or any(not alias or not isinstance(clip, str) or not clip.startswith("animation.")
                                               for alias, clip in animations.items()):
        raise InputError(f"{identifier}: unsupported client animation bindings")
    if len({alias.casefold() for alias in animations}) != len(animations):
        raise InputError(f"{identifier}: ambiguous client animation aliases")
    scripts = description.get("scripts", {})
    if not isinstance(scripts, dict) or scripts.keys() - {"animate"}:
        raise InputError(f"{identifier}: unsupported client scripts")
    animate = scripts.get("animate", [])
    if "animate" in scripts and (not isinstance(animate, list) or len(animate) != 1
                                 or not isinstance(animate[0], str) or animate[0] not in animations):
        raise InputError(f"{identifier}: unsupported client animation trigger")
    return _provenance(resource_pack, path) | {"geometry_id": bindings["geometry"],
            "texture_path": bindings["textures"] + ("" if bindings["textures"].endswith(".png") else ".png"),
            "animations": animations, "animate": animate,
            "clip_ids": [animations[animate[0]]] if animate else sorted(set(animations.values()))}


def resolve_mob(input_path, entity_id):
    """Resolve one runnable candidate and the linked pack; raise InputError on uncertainty."""
    validate_entity_id(entity_id, "--entity")
    return resolve_mob_from_packs(read_addon(input_path), entity_id)


def resolve_mob_from_packs(packs, entity_id):
    """Resolve the same strict candidate from a validated, already-loaded pack snapshot."""
    validate_entity_id(entity_id, "--entity")
    records = list(_candidates(packs))
    matches = []
    for pack, row, doc, entity, error in records:
        name = row["id"]
        if error or name is None:
            raise InputError(f"cannot validate behavior entity {row['source']}")
        if name.casefold() == entity_id.casefold():
            matches.append((pack, row, doc, entity))
    if len(matches) != 1 or matches[0][1]["id"] != entity_id:
        raise InputError(f"{entity_id}: expected one exact behavior entity in the input")
    pack, row, doc, entity = matches[0]
    context = _manifest_context(packs)
    profiles, blockers, _ = _profiles(row, doc, entity, _manifest_blockers(pack, context),
                                     _spawn_blockers(packs), _custom_family_members(records))
    if blockers:
        raise InputError(f"{entity_id}: {'; '.join(blockers)}")
    if not pack.dependencies:
        raise InputError(f"{entity_id}: expected one exact resource-pack companion UUID dependency")
    resource_pack = context[0][pack.dependencies[0][0]]
    binding = _resolve_binding(resource_pack, entity_id)
    return row | profiles | {"resource_pack": resource_pack, "binding": binding}


def validate_visual_selection(profile, geometry_id, texture_path, clip_id):
    """Require any supplied overrides to agree with the validated client binding."""
    binding = profile["binding"]
    if (geometry_id not in (None, binding["geometry_id"])
            or texture_path not in (None, binding["texture_path"])):
        raise InputError(f"{profile['id']}: geometry and texture must match the linked client entity")
    if clip_id is not None and clip_id not in binding["clip_ids"]:
        raise InputError(f"{profile['id']}: clip must match a linked client animation binding")
