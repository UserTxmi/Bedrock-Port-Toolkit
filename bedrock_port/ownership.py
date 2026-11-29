"""Preflight and update only the toolkit's generated project files.

The manifest and its hashes do not authenticate ownership. Its claims are
limited to reserved generator output shapes; files in src/main are never
eligible for replacement or deletion.
"""
from hashlib import sha256
import json
from pathlib import Path
import re
import stat
from tempfile import NamedTemporaryFile

from .block_rules import PILLAR_HORIZONTAL_MODELS
from .gametest import GAMETEST_MOD_ID, GAMETEST_ROOT
from .planner import _identifier
from .reader import InputError, _linked, read_json, safe_path
from .structure_gametest import PLACEMENT_ARENA, PLACEMENT_SOURCE, PLACEMENT_TEST, structure_id


GENERATED = "src/generated/main"
_LEDGER = ".bedrock-port-generated.json"
_MANUAL = ("src/main/java", "src/main/resources")
_GENERATED_ROOTS = (f"{GENERATED}/java", f"{GENERATED}/resources",
                    f"{GAMETEST_ROOT}/java", f"{GAMETEST_ROOT}/resources")

# Keep these reserved paths in sync with generator.py and gametest.py.
_FIXED_OUTPUTS = {
    "build.gradle",
    "settings.gradle",
    f"{GENERATED}/resources/data/minecraft/tags/block/walls.json",
    f"{GENERATED}/java/bedrockport/generated/GeneratedMod.java",
    f"{GENERATED}/resources/fabric.mod.json",
    f"{GAMETEST_ROOT}/java/bedrockport/gametest/GeneratedGameTests.java",
    f"{GAMETEST_ROOT}/resources/fabric.mod.json",
    f"{GAMETEST_ROOT}/java/{PLACEMENT_SOURCE}",
    f"{GAMETEST_ROOT}/resources/data/{GAMETEST_MOD_ID}/structure/{PLACEMENT_ARENA}.nbt",
}
_ENTRY_OUTPUTS = tuple(map(re.compile, (
    rf"{GENERATED}/resources/assets/([^/]+)/(?:items|blockstates|models/(?:item|block|{PILLAR_HORIZONTAL_MODELS}))/([^/]+)\.json",
    rf"{GENERATED}/resources/assets/([^/]+)/textures/(?:item|block|block/pillar_end)/([^/]+)\.png",
    rf"{GENERATED}/resources/data/([^/]+)/(?:recipe|loot_table/blocks)/([^/]+)\.json",
    rf"{GAMETEST_ROOT}/resources/data/{GAMETEST_MOD_ID}/test_instance/"
    r"(?:item|item_equipment|block|block_pillar|block_slab|block_stairs|block_wall|"
    r"recipe_shaped|recipe_shapeless|recipe_furnace)/([^/]+)/([^/]+)\.json",
)))
_STRUCTURE_OUTPUTS = tuple(map(re.compile, (
    rf"{GENERATED}/resources/data/([^/]+)/structure/(.+)\.nbt",
    rf"{GAMETEST_ROOT}/resources/data/{GAMETEST_MOD_ID}/test_instance/structure/([^/]+)/(.+)/{PLACEMENT_TEST}\.json",
)))
_LANGUAGE_OUTPUT = re.compile(rf"{GENERATED}/resources/assets/([^/]+)/lang/[a-z]{{2,3}}_[a-z]{{2}}\.json")


def _managed(path):
    if path in _FIXED_OUTPUTS:
        return True
    for pattern in _ENTRY_OUTPUTS:
        match = pattern.fullmatch(path)
        if match:
            namespace, name = match.groups()
            return namespace != "minecraft" and _identifier(f"{namespace}:{name}")
    for pattern in _STRUCTURE_OUTPUTS:
        match = pattern.fullmatch(path)
        if match:
            try:
                structure_id(f"{match[1]}:{match[2]}")
            except InputError:
                return False
            return True
    match = _LANGUAGE_OUTPUT.fullmatch(path)
    return match is not None and match[1] != "minecraft" and _identifier(f"{match[1]}:_")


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
