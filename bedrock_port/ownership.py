"""Preflight and update only the toolkit's generated project files."""
from hashlib import sha256
import json
from pathlib import Path
import re
import stat
from tempfile import NamedTemporaryFile

from .gametest import GAMETEST_ROOT
from .reader import InputError, _linked, read_json, safe_path


GENERATED = "src/generated/main"
_LEDGER = ".bedrock-port-generated.json"
_MANUAL = ("src/main/java", "src/main/resources")
_GENERATED_ROOTS = (f"{GENERATED}/java", f"{GENERATED}/resources",
                    f"{GAMETEST_ROOT}/java", f"{GAMETEST_ROOT}/resources")


def _managed(path):
    return path in {"build.gradle", "settings.gradle"} or any(
        path.startswith(root + "/") for root in _GENERATED_ROOTS)


def _digest(data):
    return sha256(data).hexdigest()


def _stat(path, label, *, directory):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if _linked(info) or not expected(info.st_mode) or (not directory and info.st_nlink != 1):
        raise InputError(f"unsafe output path: {label!r}")
    return True


def _check(root, relative, *, directory=False):
    current = root
    parts = relative.split("/")
    for index, part in enumerate(parts, 1):
        current /= part
        if not _stat(current, "/".join(parts[:index]), directory=directory or index < len(parts)):
            return False
    return True


def _validate_paths(paths):
    names = {}
    for path in sorted(paths):
        safe_path(path)
        if not _managed(path) or any(len(part) > 255 for part in path.split("/")):
            raise InputError(f"unsafe generated path: {path!r}")
        parts = path.split("/")
        for index in range(1, len(parts) + 1):
            prefix = "/".join(parts[:index])
            shape = prefix, index == len(parts)
            if names.setdefault(prefix.casefold(), shape) != shape:
                raise InputError(f"conflicting generated path: {path!r}")


def _read_ledger(root):
    if not _check(root, _LEDGER):
        return {}
    try:
        ledger = read_json((root / _LEDGER).read_bytes())
        if not isinstance(ledger, dict) or set(ledger) != {"files"}:
            raise InputError("expected an ownership manifest")
        files = ledger["files"]
        if not isinstance(files, dict) or not all(isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest)
                                                 for digest in files.values()):
            raise InputError("invalid generated fingerprints")
        _validate_paths(files)
        return files
    except InputError as exc:
        raise InputError("invalid generated ownership manifest") from exc


def _check_generated_tree(root, relative, owned):
    if not _check(root, relative, directory=True):
        return
    # Inspect actual names as well as expected names, since case-insensitive
    # hosts can otherwise treat an unowned alias as a managed file.
    for child in sorted((root / relative).iterdir()):
        path = child.relative_to(root).as_posix()
        info = child.lstat()
        if not _linked(info) and stat.S_ISDIR(info.st_mode):
            _check_generated_tree(root, path, owned)
        else:
            _check(root, path)
            if path not in owned:
                raise InputError(f"unowned output file: {path!r}")


def _replace(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        scratch = Path(stream.name)
        try:
            stream.write(data)
            stream.close()
            scratch.replace(path)
        finally:
            stream.close()
            scratch.unlink(missing_ok=True)


def write_project(source, output, files):
    """Write a project after checking all known paths, ownership and fingerprints."""
    output = Path(output)
    if ".." in output.parts or (output.anchor and not output.is_absolute()):
        raise InputError(f"unsafe output path: {str(output)!r}")
    root = output.absolute()
    for directory in (*reversed(root.parents), root):
        _stat(directory, str(directory), directory=True)
    source, destination = Path(source).resolve(), root.resolve()
    if source.is_relative_to(destination) or destination.is_relative_to(source):
        raise InputError("input and output must not overlap")

    reserved = {"build.gradle", "settings.gradle", _LEDGER}
    if root.is_dir():
        for child in sorted(root.iterdir()):
            if child.name not in reserved and child.name.casefold() in reserved:
                raise InputError(f"unowned output file: {child.name!r}")
    old = _read_ledger(root)
    hashes = {path: _digest(data) for path, data in sorted(files.items())}
    _validate_paths(old.keys() | hashes.keys())
    for directory in (*_MANUAL, *_GENERATED_ROOTS):
        _check(root, directory, directory=True)
    for directory in _GENERATED_ROOTS:
        _check_generated_tree(root, directory, old)
    present = set()
    for path in sorted(old.keys() | files.keys()):
        if _check(root, path):
            if path not in old:
                raise InputError(f"unowned output file: {path!r}")
            if _digest((root / path).read_bytes()) != old[path]:
                raise InputError(f"generated file changed: {path!r}")
            present.add(path)

    for directory in _MANUAL:
        (root / directory).mkdir(parents=True, exist_ok=True)
    for path, digest in hashes.items():
        if path not in present or digest != old[path]:
            _replace(root / path, files[path])
    for path in sorted(present - files.keys()):
        (root / path).unlink()
    if hashes != old:
        _replace(root / _LEDGER, (json.dumps({"files": hashes}, indent=2, sort_keys=True) + "\n").encode())
