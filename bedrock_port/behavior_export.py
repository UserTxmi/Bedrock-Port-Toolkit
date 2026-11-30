"""Write normalized base and conditional postspawn behavior JSON, not a mod."""
import json

from .behavior_source import plan_behavior_exports, validate_entity_id
from .partial_export import _new_output
from .reader import safe_path


def export_behaviors(input_path, output_path, identifier=None):
    if identifier is not None:
        validate_entity_id(identifier, "--id")
    root = _new_output(input_path, output_path)
    if len(root.parts) > 1:
        safe_path("/".join(root.parts[1:]))
    candidates, rejected, matched = plan_behavior_exports(input_path, identifier)
    files, selected = {}, []

    def collect(profiles, prefix, metadata):
        outputs = {}
        for kind, profile in profiles.items():
            if profile["accepted"]:
                path = f"{prefix}.{kind}.json"
                outputs[kind] = path
                files[path] = (json.dumps(metadata | profile | {"profile": kind, "runtime": "not_generated"},
                                          allow_nan=False, indent=2, sort_keys=True) + "\n").encode("ascii")
        return outputs

    for row, profiles, postspawn in candidates:
        namespace, name = row["id"].split(":")
        entry = row | {"outputs": collect(profiles, f"{namespace}/{name}", row)}
        if postspawn:
            lifecycle, effective = postspawn
            outputs = collect(effective, f"{namespace}/.postspawn/{name}", row | lifecycle | {"state": "postspawn"})
            entry["postspawn"] = lifecycle | {"outputs": outputs}
        selected.append(entry)
    if files:
        root.mkdir(parents=True, exist_ok=False)
        for path, payload in sorted(files.items()):
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as stream:
                stream.write(payload)
    return {"mode": "behaviors_only", "status": "partial" if files else "no_artifacts",
            "whole_addon": "not_converted", "runtime": "not_generated", "parity": "not_verified",
            "selected": selected, "rejected": rejected, "requested": [identifier] if identifier else [],
            "unmatched": [identifier] if identifier and not matched else []}
