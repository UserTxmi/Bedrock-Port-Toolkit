"""Opt-in extraction of static Java structure templates, not addon conversion."""
from hashlib import sha256
from pathlib import Path

from .eligibility import declarative_issues
from .ownership import GENERATED, _LEDGER, _stat
from .planner import _is_structure, _source
from .reader import InputError
from .structure_plan import conflicting_structures, plan_structure, structure_identifier


CONSTRAINTS = (
    "Only validated format-1 behavior-pack templates from packs with recognized script blockers are considered.",
    "Recognized script module and Script API blockers remain in the inventory; they are set aside only for raw template export.",
    "Any other manifest issue or UUID dependency, even a resolved one, excludes the template.",
    "The entire palette must use supported vanilla block states; entities, block position data, "
    "nonempty secondary layers, empty templates, and colliding output IDs are excluded.",
    "No automatic placement, generated registries, entrypoints, scripts, or gameplay export.",
    "Script side effects are unknown; Java loading, placement and Bedrock parity are not verified.",
    "Use a new output directory outside the input and any generated project; only Java NBT files are written.",
)


def _deny_custom(identifier):
    return None, f"{identifier}: non-vanilla block dependency"


def _new_output(source, output):
    output = Path(output)
    if ".." in output.parts or (output.anchor and not output.is_absolute()):
        raise InputError(f"unsafe output path: {str(output)!r}")
    root = output.absolute()
    for directory in (*reversed(root.parents), root):
        _stat(directory, str(directory), directory=True)
    source, destination = Path(source).resolve(), root.resolve()
    if source.is_relative_to(destination) or destination.is_relative_to(source):
        raise InputError("input and output must not overlap")
    if root.exists():
        raise InputError("structure export requires a new output directory")
    if any(_stat(parent / _LEDGER, str(parent / _LEDGER), directory=False) for parent in root.parents):
        raise InputError("structure export must not be inside a generated project")
    return root


def export_structures(plan, source, output, *, rotation):
    """Write NBT-only output in the existing reserved structure path layout.

    The fresh directory has no ownership ledger: normal conversion treats these
    files as unowned rather than replacing them or adopting the partial export.
    """
    root = _new_output(source, output)
    remaining_issues = declarative_issues(plan.pack_issues, plan.script_blockers)
    packs = {pack.uuid: pack for pack in plan.packs}
    templates = {}
    identifiers = []
    invalid = {}
    for pack in plan.packs:
        for path, raw in pack.files.items():
            if _is_structure(pack, path):
                key = (pack.uuid, _source(pack, path))
                try:
                    identifier = structure_identifier(path)
                except InputError as exc:
                    invalid[key] = str(exc)
                else:
                    templates[key] = raw
                    identifiers.append(identifier)
    # Scope collisions across the original input, even if one pack is blocked.
    conflicts = conflicting_structures(identifiers)
    selected, rejected, files = [], [], {}
    for entry in plan.entries:
        uuid = entry.pack_uuid
        key = uuid, entry.source
        unit = {"type": entry.kind, "id": entry.id, "source": entry.source, "pack_uuid": uuid}
        if key not in templates and key not in invalid:
            reason = "only standalone behavior-pack structures are exported"
        elif remaining_issues[uuid]:
            reason = "; ".join(remaining_issues[uuid])
        elif uuid not in plan.script_blockers:
            reason = "source pack has no recognized script blocker"
        elif packs[uuid].dependencies:
            reason = "manifest UUID dependencies are outside the standalone export scope"
        elif key in invalid:
            reason = invalid[key]
        elif entry.id in conflicts:
            reason = f"conflicting Java structure output: {entry.id}"
        else:
            raw = templates[key]
            structure = plan_structure(raw, rotation, _deny_custom)
            reason = structure.get("reason")
            if reason is None:
                namespace, name = entry.id.split(":", 1)
                path = f"{GENERATED}/resources/data/{namespace}/structure/{name}.nbt"
                files[path] = structure["structure_nbt"]
                selected.append(dict(unit, source_sha256=sha256(raw).hexdigest(), output=path, data=structure["data"]))
                continue
        rejected.append(dict(unit, reason=reason))

    if files:
        root.mkdir(parents=True, exist_ok=False)
        for path, data in sorted(files.items()):
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as stream:
                stream.write(data)
    return {"mode": "structures_only", "status": "partial" if files else "no_artifacts",
            "whole_addon": "not_converted", "parity": "not_verified", "script_side_effects": "unknown",
            "constraints": list(CONSTRAINTS), "selected": selected, "rejected": rejected, "inventory": plan.report()}
