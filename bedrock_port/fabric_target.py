"""Bounded evidence from conventional Fabric source locations (never a build model)."""
from hashlib import sha256
import os
from pathlib import Path
import re
import stat

from .generator import _json
from .reader import InputError, _linked, read_json, safe_path


_BUILD_FILES = {"build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts"}
_PROPERTIES = re.compile(r"\s*(minecraft_version|loader_version|fabric_version|fabric_api_version|java_version)\s*=\s*([A-Za-z0-9.+_-]+)\s*", re.ASCII)
_PACKAGE = re.compile(r"\bpackage\s+([\w.]+)\s*;")
_COMPLETION = re.compile(r"\b(?:finishUsingItem|afterCompletedUse|onConsume)\b")
_MAX_ENTRIES = 16_384
_MAX_FILE = 1024 * 1024
_MAX_BYTES = 32 * _MAX_FILE


def project_root(path):
    path = Path(path)
    if ".." in path.parts or (path.anchor and not path.is_absolute()):
        raise InputError(f"unsafe Fabric project path: {str(path)!r}")
    root = path.absolute()
    for parent in (*reversed(root.parents), root):
        info = parent.lstat()
        if _linked(info) or not stat.S_ISDIR(info.st_mode):
            raise InputError(f"unsafe Fabric project path: {str(parent)!r}")
    return root.resolve(strict=True)


def _file_identity(info):
    return info.st_dev, info.st_ino, info.st_mode, info.st_nlink, info.st_size


def _write_times(info):
    return info.st_mtime_ns, info.st_ctime_ns


# Comparison has no need to read Gradle inputs or inspect unrelated source trees.
_COMPARE_EXCLUDED = {"build", "out", "target", "cache", "caches", "node_modules", "vendor",
                     "private", "secret", "secrets", "credentials", "keys"}
_COMPARE_SOURCES = {"java", "resources"}
_COMPARISON_PRODUCTION = ("src/main", "src/client", "src/generated/main")


def _comparison_source(parts):
    return 3 if parts[1:2] == ["generated"] else 2


def _comparison_scope(parts):
    if any(part.startswith(".") or part in _COMPARE_EXCLUDED for part in parts):
        return False
    if len(parts) == 1:
        return parts[0] in {"src", "fabric.mod.json"}
    source = _comparison_source(parts)
    if source == 2 and parts[1] == "test":
        return False
    if len(parts) <= source:
        return len(parts) < 3 or parts[2] == "main"
    if parts[source] not in _COMPARE_SOURCES:
        return False
    return (parts[source] == "java" or len(parts) == source + 1
            or parts[source + 1] in {"assets", "data", "fabric.mod.json"})


def _scan_target(root, *, comparison=False):
    entries = {}
    files = {}
    roots = set()
    total = 0
    count = 0

    def read(path, relative, info):
        nonlocal total
        if info.st_nlink != 1:
            raise InputError(f"unsafe Fabric project path: {relative!r}")
        if info.st_size > _MAX_FILE:
            raise InputError(f"Fabric project scan file exceeds 1 MiB: {relative!r}")
        if total + info.st_size > _MAX_BYTES:
            raise InputError("Fabric project scan exceeds 32 MiB")
        with path.open("rb") as stream:
            initial = os.fstat(stream.fileno())
            if _linked(initial) or _file_identity(initial) != _file_identity(info):
                raise InputError(f"Fabric project changed during scan: {relative!r}")
            raw = stream.read(info.st_size + 1)
            end = os.fstat(stream.fileno())
            final = path.lstat()
            # Windows path and handle stats can expose different timestamp precision
            # or ctime/creation-time semantics. Compare each view to itself and
            # exclude atime, which the read may legitimately update.
            if (len(raw) != info.st_size or _linked(end) or _linked(final)
                    or _file_identity(end) != _file_identity(initial)
                    or _file_identity(final) != _file_identity(info)
                    or _write_times(end) != _write_times(initial)
                    or _write_times(final) != _write_times(info)):
                raise InputError(f"Fabric project changed during scan: {relative!r}")
        total += len(raw)
        files[relative] = raw

    def scan(directory):
        nonlocal count
        with os.scandir(directory) as children:
            for child in children:
                count += 1
                if count > _MAX_ENTRIES:
                    raise InputError("Fabric project scan exceeds 16384 entries")
                name = child.name.casefold()
                if directory == root and name not in (_BUILD_FILES | {"src", "gradle.properties", "fabric.mod.json"}):
                    continue
                path = Path(child.path)
                relative_path = path.relative_to(root)
                if comparison:
                    parts = [part.casefold() for part in relative_path.parts]
                    if not _comparison_scope(parts):
                        continue
                relative = safe_path(relative_path.as_posix())
                # DirEntry.stat does not populate the link count on Windows.
                info = path.lstat()
                folder = stat.S_ISDIR(info.st_mode)
                if _linked(info) or not (folder or stat.S_ISREG(info.st_mode)):
                    raise InputError(f"unsafe Fabric project path: {relative!r}")
                if comparison and not folder and info.st_nlink != 1:
                    raise InputError(f"unsafe Fabric project path: {relative!r}")
                entries[relative] = folder
                if comparison:
                    source = _comparison_source(parts)
                    if folder and len(parts) == source + 1 and name in _COMPARE_SOURCES:
                        roots.add(relative)
                    if folder and ((len(parts) <= source) or name != "fabric.mod.json"):
                        scan(path)
                    elif not folder and (parts == ["fabric.mod.json"] or (
                        len(parts) > source + 1 and (
                            parts[source] == "java" and name.endswith(".java")
                            or parts[source:] == ["resources", "fabric.mod.json"]
                        )
                    )):
                        read(path, relative, info)
                elif folder:
                    if directory == root and name != "src":
                        continue
                    if name in {"java", "resources"}:
                        roots.add(relative)
                    scan(path)
                elif directory == root or name.endswith(".java") or name == "fabric.mod.json":
                    read(path, relative, info)

    scan(root)
    return entries, files, roots


def _manifest(path, raw):
    document = read_json(raw)
    if not isinstance(document, dict) or not isinstance(document.get("id"), str):
        raise InputError(f"invalid Fabric mod metadata: {path!r}")
    return document


def scan_comparison(host_path):
    entries, files, roots = _scan_target(project_root(host_path), comparison=True)
    manifests = sorted(path for path in files if path.rsplit("/", 1)[-1].casefold() == "fabric.mod.json")
    if not manifests:
        raise InputError("expected a Fabric project with fabric.mod.json at the root or under src")
    for path in manifests:
        _manifest(path, files.pop(path))
    return entries, files, sorted(roots), manifests


def inspect_target(root, item, package, destinations):
    entries, files, roots = _scan_target(root)
    parts_by_destination = [destination.split("/") for destination in destinations]
    manifests = []
    properties = {}
    literals, markers = [], []
    conflicts = []
    for path, folder in sorted(entries.items()):
        parts = path.split("/")
        for destination in parts_by_destination:
            prefix = destination[:len(parts)]
            if [part.casefold() for part in parts] == [part.casefold() for part in prefix] and (
                not folder or len(parts) == len(destination) or parts != prefix
            ):
                conflicts.append({"kind": "destination-path", "path": path})
                break
        if path not in files:
            continue
        if parts[-1].casefold() == "fabric.mod.json":
            document = _manifest(path, files[path])
            manifests.append({"path": path, **{key: document.get(key) for key in (
                "id", "version", "environment", "entrypoints", "depends", "mixins")}})
        elif path == "gradle.properties":
            for line in files[path].decode("utf-8", errors="replace").splitlines():
                if match := _PROPERTIES.fullmatch(line):
                    properties[match[1]] = match[2]
        elif parts[-1].casefold().endswith(".java"):
            java = files[path].decode("utf-8", errors="replace")
            if any(match[1].casefold() == package.casefold() for match in _PACKAGE.finditer(java)):
                conflicts.append({"kind": "java-package", "path": path})
            if f'"{item}"' in java:
                literals.append(path)
            if _COMPLETION.search(java):
                markers.append(path)

    if not manifests:
        raise InputError("expected a Fabric project with fabric.mod.json at the root or under src")
    snapshot = {path: sha256(files[path]).hexdigest() if path in files else folder
                for path, folder in entries.items()}
    return {
        "build_files": sorted(path for path in files if path.casefold() in _BUILD_FILES),
        "manifests": manifests,
        "gradle_properties": properties,
        "source_roots": sorted(roots),
        "wiring": {"status": "unknown", "item_literals": literals, "completion_markers": markers},
        "snapshot_sha256": sha256(_json(snapshot)).hexdigest(),
        "scan_limits": "Only root build files/properties/metadata and src are inspected. Versions and source roots "
                       "are declarations or conventional paths, not resolved build inputs. Java matches are textual "
                       "leads, not proof of presence or absence of registrations, hooks, or conflicts. "
                       "Gradle, custom source roots, subprojects, dependencies and generated classes are not resolved.",
    }, conflicts
