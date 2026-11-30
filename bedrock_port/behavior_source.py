"""Plan static Bedrock behavior profiles without applying events or running scripts."""
from collections import Counter
from hashlib import sha256

from .entity_goals import analyze_goals
from .entity_physics import analyze_physics
from .partial_export import _companion_edges
from .planner import _dependencies, _identifier, _source
from .reader import InputError, read_addon, read_definition_json, safe_path


_ENTITY = "minecraft:entity"
_CLIENT = "minecraft:client_entity"
_ENTITY_FORMATS = {"1.8.0", "1.10.0", "1.12.0", "1.16.0", "1.20.0", "1.21.0", "1.21.110", "1.26.0"}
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


def _manifest_context(packs):
    closures, issues = _dependencies(packs)
    by_id = {pack.uuid: pack for pack in packs}
    scripts = {pack.uuid for pack in packs if any(path.lower().startswith("scripts/") for path in pack.files)}
    return by_id, closures, issues, scripts


def _manifest_blockers(pack, context):
    by_id, closures, issues, scripts = context
    blockers = list(issues[pack.uuid])
    if scripts & closures[pack.uuid]:
        blockers.append("script files are not converted")
    if not issues[pack.uuid]:
        _, reason = _companion_edges(pack, by_id)
        if reason:
            blockers.append(reason)
    return blockers


def _static_profiles(document, entity):
    components = entity.get("components", {})
    if not isinstance(components, dict):
        raise InputError("components must be an object")
    blockers = []
    if unknown := sorted(document.keys() - {"format_version", _ENTITY}):
        blockers.append("unsupported entity document fields: " + ", ".join(unknown))
    version = document.get("format_version")
    if not isinstance(version, str) or version not in _ENTITY_FORMATS:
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
    for field in ("component_groups", "events"):
        value = entity.get(field, {})
        if not isinstance(value, dict):
            blockers.append(f"{field} must be an object")
        elif value:
            blockers.append(f"nonempty {field} are not converted")

    physics, goals = analyze_physics(components), analyze_goals(components)
    rejected = physics["rejected"] | goals["rejected"]
    owned = set(physics["accepted"]) | set(goals["accepted"]) | rejected.keys()
    for key in sorted(components):
        if key in rejected:
            blockers.append(f"{key}: {rejected[key]}")
        elif key not in owned:
            blockers.append(f"unsupported component: {key}")
    for key, missing in goals["values"]["missing_dependencies"].items():
        blockers.append(f"{key}: missing dependencies: {', '.join(missing)}")
    return {"physics": physics, "goals": goals}, blockers


def _spawn_blockers(pack):
    blockers, uncertainty = {}, None
    for path, document, error in _documents(pack, "spawn_rules"):
        entity = document.get("minecraft:spawn_rules") if isinstance(document, dict) else None
        name = _identifier_in(entity)
        source = _source(pack, path)
        if error or name is None:
            uncertainty = uncertainty or f"cannot validate spawn rule {source}"
        else:
            blockers.setdefault(name.casefold(), f"spawn rules are not converted: {source}")
    return blockers, uncertainty


def _candidates(packs):
    for pack in packs:
        if pack.kind != "data":
            continue
        for path, doc, error in _documents(pack, "entities"):
            entity = doc.get(_ENTITY) if isinstance(doc, dict) else None
            row = _provenance(pack, path) | {"id": _identifier_in(entity)}
            yield pack, row, doc, entity, error


def _profiles(row, doc, entity, pack_blockers, spawn):
    profiles, blockers = _static_profiles(doc, entity)
    by_entity, uncertainty = spawn
    return profiles, pack_blockers + blockers + [reason for reason in (by_entity.get(row["id"].casefold()), uncertainty)
                                                if reason is not None]


def plan_behavior_exports(input_path, identifier):
    """Return selected static profiles, rejections, and whether the requested ID exists."""
    packs = read_addon(input_path)
    context = _manifest_context(packs)
    records = list(_candidates(packs))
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
                pack_profiles[pack.uuid] = _manifest_blockers(pack, context), _spawn_blockers(pack)
            profiles, blockers = _profiles(row, doc, entity, *pack_profiles[pack.uuid])
            if not any(profile["accepted"] for profile in profiles.values()):
                raise InputError("no supported base behavior pieces" + (": " + "; ".join(blockers) if blockers else ""))
        except InputError as exc:
            rejected.append(row | {"reason": str(exc)})
        else:
            selected.append((row | {"blockers": blockers}, profiles))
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
            or description.get("render_controllers", ["controller.render.default"]) != ["controller.render.default"]):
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
    scripts = description.get("scripts", {})
    if not isinstance(scripts, dict) or scripts.keys() - {"animate"}:
        raise InputError(f"{identifier}: unsupported client scripts")
    if "animate" in scripts:
        animate = scripts["animate"]
        # Recognize a single declared alias as binding metadata; never execute it.
        if not isinstance(animate, list) or len(animate) != 1 or not isinstance(animate[0], str) or animate[0] not in animations:
            raise InputError(f"{identifier}: unsupported client animation trigger")
        animations = {animate[0]: animations[animate[0]]}
    return _provenance(resource_pack, path) | {"geometry_id": bindings["geometry"],
            "texture_path": bindings["textures"] + ("" if bindings["textures"].endswith(".png") else ".png"),
            "clip_ids": sorted(set(animations.values()))}


def resolve_mob(input_path, entity_id):
    """Resolve one runnable candidate and the linked pack; raise InputError on uncertainty."""
    validate_entity_id(entity_id, "--entity")
    packs = read_addon(input_path)
    matches = []
    for pack, row, doc, entity, error in _candidates(packs):
        name = row["id"]
        if error or name is None:
            raise InputError(f"cannot validate behavior entity {row['source']}")
        if name.casefold() == entity_id.casefold():
            matches.append((pack, row, doc, entity))
    if len(matches) != 1 or matches[0][1]["id"] != entity_id:
        raise InputError(f"{entity_id}: expected one exact behavior entity in the input")
    pack, row, doc, entity = matches[0]
    context = _manifest_context(packs)
    profiles, blockers = _profiles(row, doc, entity, _manifest_blockers(pack, context), _spawn_blockers(pack))
    if blockers:
        raise InputError(f"{entity_id}: {'; '.join(blockers)}")
    if not pack.dependencies:
        raise InputError(f"{entity_id}: expected one exact resource-pack companion UUID dependency")
    resource_pack = context[0][pack.dependencies[0][0]]
    binding = _resolve_binding(resource_pack, entity_id)
    return row | profiles | {"resource_pack": resource_pack, "binding": binding}


def validate_visual_selection(profile, geometry_id, texture_path, clip_id):
    """Require explicit visual selections to agree with the validated client binding."""
    binding = profile["binding"]
    if geometry_id != binding["geometry_id"] or texture_path != binding["texture_path"]:
        raise InputError(f"{profile['id']}: geometry and texture must match the linked client entity")
    if clip_id is not None and clip_id not in binding["clip_ids"]:
        raise InputError(f"{profile['id']}: clip must match a linked client animation binding")
