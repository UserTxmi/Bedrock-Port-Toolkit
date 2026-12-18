"""Opt-in scaffolding for a standalone native Fabric entity preview."""
from pathlib import Path
import struct

from . import animation, entity_java, geometry
from .generator import _BUILD, _SETTINGS, _json
from .ownership import GENERATED, PREVIEW_MARKER, _LEDGER, _stat, reject_preview_output
from .planner import _png
from .reader import InputError, read_addon, read_definition_json, safe_path

_MOD = "bedrock_port_generated"
_JAVA = "bedrockport.entitypreview"


def _output(source, output):
    output = Path(output)
    if ".." in output.parts or (output.anchor and not output.is_absolute()):
        raise InputError(f"unsafe output path: {str(output)!r}")
    root = output.absolute()
    if len(root.parts) > 1:
        safe_path("/".join(root.parts[1:]))
    for directory in (*reversed(root.parents), root):
        _stat(directory, str(directory), directory=True)
    source, destination = Path(source).resolve(), root.resolve()
    if source.is_relative_to(destination) or destination.is_relative_to(source):
        raise InputError("input and output must not overlap")
    if root.exists():
        raise InputError("entity generation requires a new output directory")
    reject_preview_output(root)
    if any(_stat(parent / _LEDGER, str(parent / _LEDGER), directory=False) for parent in root.parents):
        raise InputError("entity generation must not be inside a generated project")
    return root


def _one(matches, kind, key):
    if not matches:
        raise InputError(f"{kind} {key!r} not found in resource packs")
    if len(matches) > 1:
        locations = ", ".join(f"{pack.source}:{path}" for pack, path, _ in matches)
        raise InputError(f"duplicate {kind} {key!r}: {locations}")
    return matches[0]


def _definition(packs, key, *, model):
    folder = "models/" if model else "animations/"
    field = "minecraft:geometry" if model else "animations"
    matches = []
    for pack in packs:
        for path in sorted(pack.files):
            if not (path.lower().startswith(folder) and path.lower().endswith(".json")):
                continue
            try:
                document = read_definition_json(pack, path)
            except InputError as exc:
                raise InputError(f"{pack.source}:{path}: {exc}") from exc
            if not isinstance(document, dict):
                continue
            entries = document.get(field)
            if model and isinstance(entries, list):
                for entry in entries:
                    desc = entry.get("description") if isinstance(entry, dict) else None
                    identifier = desc.get("identifier") if isinstance(desc, dict) else None
                    if isinstance(identifier, str) and identifier.casefold() == key.casefold():
                        matches.append((pack, path, (identifier, {**document, field: [entry]})))
            if model:
                for identifier in document:
                    if identifier.casefold() == key.casefold():
                        matches.append((pack, path, (identifier, None)))
            elif isinstance(entries, dict):
                for identifier, entry in entries.items():
                    if identifier.casefold() == key.casefold():
                        matches.append((pack, path, (identifier, {**document, field: {identifier: entry}})))
    kind = "geometry" if model else "clip"
    pack, path, (identifier, selected) = _one(matches, kind, key)
    if identifier != key:
        raise InputError(f"{kind} {key!r} not found in resource packs (IDs are case-sensitive)")
    if selected is None:
        raise InputError(f"{pack.source}:{path}: legacy geometry is unsupported: {key!r}")
    try:
        definitions = (geometry.parse_geometry(selected) if model else
                       animation.parse_animations(selected, allow_time_expressions=True))
        result = definitions[key]
    except ValueError as exc:
        raise InputError(f"{pack.source}:{path}: {exc}") from exc
    return {"id": key, "pack": pack.source, "source": path}, result


def generate(input_path, output_path, geometry_id, texture_path, clip_id=None):
    """Generate a summonable render-only entity from explicit resource-pack selections."""
    root = _output(input_path, output_path)
    report, model, clip, texture = _visuals(
        geometry_id, texture_path, clip_id,
        lambda: [pack for pack in read_addon(input_path) if pack.kind == "resources"],
    )
    _materialize(root, _project_files(model, clip, texture, _MOD, _JAVA, entity_java.SOURCES,
                                      "Bedrock Entity Preview"))
    return report | {"entity_id": f"{_MOD}:preview"}


def _visuals(geometry_id, texture_path, clip_id, resource_packs):
    if not isinstance(geometry_id, str) or not geometry_id.startswith("geometry.") or not geometry_id[9:].strip():
        raise InputError("geometry ID must be a nonempty geometry.* identifier")
    if clip_id is not None:
        if isinstance(clip_id, str) and clip_id.startswith("controller."):
            raise InputError("controller playback is unsupported")
        if not isinstance(clip_id, str) or not clip_id.startswith("animation.") or not clip_id[10:].strip():
            raise InputError("clip ID must be a nonempty animation.* identifier")
    if (not isinstance(texture_path, str) or not safe_path(texture_path).startswith("textures/")
            or not texture_path.endswith(".png")):
        raise InputError("texture path must be an explicit resource-pack path under textures/ ending in .png")
    packs = resource_packs()
    geometry_ref, model = _definition(packs, geometry_id, model=True)
    if not any(bone["cubes"] for bone in model["bones"]):
        raise InputError("selected geometry has no renderable cuboids")
    depths = {None: 0}
    for bone in model["bones"]:
        depth = depths[bone["parent"]] + 1
        if depth > 64:  # Minecraft bakes and renders parts recursively.
            raise InputError("geometry exceeds 64 nested bones")
        depths[bone["name"]] = depth

    pack, _, texture = _one([(pack, texture_path, pack.files[texture_path])
                            for pack in packs if texture_path in pack.files], "texture", texture_path)
    _png(texture, texture_path)
    size = struct.unpack_from(">II", texture, 16)
    atlas = model["texture_width"], model["texture_height"]
    if size != atlas:
        raise InputError(f"texture dimensions {size[0]}x{size[1]} do not match geometry atlas {atlas[0]}x{atlas[1]}")

    clip_ref = clip = None
    if clip_id is not None:
        clip_ref, clip = _definition(packs, clip_id, model=False)
        for name in clip["bones"]:
            if name not in depths:
                raise InputError(f"clip {clip_id!r} targets unknown model bone {name!r}")

    return ({"status": "generated", "geometry": geometry_ref, "clip": clip_ref,
             "texture": {"pack": pack.source, "source": texture_path},
             "client_validation": "not_run", "whole_addon": "not_converted"}, model, clip, texture)


def model_assets(model, clip, texture, mod):
    """Return the paired renderer assets relative to the main resource source set."""
    return {f"assets/{mod}/textures/entity/preview.png": texture,
            f"assets/{mod}/entity/preview.json": _json({"model": model, "clip": clip})}


def _project_files(model, clip, texture, mod, package, sources, title):
    resources = f"{GENERATED}/resources"
    return {
        PREVIEW_MARKER: b"Bedrock Port Toolkit entity preview\n",
        # The shared build runs server GameTests as part of `build`; this project has none.
        "build.gradle": (_BUILD.replace(f"{_MOD} {{ sourceSet", f"{mod} {{ sourceSet")
                         + "\ntasks.named('runGameTest') { enabled = false }\n").encode(),
        "settings.gradle": _SETTINGS.encode(),
        f"{resources}/fabric.mod.json": _json({
            "schemaVersion": 1, "id": mod, "version": "1.0.0", "name": title,
            "environment": "*",
            "entrypoints": {"main": [f"{package}.PreviewMod"], "client": [f"{package}.PreviewClient"]},
            "depends": {"minecraft": "26.3", "java": ">=25", "fabricloader": ">=0.20.1", "fabric-api": "*"},
        }),
        **{f"{resources}/{path}": raw for path, raw in model_assets(model, clip, texture, mod).items()},
        **{f"{GENERATED}/java/{package.replace('.', '/')}/{name}": java.encode()
           for name, java in sources.items()},
    }


def _materialize(root, files):
    # This project has separate ownership from `convert`. All names are fixed,
    # and neither an existing root nor an existing file may be adopted.
    root.mkdir(parents=True, exist_ok=False)
    for path, raw in files.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(raw)
