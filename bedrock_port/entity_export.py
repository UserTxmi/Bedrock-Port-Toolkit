"""Opt-in extraction of normalized model and clip data from resource packs."""
from collections import Counter
from hashlib import sha256
import json
from math import isfinite
import re

from .animation import parse_animations, sample_pose
from .geometry import UnsupportedGeometry, standalone_geometry
from .partial_export import _new_output
from .planner import _source
from .reader import InputError, read_addon, read_definition_json, safe_path


_MAX_CANDIDATES = 4096
_MAX_JSON_MIB = 16
_MAX_SAMPLES = 32
_IDENTIFIER = re.compile(r"[a-zA-Z0-9_-]+(?:\.[a-zA-Z0-9_-]+)*")
_GEOMETRY = "minecraft:geometry"
_ANIMATIONS = "animations"
_CONTROLLERS = "animation_controllers"
_MODEL_UNITS = {"axes": "Java model space", "length": "model pixels (16 per block)",
                "rotation": "degrees (X then Y then Z)", "visible_bounds": "blocks"}
_ANIMATION_UNITS = {"axes": "Bedrock local space", "position": "model pixels (16 per block)",
                    "rotation": "degrees", "scale": "multiplier", "time": "seconds"}


def configure_export_commands(commands):
    for name, directory, description in (
        ("export-models", "models/",
         "Supported 1.12.0, 1.16.0, 1.21.0 and 1.26.0 geometry: cuboids and single-axis planes with box or explicit "
         "per-face UVs; Java axes, model pixels and degrees. Per-face source-only material instance labels are "
         "preserved as source_material_instances, not resolved textures or Java material slots. Legacy geometry, "
         "meshes, and mirrored per-face UVs are not exported. GUI item display transforms are not translated; "
         "the reported GUI-only omission does not alter normalized geometry."),
        ("export-animations", "animations/ and animation_controllers/",
         "Supported 1.8.0, 1.10.0 or unversioned clips have constant or linear keyframed tracks in Bedrock local "
         "axes, model pixels, degrees, scale multipliers and seconds. Transform components can be numbers or "
         "tagged math.sin/math.cos waves of query.anim_time or query.life_time (also q.), with numeric frequency "
         "factors, phase, amplitude and offset. Clip-time waves require positive declared or inferred duration. "
         "Other MoLang, non-linear interpolation, custom timing, blending, events and controller playback "
         "are not exported."),
    ):
        command = commands.add_parser(
            name, help=description,
            description=f"Read resource-pack JSON under {directory}. {description} "
                        "Write one normalized <ID>.json per selected supported entry, plus a stdout JSON report with "
                        "provenance and rejections (including unselected unsupported entries). Ambiguous IDs "
                        "(case-insensitive) in readable declarations are rejected. No copied textures, Fabric "
                        "project, whole-addon conversion or parity claim. A new output directory outside the input "
                        "and generated projects is required; nothing is created if no artifact is selected. "
                        "IDs must be at most 128 ASCII letters, digits, underscores, hyphens and separating dots, "
                        "and safe as filenames. Limits: reader input limits (16 MiB per member, 128 MiB total, "
                        "65,536 entries); "
                        f"{_MAX_CANDIDATES} candidate entries, {_MAX_CANDIDATES} requested IDs and "
                        f"{_MAX_JSON_MIB} MiB of JSON artifacts total.",
        )
        command.add_argument("input", help="directory or ZIP-based Bedrock archive with a resource-pack manifest")
        command.add_argument("output", help="new output directory for normalized JSON")
        command.add_argument("--id", action="append", default=[], metavar="ID",
                             help="select this exact ID (repeatable; default: all supported IDs); "
                                  "missing IDs are reported separately")
        if name == "export-animations":
            command.add_argument("--sample", action="append", default=[], metavar="SECONDS",
                                 help=f"include a local numeric pose at this time (repeatable; at most {_MAX_SAMPLES} "
                                      "finite times in seconds; default: no samples). For query.life_time, entity age "
                                      "defaults to the same time clamped at zero, without clip wrapping or clamping.")


def _safe_id(identifier):
    if (not isinstance(identifier, str) or len(identifier) > 128
            or not _IDENTIFIER.fullmatch(identifier)):
        return False
    try:
        safe_path(f"{identifier}.json")
    except InputError:
        return False
    return True


def _sample_times(values):
    if len(values) > _MAX_SAMPLES:
        raise InputError(f"at most {_MAX_SAMPLES} --sample values are allowed")
    try:
        times = [float(value) for value in values]
    except ValueError:
        raise InputError("--sample requires finite seconds") from None
    if not all(map(isfinite, times)):
        raise InputError("--sample requires finite seconds")
    return times


def _entries(doc, *, models):
    """Yield (location, ID, singleton parser input, rejection) for each declaration."""
    if not isinstance(doc, dict):
        yield "$", None, None, "expected a JSON object"
        return
    fields = {_GEOMETRY} if models else {_ANIMATIONS, _CONTROLLERS}
    for field, body in doc.items():
        if field == "format_version":
            continue
        base = {"format_version": doc["format_version"]} if "format_version" in doc else {}
        if models and field == _GEOMETRY and isinstance(body, list):
            for index, model in enumerate(body):
                description = model.get("description") if isinstance(model, dict) else None
                identifier = description.get("identifier") if isinstance(description, dict) else None
                yield f"{field}[{index}]", identifier, dict(base, **{field: [model]}), None
        elif not models and field in fields and isinstance(body, dict):
            for identifier, entry in body.items():
                location = f"{field}.{identifier}"
                if field == _CONTROLLERS:
                    yield location, identifier, None, "controller playback is unsupported"
                else:
                    yield location, identifier, dict(base, animations={identifier: entry}), None
        elif field in fields:
            kind = "an array" if models else "an object"
            yield field, None, None, f"{field}: expected {kind}"
        elif models and field.startswith("geometry."):
            yield field, field, None, "legacy geometry is unsupported"
        else:
            yield field, None, None, "unsupported document field"
    if not fields.intersection(doc) and not (models and any(field.startswith("geometry.") for field in doc)):
        yield "$", None, None, f"missing {(_GEOMETRY if models else _ANIMATIONS)} declarations"


def _candidates(packs, *, models):
    prefixes = ("models/",) if models else ("animations/", "animation_controllers/")
    for pack in packs:
        if pack.kind != "resources":
            continue
        for path, raw in sorted(pack.files.items()):
            if not path.lower().startswith(prefixes) or not path.lower().endswith(".json"):
                continue
            provenance = {"source": _source(pack, path), "pack_uuid": pack.uuid,
                          "source_sha256": sha256(raw).hexdigest()}
            try:
                doc = read_definition_json(pack, path)
            except InputError as exc:
                entries = [("$", None, None, str(exc))]
            else:
                entries = _entries(doc, models=models)
            for location, identifier, singleton, reason in entries:
                # Controllers do not define clip IDs. Legacy geometries do define model IDs.
                is_asset = models or not location.startswith(f"{_CONTROLLERS}.")
                identifier = identifier if isinstance(identifier, str) else None
                yield provenance, location, identifier, is_asset, singleton, reason


def _short(text):
    # Keep diagnostics bounded independently of source document string sizes.
    return text if text is None or len(text) <= 512 else text[:509] + "..."


def _artifact(data, identifier, units, times, limit):
    encoder = json.JSONEncoder(allow_nan=False, separators=(",", ":"), sort_keys=True)
    payload = bytearray()

    def append(chunks):
        for chunk in chunks:
            raw = chunk.encode("ascii")  # JSONEncoder escapes all non-ASCII characters.
            if len(raw) > limit - len(payload):
                raise InputError(f"entity export exceeds {_MAX_JSON_MIB} MiB of JSON artifacts")
            payload.extend(raw)

    # Serialize one pose at a time. A file and total-output limit apply even
    # when repeated sample times would multiply a large clip's emitted size.
    append(['{"id":'])
    append(encoder.iterencode(identifier))
    append([',"units":'])
    append(encoder.iterencode(units))
    append([',"data":'])
    append(encoder.iterencode(data))
    if times:
        append([',"samples":['])
        for index, time in enumerate(times):
            if index:
                append([','])
            try:
                pose = sample_pose(data, time, life_time_seconds=max(0.0, time))
            except ValueError as exc:
                raise InputError(str(exc)) from None
            append(encoder.iterencode({"time_seconds": time, "pose": pose}))
        append([']'])
    append(['}\n'])
    return payload


def _requested_ids(identifiers):
    if len(identifiers) > _MAX_CANDIDATES:
        raise InputError(f"at most {_MAX_CANDIDATES} --id values are allowed")
    for identifier in identifiers:
        if not _safe_id(identifier):
            value = _short(identifier) if isinstance(identifier, str) else identifier
            raise InputError(f"unsafe --id: {value!r}")
    return set(identifiers)


def _output_root(source, output):
    root = _new_output(source, output)
    # Validate literal directory components as well as the shared policy's
    # overlap, reparse-point and ownership checks (notably on Windows).
    if len(root.parts) > 1:
        safe_path("/".join(root.parts[1:]))
    return root


def _prepare_visuals(source, *, models, requested, times=(), grouped=False):
    candidates = []
    names = Counter()
    known = set()
    unidentified = False
    for candidate in _candidates(read_addon(source), models=models):
        if len(candidates) == _MAX_CANDIDATES:
            raise InputError(f"entity export exceeds {_MAX_CANDIDATES} candidate entries")
        candidates.append(candidate)
        _, _, identifier, is_asset, _, _ = candidate
        if is_asset and identifier is None:
            unidentified = True
        if is_asset and _safe_id(identifier):
            names[identifier.casefold()] += 1
            known.add(identifier)

    rows, files = [], {}
    remaining = _MAX_JSON_MIB * 1024 * 1024
    units = _MODEL_UNITS if models else _ANIMATION_UNITS
    for provenance, location, identifier, is_asset, singleton, reason in candidates:
        row = dict(provenance, entry=_short(location), id=_short(identifier))
        status = "omitted" if reason and identifier is not None else "rejected"
        limitations = []
        if is_asset and identifier is not None and not _safe_id(identifier):
            reason, status = "unsafe export identifier", "rejected"
        elif is_asset and identifier is not None and names[identifier.casefold()] > 1:
            reason, status = "conflicting export identifier", "omitted"
        if reason is None:
            try:
                if models:
                    parsed, limitations = standalone_geometry(singleton, location, detail_transform_errors=grouped)
                else:
                    parsed = parse_animations(singleton, allow_time_expressions=True)
                data = parsed[identifier]
            except UnsupportedGeometry as exc:
                reason, status = str(exc), "omitted"
            except ValueError as exc:
                reason = str(exc)
        if reason is not None:
            rows.append((status, dict(row, reason=_short(reason))))
        elif not requested or identifier in requested:
            if grouped and unidentified:
                rows.append(("omitted", dict(row, reason="model ID uniqueness is unverified: "
                                                         "resource declarations could not be read")))
                continue
            filename = f"{identifier}.json"
            payload = _artifact(data, identifier, units, times, remaining)
            remaining -= len(payload)
            files[filename] = payload
            selected = dict(row, output=filename)
            if limitations:
                selected["limitations"] = limitations
            rows.append(("manual" if limitations else "preserved", selected))
    return rows, files, requested - known


def export_entities(source, output, *, models, identifiers=(), samples=()):
    """Create standalone artifacts; successful extraction is not client validation."""
    requested = _requested_ids(identifiers)
    times = _sample_times(samples)
    root = _output_root(source, output)
    rows, files, unmatched = _prepare_visuals(source, models=models, requested=requested, times=times)
    selected = [row for _, row in rows if "output" in row]
    rejected = [row for _, row in rows if "reason" in row]
    if files:
        root.mkdir(parents=True, exist_ok=False)
        for filename, payload in sorted(files.items()):
            with (root / filename).open("xb") as stream:
                stream.write(payload)
    return {"mode": "models_only" if models else "animations_only", "status": "partial" if files else "no_artifacts",
            "whole_addon": "not_converted", "parity": "not_verified", "selected": selected, "rejected": rejected,
            "requested": sorted(requested), "unmatched": sorted(unmatched)}
