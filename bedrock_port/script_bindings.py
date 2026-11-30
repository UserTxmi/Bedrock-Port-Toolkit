"""Index custom component bindings using validated Bedrock definition JSON."""
from bisect import bisect_right
import json
import re

from .json_comments import mask_line_comments
from .planner import _identifier
from .reader import InputError, read_definition_json

_ROOTS = {"items": "minecraft:item", "blocks": "minecraft:block", "entities": "minecraft:entity"}
_LEGACY = "minecraft:custom_components"
_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|[\[\]{},:]|[^\s\[\]{},:"]+')
_LINES = re.compile(r'\r\n|\n|\r')


def diagnostic(code, path, remediation, *, line=None, column=None, **details):
    return dict(code=code, path=path, line=line, column=column, remediation=remediation, **details)


def _locations(raw, pointers, comments):
    """Locate exact JSON keys/indexes after syntax and duplicate-key validation."""
    text = raw.decode("utf-8-sig")
    if comments:
        text = mask_line_comments(text)
    starts = [0, *(m.end() for m in _LINES.finditer(text))]
    found, stack = {}, []
    for match in _TOKEN.finditer(text):
        token = match[0]
        if token in ("}", "]"):
            stack.pop()
            continue
        if token in (",", ":"):
            continue
        if not stack:
            pointer = ()
        else:
            parent, cursor = stack[-1]
            if cursor is None:  # Object key.
                key = json.loads(token)
                stack[-1][1] = key
                pointer = (*parent, key)
            else:
                pointer = (*parent, cursor)
                stack[-1][1] = cursor + 1 if isinstance(cursor, int) else None
        if pointer in pointers and pointer not in found:
            line = bisect_right(starts, match.start())
            found[pointer] = (line, match.start() - starts[line - 1] + 1)
            if len(found) == len(pointers):
                break
        if token in ("{", "["):
            stack.append([pointer, None if token == "{" else 0])
    return found


def _custom_id(value):
    return _identifier(value) and not value.startswith("minecraft:")


def _component_bindings(obj, root):
    pending = [(root, obj)]
    while pending:
        path, value = pending.pop()
        if isinstance(value, list):
            pending.extend(((*path, i), child) for i, child in enumerate(value))
        elif isinstance(value, dict):
            for key, child in value.items():
                pointer = (*path, key)
                if key == _LEGACY:
                    if not isinstance(child, list) or not child:
                        yield pointer, None, "legacy", False
                    else:
                        for i, component in enumerate(child):
                            valid = _custom_id(component)
                            yield (*pointer, i), component if valid else None, "legacy", valid
                    continue
                if _custom_id(key):
                    # A nested namespaced key is evidence to review, not a top-level attachment.
                    form = "direct" if path == root and root[-1] == "components" else "nested"
                    yield pointer, key, form, isinstance(child, dict)
                pending.append((pointer, child))


def index_definitions(pack):
    """Return items/blocks/entities, preserving bindings and malformed definition diagnostics."""
    definitions, diagnostics = [], []
    if pack.kind != "data":
        return definitions, diagnostics
    for path in sorted(pack.files):
        folder, sep, _ = path.lower().partition("/")
        root = _ROOTS.get(folder)
        if not (root and sep and path.lower().endswith(".json")):
            continue
        try:
            doc = read_definition_json(pack, path)
        except InputError as exc:
            cause = exc.__cause__
            diagnostics.append(diagnostic("invalid-definition", path, "Fix the definition JSON before resolving its script dependencies.",
                                          line=getattr(cause, "lineno", None), column=getattr(cause, "colno", None), message=str(exc)))
            continue
        data = doc.get(root) if isinstance(doc, dict) else None
        description = data.get("description") if isinstance(data, dict) else None
        identifier = description.get("identifier") if isinstance(description, dict) else None
        if not _identifier(identifier):
            diagnostics.append(diagnostic("invalid-definition", path, "Provide a valid namespaced definition identifier.", pointer=[root, "description", "identifier"]))
            continue
        fields = ["components"] if root == "minecraft:item" else ["components", "component_groups", "permutations"]
        specs = []
        for field in fields:
            if field in data:
                value = data[field]
                expected = list if field == "permutations" else dict
                if not isinstance(value, expected):
                    specs.append(((root, field), None, "invalid", False))
                else:
                    specs.extend(_component_bindings(value, (root, field)))
        id_pointer = (root, "description", "identifier")
        locations = _locations(pack.files[path], {id_pointer, *(spec[0] for spec in specs)}, folder != "blocks")
        bindings = []
        for pointer, component, form, valid in specs:
            line, column = locations[pointer]
            binding = dict(component=component, path=path, line=line, column=column, pointer=list(pointer), form=form, valid=valid)
            bindings.append(binding)
            if not valid:
                diagnostics.append(diagnostic("invalid-component-binding", path, "Correct the component identifier or binding value.",
                                              line=line, column=column, pointer=list(pointer), component=component))
        bindings.sort(key=lambda row: (row["line"], row["column"]))
        line, column = locations[id_pointer]
        definitions.append(dict(id=identifier, path=path, line=line, column=column, kind=folder, bindings=bindings))
    return definitions, diagnostics
