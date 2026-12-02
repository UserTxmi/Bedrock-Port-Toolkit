"""Prepare standalone resource-pack model groups, not a Java integration."""
from collections import Counter
from contextlib import ExitStack
from hashlib import sha256
import json

from .entity_export import _output_root, _prepare_visuals, _requested_ids
from .ownership import _stat
from .reader import InputError


_MANIFEST = "family-export-manifest.json"
_FABRIC_MARKERS = ("fabric.mod.json", "src/main/resources/fabric.mod.json",
                   "src/generated/main/resources/fabric.mod.json")


def _stage(root, files):
    # Roll back only directories and files this call created exclusively.
    with ExitStack() as rollback:
        for directory in (*reversed(root.parents), root):
            if directory != root and _stat(directory, str(directory), directory=True):
                continue
            directory.mkdir()
            rollback.callback(directory.rmdir)
        for filename, payload in sorted(files.items()):
            path = root / filename
            with path.open("xb") as stream:
                rollback.callback(path.unlink)
                stream.write(payload)
        rollback.pop_all()


def export_family(input_path, output_path, family, ids=()):
    """Return source-located model groups; write a manifest only with artifacts.

    The supported family is ``model`` (resource-pack normalized geometry only).
    Select exact geometry IDs, or pass no IDs to select all. Unidentified
    candidates are always reported; they prevent proving model ID uniqueness.
    No client entity bindings, textures, Java registration or runtime validation
    are included in the artifact scope.
    """
    if family != "model":
        raise InputError(f"unsupported artifact family: {family!r}")
    requested = _requested_ids(ids)
    root = _output_root(input_path, output_path)
    for parent in root.parents:
        for marker in _FABRIC_MARKERS:
            path = parent / marker
            if _stat(path, str(path), directory=False):
                raise InputError("family export must not be inside a Fabric project")

    rows, files, unmatched = _prepare_visuals(input_path, models=True, requested=requested, require_known_ids=True)
    groups = []
    occurrences = Counter()
    for status, row in rows:
        identifier = row["id"]
        if requested and identifier is not None and identifier not in requested:
            continue
        identity = (row["pack_uuid"], family, row["source"], row["entry"])
        occurrences[identity] += 1
        key = json.dumps((*identity, occurrences[identity]), separators=(",", ":"))
        group = {field: row[field] for field in ("id", "pack_uuid", "source", "source_sha256", "entry")}
        resource = {"entry": row["entry"], "status": status}
        if "output" in row:
            output = row["output"]
            resource.update(status="preserved", output=output, sha256=sha256(files[output]).hexdigest())
        else:
            resource["reason"] = row["reason"]
        resources = [resource, *(dict(limitation, status="manual") for limitation in row.get("limitations", ()))]
        groups.append(dict(group, key=key, status=status, resources=resources))

    incomplete = unmatched or any(group["status"] != "preserved" for group in groups)
    report = {"family": family, "status": ("partial" if incomplete else "prepared") if files else "no_artifacts",
              "requested": sorted(requested), "unmatched": sorted(unmatched), "groups": groups,
              "scope": "standalone_normalized_geometry", "integration": "not_applied",
              "runtime_validation": "not_run", "parity": "not_verified"}
    if files:
        # Prepare and collision-check the entire set before creating the destination.
        if len({path.casefold() for path in (*files, _MANIFEST)}) != len(files) + 1:
            raise InputError("conflicting family export filenames")
        files[_MANIFEST] = (json.dumps(report, indent=2, sort_keys=True) + "\n").encode("ascii")
        _stage(root, files)
    return report
