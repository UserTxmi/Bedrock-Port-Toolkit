"""Read bounded local Bedrock inputs into isolated manifest roots; never extract."""
from dataclasses import dataclass
import io
import json
import os
from pathlib import Path
import re
import stat
from uuid import UUID
import zipfile
import zlib


class InputError(ValueError):
    """Invalid or unsupported input data."""


_MEMBER_LIMIT = 16 * 1024 * 1024
_TOTAL_LIMIT = 128 * 1024 * 1024
_ENTRY_LIMIT = 65_536
_DEVICE = re.compile(r"(?:con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])", re.IGNORECASE)


def safe_path(path):
    parts = path.split("/")
    if (len(path) > 512 or len(parts) > 32 or any(
        not part or part in {".", ".."} or part.endswith((".", " "))
        or _DEVICE.fullmatch(part.partition(".")[0].rstrip())
        or any(c in '\\:<>"|?*' or ord(c) < 32 or ord(c) == 127 for c in part)
        for part in parts
    )):
        raise InputError(f"unsafe path: {path!r}")
    return path


def read_json(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise InputError(f"duplicate JSON key: {key}")
            result[key] = value
        return result

    def constant(value):
        raise InputError(f"invalid JSON constant: {value}")

    try:
        return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=pairs, parse_constant=constant)
    except (ValueError, RecursionError) as exc:
        raise InputError(f"invalid JSON: {exc}") from exc


class _Budget:
    def __init__(self):
        self.entries = self.size = 0

    def claim(self, path, size=0):
        self.entries += 1
        self.size += size
        if self.entries > _ENTRY_LIMIT:
            raise InputError(f"input exceeds {_ENTRY_LIMIT} entries (including directories and nested archives)")
        if size > _MEMBER_LIMIT:
            raise InputError(f"input member exceeds 16 MiB: {path!r}")
        if self.size > _TOTAL_LIMIT:
            raise InputError("input exceeds 128 MiB total")


def _record(seen, path, directory):
    # Detect aliases even for implicit parents in ZIP files.
    prefix = ""
    for part in path.split("/"):
        prefix = f"{prefix}/{part}" if prefix else part
        key = prefix.casefold()
        old = seen.get(key)
        leaf = prefix == path
        is_dir = not leaf or directory
        if old is not None and (old[:2] != (prefix, is_dir) or (leaf and old[2])):
            raise InputError(f"conflicting input path: {path!r}")
        seen[key] = (prefix, is_dir, leaf or (old is not None and old[2]))


def _bounded_read(stream, path, size):
    raw = stream.read(size + 1)
    if len(raw) != size:
        raise InputError(f"input member size mismatch: {path!r}")
    return raw


def _linked(info):
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _directory(root, budget):
    files, seen = {}, {}

    def visit(directory, prefix):
        with os.scandir(directory) as children:
            for child in children:
                path = safe_path(prefix + child.name)
                info = child.stat(follow_symlinks=False)
                folder = stat.S_ISDIR(info.st_mode)
                if _linked(info) or not (folder or stat.S_ISREG(info.st_mode)):
                    raise InputError(f"non-regular input member: {path!r}")
                _record(seen, path, folder)
                budget.claim(path, 0 if folder else info.st_size)
                if folder:
                    visit(child.path, path + "/")
                else:
                    with open(child.path, "rb") as stream:
                        files[path] = _bounded_read(stream, path, info.st_size)

    visit(root, "")
    return files


def _archive(stream, budget):
    files, seen = {}, {}
    try:
        with zipfile.ZipFile(stream) as archive:
            for member in archive.infolist():
                path = safe_path(member.orig_filename.removesuffix("/"))
                folder = member.is_dir()
                mode = stat.S_IFMT(member.external_attr >> 16)
                if mode not in (0, stat.S_IFDIR if folder else stat.S_IFREG):
                    raise InputError(f"non-regular input member: {path!r}")
                if member.flag_bits & 1 or member.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    raise InputError(f"unsupported ZIP member: {path!r}")
                _record(seen, path, folder)
                budget.claim(path, member.file_size)
                if not folder:
                    with archive.open(member) as data:
                        files[path] = _bounded_read(data, path, member.file_size)
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError, zlib.error) as exc:
        raise InputError(f"invalid ZIP archive: {exc}") from exc
    return files


@dataclass(frozen=True)
class Pack:
    source: str
    uuid: str
    name: str
    kind: str
    version: tuple[int, int, int]
    dependencies: tuple[tuple[str, tuple[int, int, int]], ...]
    issues: tuple[str, ...]
    files: dict[str, bytes]


def _uuid(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", value
    ):
        raise InputError("invalid manifest UUID")
    return str(UUID(value))


def _version(value):
    if (not isinstance(value, list) or len(value) != 3
            or not all(type(part) is int and 0 <= part <= 2**31 - 1 for part in value)):
        raise InputError("invalid manifest version")
    return tuple(value)


def _manifest(files, source):
    doc = read_json(files["manifest.json"])
    if not isinstance(doc, dict) or type(doc.get("format_version")) is not int or doc["format_version"] != 2:
        raise InputError("expected a version 2 manifest")
    header, modules = doc.get("header"), doc.get("modules")
    if not isinstance(header, dict) or not isinstance(header.get("name"), str) or not header["name"].strip():
        raise InputError("invalid manifest header")
    if not isinstance(modules, list) or not modules or not all(
        isinstance(module, dict) and isinstance(module.get("type"), str) for module in modules
    ):
        raise InputError("invalid manifest modules")
    kinds = {module["type"] for module in modules}
    primary = kinds & {"data", "resources"}
    if len(primary) > 1:
        raise InputError("manifest mixes data and resource modules")
    kind = next(iter(primary), "unsupported")
    issues = [f"unsupported manifest module: {module}" for module in sorted(kinds - primary)]
    dependencies = doc.get("dependencies", [])
    if not isinstance(dependencies, list):
        raise InputError("invalid manifest dependencies")
    links = {}
    for dependency in dependencies:
        if not isinstance(dependency, dict):
            raise InputError("invalid manifest dependency")
        if set(dependency) == {"uuid", "version"}:
            uuid = _uuid(dependency["uuid"])
            if uuid in links:
                raise InputError(f"duplicate manifest dependency: {uuid}")
            links[uuid] = _version(dependency["version"])
        elif set(dependency) == {"module_name", "version"} and isinstance(dependency["module_name"], str):
            issues.append(f"unsupported module dependency: {dependency['module_name']}")
        else:
            raise InputError("invalid manifest dependency")
    return Pack(source, _uuid(header.get("uuid")), header["name"], kind,
                _version(header.get("version")), tuple(sorted(links.items())), tuple(issues), files)


def _packs(files, container):
    roots = {}
    for path in sorted(files):
        parent, _, name = path.rpartition("/")
        if name == "manifest.json":
            roots[tuple(parent.split("/")) if parent else ()] = {}
    for path, raw in files.items():
        parts = path.split("/")
        for length in range(len(parts) - 1, -1, -1):
            root = tuple(parts[:length])
            if root in roots:
                roots[root]["/".join(parts[length:])] = raw
                break
    for root, members in roots.items():
        source = (container + "/".join(root)) or "."
        try:
            yield _manifest(members, source)
        except InputError as exc:
            raise InputError(f"{source}: {exc}") from exc


def read_addon(path: str | Path) -> tuple[Pack, ...]:
    """Read a directory or ZIP add-on, sharing one input budget with nested .mcpacks."""
    path = Path(path)
    budget = _Budget()
    info = path.lstat()
    if _linked(info):
        raise InputError("input must not be a link")
    if stat.S_ISDIR(info.st_mode):
        files = _directory(path, budget)
    elif stat.S_ISREG(info.st_mode):
        if info.st_size > _TOTAL_LIMIT:
            raise InputError("archive exceeds 128 MiB")
        with path.open("rb") as stream:
            files = _archive(stream, budget)
    else:
        raise InputError("input must be a directory or ZIP archive")
    packs = list(_packs(files, ""))
    for name, raw in sorted(files.items()):
        if name.lower().endswith(".mcpack"):
            nested = _archive(io.BytesIO(raw), budget)
            if any(member.lower().endswith(".mcpack") for member in nested):
                raise InputError(f"nested .mcpack depth exceeds one: {name!r}")
            members = list(_packs(nested, name + "!"))
            if not members:
                raise InputError(f"no manifest.json found in {name!r}")
            packs.extend(members)
    if not packs:
        raise InputError("no manifest.json found")
    seen = set()
    for pack in packs:
        if pack.uuid in seen:
            raise InputError(f"duplicate pack UUID: {pack.uuid}")
        seen.add(pack.uuid)
    return tuple(sorted(packs, key=lambda pack: pack.source))
