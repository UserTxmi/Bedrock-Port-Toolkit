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

from .faced_cube import FACES as CUBE_FACES, TEXTURE_DIR as CUBE_FACE_TEXTURE_DIR
from . import half_piece
from .block_rules import PILLAR_HORIZONTAL_MODELS
from .consume_fragment import CONSUMPTION_JAVA
from .gametest import GAMETEST_MOD_ID, GAMETEST_ROOT
from .mob_fragment import MOB_ASSETS, MOB_JAVA, mob_layout, mob_paths, paired_mob_digest
from .planner import _identifier
from .reader import InputError, _linked, read_json, safe_path
from .structure_gametest import PLACEMENT_ARENA, PLACEMENT_SOURCE, PLACEMENT_TEST, structure_id
from .template_native import TEMPLATE_RUNTIME, TEMPLATE_TYPE
from .world_composition_native import AGGREGATE_RUNTIME, AGGREGATE_TYPE
from .world_rules import _identifier as _worldgen_identifier


GENERATED = "src/generated/main"
RUNTIME_HELPERS = {
    feature_type: (runtime, f"{GENERATED}/java/{runtime.java_path}")
    for feature_type, runtime in ((AGGREGATE_TYPE, AGGREGATE_RUNTIME), (TEMPLATE_TYPE, TEMPLATE_RUNTIME))
}
_LEDGER = ".bedrock-port-generated.json"
PREVIEW_MARKER = ".bedrock-port-entity-preview"
_MANUAL = ("src/main/java", "src/main/resources")
_GENERATED_ROOTS = (f"{GENERATED}/java", f"{GENERATED}/resources",
                    f"{GAMETEST_ROOT}/java", f"{GAMETEST_ROOT}/resources")
_MOB_PROJECT_PATHS = frozenset(f"{GENERATED}/{path}" for path in MOB_JAVA) | frozenset(
    f"{GENERATED}/resources/{path}" for path in MOB_ASSETS)
_GENERATED_PREFIX = f"{GENERATED}/"
_MAIN_MOD_PATH = f"{GENERATED}/java/bedrockport/generated/GeneratedMod.java"
_MOD_MANIFEST_PATH = f"{GENERATED}/resources/fabric.mod.json"
_REGISTERED_ENTITY = re.compile(
    rb'^        var id = Identifier\.fromNamespaceAndPath\("([a-z0-9_.-]+)", "([a-z0-9_.-]+)"\);$', re.M)
# Keep these reserved paths in sync with generator.py and gametest.py.
_FIXED_OUTPUTS = {
    "build.gradle",
    "settings.gradle",
    f"{GENERATED}/resources/data/minecraft/tags/block/walls.json",
    f"{GENERATED}/java/bedrockport/generated/GeneratedMod.java",
    f"{GENERATED}/{CONSUMPTION_JAVA}",
    *(path for _, path in RUNTIME_HELPERS.values()),
    f"{GENERATED}/java/{half_piece.SOURCE}",
    f"{GENERATED}/resources/fabric.mod.json",
    *_MOB_PROJECT_PATHS,
    f"{GAMETEST_ROOT}/java/bedrockport/gametest/GeneratedGameTests.java",
    f"{GAMETEST_ROOT}/resources/fabric.mod.json",
    f"{GAMETEST_ROOT}/java/{PLACEMENT_SOURCE}",
    f"{GAMETEST_ROOT}/resources/data/{GAMETEST_MOD_ID}/structure/{PLACEMENT_ARENA}.nbt",
}
_ENTRY_OUTPUTS = tuple(map(re.compile, (
    rf"{GENERATED}/resources/assets/([^/]+)/(?:items|blockstates|models/(?:item|block|{PILLAR_HORIZONTAL_MODELS}))/([^/]+)\.json",
    rf"{GENERATED}/resources/assets/([^/]+)/textures/(?:item|block|block/pillar_end)/([^/]+)\.png",
    rf"{GENERATED}/resources/assets/([^/]+)/textures/block/{CUBE_FACE_TEXTURE_DIR}/([^/]+)/"
    rf"(?:{'|'.join(CUBE_FACES)})\.png",
    rf"{GENERATED}/resources/data/([^/]+)/(?:recipe|advancement/recipes|loot_table/blocks)/([^/]+)\.json",
    rf"{GAMETEST_ROOT}/resources/data/{GAMETEST_MOD_ID}/test_instance/"
    r"(?:item|item_equipment|block|block_pillar|block_half_piece|block_slab|block_stairs|block_wall|"
    r"recipe_shaped|recipe_shapeless|recipe_furnace|entity)/([^/]+)/([^/]+)\.json",
)))
_STRUCTURE_NBT_OUTPUT = re.compile(rf"{GENERATED}/resources/data/([^/]+)/structure/(.+)\.nbt")
_STRUCTURE_OUTPUTS = (
    _STRUCTURE_NBT_OUTPUT,
    re.compile(rf"{GAMETEST_ROOT}/resources/data/{GAMETEST_MOD_ID}/test_instance/structure/([^/]+)/(.+)/{PLACEMENT_TEST}\.json"),
)
_WORLDGEN_OUTPUT = re.compile(
    rf"{GENERATED}/resources/data/([^/]+)/(?:worldgen/(?:biome|feature|placed_feature)|fabric/biome_modifier)/(.+)\.json")
_NESTED_FILE_OUTPUTS = (_STRUCTURE_NBT_OUTPUT, _WORLDGEN_OUTPUT)
_LANGUAGE_OUTPUT = re.compile(rf"{GENERATED}/resources/assets/([^/]+)/lang/[a-z]{{2,3}}_[a-z]{{2}}\.json")


def worldgen_id(identifier):
    """Validate authored worldgen registry IDs for both rendering and ownership."""
    message = f"invalid generated worldgen identifier: {identifier!r}"
    try:
        # Generated worldgen registries reserve the vanilla namespace.
        _worldgen_identifier(identifier, message, placed=True)
        namespace, name = identifier.split(":", 1)
        if len(name.rsplit("/", 1)[-1] + ".json") <= 255:
            return namespace, name
    except ValueError:
        pass
    raise InputError(message)


def _pair_digest(path):
    return paired_mob_digest(path.removeprefix(_GENERATED_PREFIX)) if path.startswith(_GENERATED_PREFIX) else None


def _managed(path):
    if path in _FIXED_OUTPUTS or _pair_digest(path):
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
    match = _WORLDGEN_OUTPUT.fullmatch(path)
    if match:
        try:
            worldgen_id(f"{match[1]}:{match[2]}")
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


def reject_preview_output(root):
    """Reject writes at or below a preview; its marker grants no file ownership."""
    for directory in (root, *root.parents):
        marker = directory / PREVIEW_MARKER
        if _stat(marker, str(marker), directory=False):
            raise InputError("output must not target an entity preview project or its subdirectories")


def _check(root, relative, *, directory=False):
    current = root
    parts = relative.split("/")
    for index, part in enumerate(parts, 1):
        current /= part
        if not _stat(current, "/".join(parts[:index]), directory=directory or index < len(parts)):
            return False
    return True


def _parents(path):
    parts = path.split("/")
    return ("/".join(parts[:index]) for index in range(1, len(parts)))


def _validate_paths(paths, changing=()):
    names = {}
    for path in sorted(paths):
        safe_path(path)
        if not _managed(path) or any(len(part) > 255 for part in path.split("/")):
            raise InputError(f"unsafe generated path: {path!r}")
        parts = path.split("/")
        for index in range(1, len(parts) + 1):
            prefix = "/".join(parts[:index])
            shape = prefix, index == len(parts)
            previous = names.setdefault(prefix.casefold(), shape)
            if previous != shape and (previous[0] != prefix or prefix not in changing):
                raise InputError(f"conflicting generated path: {path!r}")


def _verify_registered_pair(paths, contents):
    """Bind a pair's allowlisted paths to real, linked registry and loader declarations."""
    grouped = {}
    for path in paths:
        if digest := _pair_digest(path):
            grouped.setdefault(digest, set()).add(path.removeprefix(_GENERATED_PREFIX))
    if not grouped:
        return
    reason = "invalid generated mob pair ownership"
    if len(grouped) != 2 or set(paths) & _MOB_PROJECT_PATHS:
        raise InputError(reason)
    mounts = {}
    for digest, relative_paths in grouped.items():
        registrars = [path for path in relative_paths if path.endswith("/PreviewMod.java")]
        if len(registrars) != 1:
            raise InputError(reason)
        registrar_bytes = contents(_GENERATED_PREFIX + registrars[0])
        matches = _REGISTERED_ENTITY.findall(registrar_bytes or b"")
        if len(matches) != 1:
            raise InputError(reason)
        names = tuple(part.decode("ascii") for part in matches[0])
        original_id = ":".join(names)
        if not _identifier(original_id) or names[0] == "minecraft":
            raise InputError(reason)
        package, namespace = mob_layout(original_id, paired=True)
        required, allowed = mob_paths(original_id, paired=True)
        if (not package.endswith(f".e{digest}") or not required <= relative_paths <= allowed
                or registrar_bytes.count(b"Registry.register(BuiltInRegistries.ENTITY_TYPE, id,") != 1
                or not registrar_bytes.startswith(f"package {package};\n".encode())
                or registrar_bytes.splitlines().count(f'    static final String MOD = "{namespace}";'.encode()) != 1
                or original_id.casefold() in mounts):
            raise InputError(reason)
        mounts[original_id.casefold()] = package
    packages = [mounts[key] for key in sorted(mounts)]
    initializer = contents(_MAIN_MOD_PATH) or b""
    manifest = read_json(contents(_MOD_MANIFEST_PATH) or b"{}")
    if ([line for line in initializer.splitlines() if b"PreviewMod" in line] !=
            [f"        new {package}.PreviewMod().onInitialize();".encode() for package in packages]
            or not isinstance(manifest, dict) or manifest.get("id") != "bedrock_port_generated"
            or manifest.get("entrypoints") != {"main": ["bedrockport.generated.GeneratedMod"],
                                                "client": [f"{package}.PreviewClient" for package in packages]}):
        raise InputError(reason)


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

        def registered_bytes(path):
            if path not in files or not _check(root, path):
                return None
            data = (root / path).read_bytes()
            if _digest(data) != files[path]:
                raise InputError(f"changed generated registration file: {path!r}")
            return data

        _verify_registered_pair(files, registered_bytes)
        return files
    except InputError as exc:
        raise InputError("invalid generated ownership manifest") from exc


def _check_generated_tree(root, relative, owned, directories):
    if not _check(root, relative, directory=True):
        return
    directories.add(relative)
    # Inspect actual names as well as expected names, since case-insensitive
    # hosts can otherwise treat an unowned alias as a managed file.
    for child in sorted((root / relative).iterdir()):
        path = child.relative_to(root).as_posix()
        info = child.lstat()
        if not _linked(info) and stat.S_ISDIR(info.st_mode):
            _check_generated_tree(root, path, owned, directories)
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


def _check_manual_collision(root, directory, relative, kind, *, allow_exact=None):
    """Check corresponding source-set paths using actual names on every host."""
    parts = relative.split("/")

    def visit(directory, index):
        if not _check(root, directory, directory=True):
            return
        name = parts[index].casefold()
        for child in sorted((root / directory).iterdir()):
            if child.name.casefold() != name:
                continue
            path = child.relative_to(root).as_posix()
            if index == len(parts) - 1:
                if path == allow_exact:
                    continue
                raise InputError(f"conflicting generated {kind}: {path!r}")
            visit(path, index + 1)

    visit(directory, 0)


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
    reject_preview_output(root)

    reserved = {"build.gradle", "settings.gradle", _LEDGER}
    if root.is_dir():
        for child in sorted(root.iterdir()):
            if child.name not in reserved and child.name.casefold() in reserved:
                raise InputError(f"unowned output file: {child.name!r}")
    old = _read_ledger(root)
    hashes = {path: _digest(data) for path, data in sorted(files.items())}
    # A file with a nested registry ID may become a parent directory or vice versa.
    # Validate each generation separately and allow only exact-name shape changes.
    _validate_paths(hashes)
    _verify_registered_pair(hashes, files.get)
    expand = {parent for path in hashes for parent in _parents(path)
              if parent in old and any(pattern.fullmatch(parent) for pattern in _NESTED_FILE_OUTPUTS)}
    collapse = {parent for path in old for parent in _parents(path)
                if parent in hashes and any(pattern.fullmatch(parent) for pattern in _NESTED_FILE_OUTPUTS)}
    _validate_paths(old.keys() | hashes.keys(), expand | collapse)
    for directory in (*_MANUAL, *_GENERATED_ROOTS):
        _check(root, directory, directory=True)
    if f"{GENERATED}/{CONSUMPTION_JAVA}" in files:
        _check_manual_collision(root, _MANUAL[0], CONSUMPTION_JAVA.removeprefix("java/"), "helper")
    if f"{GENERATED}/java/{half_piece.SOURCE}" in files:
        _check_manual_collision(root, _MANUAL[0], half_piece.SOURCE, "helper")
    for runtime, path in RUNTIME_HELPERS.values():
        if path in files:
            _check_manual_collision(root, _MANUAL[0], runtime.java_path, "helper")
    for path in sorted(path for path in old.keys() | hashes.keys()
                       if path in _MOB_PROJECT_PATHS or _pair_digest(path)):
        _check_manual_collision(root, "", path, "mob path", allow_exact=path)
        if path in hashes:
            # Include case aliases at every ancestor, including the manual source-set roots.
            relative = path.removeprefix(f"{GENERATED}/")
            _check_manual_collision(root, "", f"src/main/{relative}", "mob path")
    resource_prefix = f"{GENERATED}/resources/"
    for path in hashes:
        if path.startswith(resource_prefix):
            _check_manual_collision(root, _MANUAL[1], path.removeprefix(resource_prefix), "resource")
    directories = set()
    for directory in _GENERATED_ROOTS:
        _check_generated_tree(root, directory, old, directories)
    present = set()
    collapse_present = set()
    for path in sorted(old.keys() | files.keys()):
        if path in collapse:
            if _check(root, path, directory=True):
                collapse_present.add(path)
        elif path not in old and expand.intersection(_parents(path)):
            # The ancestor is checked as an old file, not as a directory.
            continue
        elif _check(root, path):
            if path not in old:
                raise InputError(f"unowned output file: {path!r}")
            if _digest((root / path).read_bytes()) != old[path]:
                raise InputError(f"generated file changed: {path!r}")
            present.add(path)

    blocking_files = expand & present
    supported_dirs = set()
    for path in present:
        parents = set(_parents(path))
        if parents & collapse_present:
            blocking_files.add(path)
            supported_dirs.update(parents)
    blocking_dirs = collapse_present | {path for path in directories if collapse_present.intersection(_parents(path))}
    for path in sorted(blocking_dirs - supported_dirs):
        # Never infer ownership of an empty directory from a missing ledger file.
        raise InputError(f"unsafe output path: {path!r}")

    for path in sorted(blocking_files):
        (root / path).unlink()
    for path in sorted(blocking_dirs, reverse=True):
        (root / path).rmdir()
    for directory in _MANUAL:
        (root / directory).mkdir(parents=True, exist_ok=True)
    for path, digest in hashes.items():
        if path not in present or digest != old[path]:
            _replace(root / path, files[path])
    for path in sorted(present - files.keys() - blocking_files):
        (root / path).unlink()
    if hashes != old:
        _replace(root / _LEDGER, (json.dumps({"files": hashes}, indent=2, sort_keys=True) + "\n").encode())
