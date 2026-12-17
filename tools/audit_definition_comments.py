"""Offline lexical evidence, not a JSON parser or a Minecraft support test."""

import argparse
from bisect import bisect_right
from codecs import BOM_UTF8
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import re
from stat import S_ISLNK
from zipfile import BadZipFile, ZipFile


FAMILIES = ("animations", "animation_controllers", "entity")
MAX_BYTES = 16 * 1024 * 1024
_NEWLINE = re.compile(r"\r\n?|\n")


def scan(text):
    """Find JSON-style comment openers outside double-quoted strings."""
    starts = [0, *(match.end() for match in _NEWLINE.finditer(text))]

    def location(index):
        line = bisect_right(starts, index)
        return {"line": line, "column": index - starts[line - 1] + 1}

    comments = []
    diagnostics = []
    i = 0
    while i < len(text):
        if text[i] == '"':
            start = i
            i += 1
            newline_reported = False
            while i < len(text) and text[i] != '"':
                if text[i] == "\\" and i + 1 < len(text) and text[i + 1] not in "\r\n":
                    i += 2
                    continue
                if text[i] in "\r\n" and not newline_reported:
                    diagnostics.append({"code": "newline_in_string", **location(i)})
                    newline_reported = True
                i += 1
            if i == len(text):
                diagnostics.append({"code": "unterminated_string", **location(start)})
            else:
                i += 1
        elif text.startswith("//", i):
            comments.append({"kind": "line", "closed": True, **location(i)})
            end = _NEWLINE.search(text, i + 2)
            i = end.end() if end else len(text)
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            comments.append({"kind": "block", "closed": end != -1, **location(i)})
            if end == -1:
                diagnostics.append({"code": "unterminated_block_comment", **location(i)})
                break
            i = end + 2
        else:
            i += 1
    return comments, sorted(diagnostics, key=lambda item: (item["line"], item["column"]))


def _inspect(path, source):
    with source as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError(f"{path}: exceeds {MAX_BYTES} bytes")
    result = {
        "path": path.as_posix(),
        "family": path.parts[1],
        "bytes": len(raw),
        "sha256": sha256(raw).hexdigest(),
    }
    bom_length = len(BOM_UTF8) if raw.startswith(BOM_UTF8) else 0
    try:
        text = raw[bom_length:].decode("utf-8")
    except UnicodeDecodeError as error:
        result.update(scanned=False, comments=[],
                      diagnostics=[{"code": "invalid_utf8", "byte_offset": bom_length + error.start}])
    else:
        comments, diagnostics = scan(text)
        result.update(scanned=True, comments=comments, diagnostics=diagnostics)
    return result


def _directory(source):
    resource_pack = source / "resource_pack"
    if resource_pack.is_symlink() or not resource_pack.is_dir():
        raise ValueError("directory must be the sample root with a real resource_pack directory")
    present = set()
    files = []
    for family in FAMILIES:
        folder = resource_pack / family
        if folder.is_symlink():
            raise ValueError(f"resource_pack/{family}: symbolic link not accepted")
        if not folder.is_dir():
            continue
        present.add(family)
        for path in sorted(folder.rglob("*")):
            if path.is_symlink():
                raise ValueError(f"{path.relative_to(source)}: symbolic link not accepted")
            if path.is_file() and path.suffix.lower() == ".json":
                files.append(_inspect(path.relative_to(source), path.open("rb")))
    return present, files


def _archive(source):
    with ZipFile(source) as archive:
        groups = {}
        for info in archive.infolist():
            path = PurePosixPath(info.filename)
            parts = path.parts
            for prefix_length in (0, 1):
                tail = parts[prefix_length:]
                if (len(tail) >= 2 and tail[0] == "resource_pack" and tail[1] in FAMILIES
                        and all(part not in ("/", "..") for part in parts)):
                    groups.setdefault(parts[:prefix_length], []).append((PurePosixPath(*tail), info))
                    break
        if len(groups) != 1:
            raise ValueError("ZIP must contain the scoped resource_pack folders under one sample root")
        present = set()
        files = {}
        for path, info in next(iter(groups.values())):
            if S_ISLNK(info.external_attr >> 16):
                raise ValueError(f"{path}: symbolic link not accepted")
            present.add(path.parts[1])
            if len(path.parts) > 2 and not info.is_dir() and path.suffix.lower() == ".json":
                if path in files:
                    raise ValueError(f"{path}: duplicate ZIP path")
                files[path] = _inspect(path, archive.open(info))
        return present, list(files.values())


def audit(source, revision):
    """Return sorted, byte-hashed evidence for the three pinned corpus families."""
    is_directory = source.is_dir()
    present, files = _directory(source) if is_directory else _archive(source)
    files.sort(key=lambda item: item["path"])
    families = {}
    for family in FAMILIES:
        rows = [item for item in files if item["family"] == family]
        families[family] = {
            "present": family in present,
            "files": len(rows),
            "files_scanned": sum(item["scanned"] for item in rows),
            "files_with_line_comments": sum(any(c["kind"] == "line" for c in item["comments"]) for item in rows),
            "files_with_block_comments": sum(any(c["kind"] == "block" for c in item["comments"]) for item in rows),
            "line_comments": sum(c["kind"] == "line" for item in rows for c in item["comments"]),
            "block_comment_openers": sum(c["kind"] == "block" for item in rows for c in item["comments"]),
            "files_with_diagnostics": sum(bool(item["diagnostics"]) for item in rows),
        }
    return {
        "schema_version": 1,
        "evidence": "lexical_only_not_parser_or_runtime_support",
        "revision": revision,
        "source_kind": "directory" if is_directory else "zip",
        "scope": [f"resource_pack/{name}/**/*.json" for name in FAMILIES],
        "families": families,
        "files": files,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Audit lexical JSON-style comments offline, without changing input files.",
        epilog=("Scope: resource_pack/animations, animation_controllers, and entity only. "
                "The revision is a caller-supplied label. Observed comments are evidence of "
                "sample contents, not proof of valid JSON, parser support, or Bedrock runtime behavior. "
                "Missing families are reported separately; ZIPs are read without extracting files."),
    )
    parser.add_argument("source", type=Path, help="unpacked sample root or local sample ZIP")
    parser.add_argument("--revision", required=True, help="corpus tag and/or pinned commit")
    args = parser.parse_args(argv)
    try:
        report = audit(args.source, args.revision)
    except (OSError, RuntimeError, ValueError, BadZipFile) as error:
        parser.error(str(error))
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
