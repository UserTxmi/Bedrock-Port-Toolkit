"""Stage checked callback Java beside a host, never into it."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from .entity_native import _materialize, _output
from .fabric_target import inspect_target, project_root
from .generator import _json
from .reader import InputError
from .script_callback import export_callback


def _staging_root(input_path, host, output):
    root = _output(input_path, output)
    destination = root.resolve()
    if destination.is_relative_to(host) or host.is_relative_to(destination):
        raise InputError("Fabric project and output must not overlap")
    return root


def integrate_callback(input_path, fabric_project, item, component, source=None, *, output=None):
    host = project_root(fabric_project)
    root = _staging_root(input_path, host, output) if output is not None else None
    # Reuse the public exporter with an isolated scratch directory: never accept Java bytes from the caller.
    with TemporaryDirectory() as scratch:
        callback_root = Path(scratch) / "callback"
        callback = export_callback(input_path, callback_root, item, component, source)
        key = sha256(f"{item}\n{component}".encode()).hexdigest()[:24]
        package = f"bedrockport.integration.callback_{key}"
        java_root = "src/main/java"
        directory = f"{java_root}/{package.replace('.', '/')}"
        classes = ("ConsumptionCallback", "ConsumptionProbeAdapter")
        files = {f"{directory}/{name}.java": f"package {package};\n\n".encode()
                 + (callback_root / f"{name}.java").read_bytes() for name in classes}

    target, conflicts = inspect_target(host, item, package, files)
    report = {
        "status": "conflicts" if conflicts else "ready-for-manual-review",
        "runtime_validation": "not_run",
        "target": target,
        "conflicts": conflicts,
        "callback": callback,
        "module": {"package": package, "classes": list(classes), "suggested_source_root": java_root},
        "owned_files": {path: sha256(raw).hexdigest() for path, raw in files.items()},
        "requirements": {
            "java": 25,
            "minecraft": "26.3",
            "mappings": "Minecraft 26.3 names used by the adapter; verify the host compile namespace.",
            "fabric_loader": "Use a host loader compatible with Minecraft 26.3 (toolkit baseline: 0.20.1).",
            "fabric_api": "not required by this module",
        },
        "hook": {
            "item": item,
            "component": component,
            "method": f"{package}.ConsumptionProbeAdapter.afterCompletedUse(ServerPlayer)",
            "dispatch": "Call exactly once on the authoritative server, after completed use of the selected item, "
                        "with the original consuming player. Do not call on use start, cancellation, or for other items.",
        },
        "steps": [
            "Confirm the host mod, versions, compile namespace, common Java source set and existing entrypoints or mixins.",
            "Review conflicts and wiring leads; find the existing selected item registration or deliberately add it "
            "if absent. Check for another completion hook or effect before wiring; do not register the same ID twice.",
            "Recheck the host before copying only the listed Java files into the reviewed source set without overwriting. "
            "No host file is owned by this manifest; do not copy the manifest into the host.",
            "Wire the adapter through the host's existing server item lifecycle or add a reviewed completion hook. "
            "Validate original item data, resolve the listed behavior gaps, and independently build and test the result.",
        ],
    }
    if root is not None:
        if conflicts:
            raise InputError("Fabric integration has conflicts; run plan-integration for details")
        # Recheck inputs to the write at stage time; the snapshot is advisory for later manual application.
        current_host = project_root(fabric_project)
        if current_host != host or inspect_target(host, item, package, files) != (target, conflicts):
            raise InputError("Fabric project changed during integration planning; retry")
        _staging_root(input_path, host, root)
        _materialize(root, {**files, "integration-plan.json": _json(report)})
    return report
