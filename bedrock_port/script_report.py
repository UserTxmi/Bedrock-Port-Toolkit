"""Aggregate static Script API evidence from bounded manifest-root inputs."""
from collections import Counter, defaultdict
from dataclasses import asdict
import re

from .planner import _dependencies
from .reader import InputError, read_addon, read_json, safe_path, _version
from .script_analysis import analyze_pack_scripts
from .script_bindings import diagnostic, index_definitions, _locations
from .script_graph import EffectScope, ScriptModule, analyze_script_graph
from .script_patterns import recognize_script


_MANUAL = "Trace this behavior and implement its native equivalent manually; it is not proven independent."
_SERVER = "@minecraft/server"


def _entry(module, kind):
    path = module.get("entry")
    if (kind not in {"data", "unsupported"} or module.get("language") != "javascript"
            or not isinstance(path, str) or not path.endswith((".js", ".mjs")) or any(c in path for c in "%#")):
        return None
    try:
        return safe_path(path)
    except InputError:
        return None


def _manifest(pack):
    raw = pack.files["manifest.json"]
    doc = read_json(raw)
    entries, declarations, diagnostics = [], {}, []
    rows = [(i, row) for i, row in enumerate(doc["modules"]) if row["type"] == "script"]
    deps = [(i, row) for i, row in enumerate(doc.get("dependencies", [])) if "module_name" in row]
    pointers = {("modules", i) for i, _ in rows} | {("dependencies", i) for i, _ in deps}
    locations = _locations(raw, pointers, False) if pointers else {}
    for i, row in rows:
        entry = _entry(row, pack.kind)
        entries.append(entry)
        if entry is None:
            line, column = locations["modules", i]
            diagnostics.append(diagnostic("invalid-script-entry", "manifest.json",
                                          "Declare a JavaScript entry at a safe exact in-pack .js or .mjs path in a logic pack.",
                                          line=line, column=column, pointer=["modules", i]))
    for i, row in deps:
        name = row["module_name"]
        try:
            version = _version(row.get("version"), f"dependencies[{i}].version")
        except InputError:
            version = None
        if name in declarations or not version:
            declarations[name] = None
            line, column = locations["dependencies", i]
            diagnostics.append(diagnostic("invalid-module-declaration", "manifest.json",
                                          "Declare exactly one explicit SemVer version for the script API module.",
                                          line=line, column=column, pointer=["dependencies", i], module=name))
        else:
            declarations[name] = row["version"]
    return entries, declarations, diagnostics


def _from_span(code, path, remediation, span=None, **details):
    return diagnostic(code, path, remediation, line=span["line"] if span else None,
                      column=span["column"] if span else None, **details)


def _only_imports(script):
    """Prove no local behavior only for empty or exact side-effect import modules."""
    tokens = script.scan.tokens
    i = 0
    for edge in script.modules:
        if (edge.kind != "import" or edge.status != "resolved" or i + 1 >= len(tokens)
                or tokens[i].text != "import" or tokens[i + 1].span != edge.span):
            return False
        i += 2
        if i < len(tokens):
            if tokens[i].text == ";":
                i += 1
            elif tokens[i].span.line == edge.span.line:
                return False
    return script.scan.complete and i == len(tokens)


def _inventory(pack, entries, declarations):
    scripts, modules, patterns = [], [], []
    graph_input = analyze_pack_scripts(pack.files, (entry for entry in entries if entry is not None))
    diagnostics = [_from_span(d.code, d.path, d.message, asdict(d.span) if d.span else None)
                   for d in graph_input.diagnostics]
    visited = {script.path for script in graph_input.scripts}
    loading_blocked = None in entries or any(d.code in {"unsafe-entry", "missing-entry", "invalid-utf8"}
                                            for d in graph_input.diagnostics)
    closure_complete = bool(visited) and None not in entries and not graph_input.diagnostics
    for script in graph_input.scripts:
        path = script.path
        imports, specifiers, blockers = [], [], []
        for edge in script.modules:
            record = asdict(edge)
            if edge.status == "bedrock":
                record["declared_version"] = declarations.get(edge.specifier)
                if record["declared_version"] is None:
                    record["status"] = "undeclared"
                    diagnostics.append(_from_span("undeclared-api-module", path,
                                                  "Declare the exact Script API module and its version in manifest.json.",
                                                  record["span"], module=edge.specifier))
            if edge.specifier is not None and edge.kind != "dynamic-import":
                specifiers.append(edge.specifier)
            if not (record["status"] == "bedrock" or edge.status == "resolved" and edge.target in visited):
                closure_complete = False
                blockers.append(record["status"] if edge.target is None else "unvisited-target")
            if (record["status"] in {"missing", "unsafe", "undeclared", "external", "unsupported"}
                    or edge.target and any(char in edge.target for char in "%#")):
                loading_blocked = True
            imports.append(record)
        diagnostics.extend(_from_span(d.code, path, d.message, asdict(d.span) if d.span else None)
                           for d in script.diagnostics)
        neutral = _only_imports(script)
        match = recognize_script(path, pack.files[path]) if not neutral else {"closed": True, "patterns": [], "diagnostics": []}
        for pending in match["diagnostics"]:
            diagnostics.append(_from_span(pending["code"], path, _MANUAL, pending.get("span"), message=pending["message"]))
        recognized = match["patterns"] if script.scan.complete and declarations.get(_SERVER) else []
        patterns.extend(dict(pattern, path=path, pack_uuid=pack.uuid, pack_source=pack.source) for pattern in recognized)
        if script.diagnostics or not script.scan.complete or not match["closed"]:
            blockers.append("unproven-module")
        if not script.scan.complete or any(edge.status == "dynamic" for edge in script.modules):
            closure_complete = False
        scope = (EffectScope(reads=("entities",), writes=("entities",), reaches=("items",)) if recognized
                 else EffectScope() if neutral else None)
        modules.append(ScriptModule(path, tuple(specifiers), scope, tuple(dict.fromkeys(blockers))))
        scripts.append(dict(path=path, imports=imports, calls=[asdict(x) for x in script.calls],
                            member_accesses=[asdict(x) for x in script.member_accesses], events=[asdict(x) for x in script.events],
                            references=[asdict(x) for x in script.references], complete=script.scan.complete,
                            status="partial" if recognized and blockers else "recognized" if recognized else
                            "no-local-effects" if neutral else "unknown"))
    graph = analyze_script_graph(pack.uuid, entries, modules) if entries else None
    if graph:
        by_path = {script["path"]: script for script in scripts}
        for row in graph["diagnostics"]:
            path = row["source"]
            edge = next((edge for edge in by_path.get(path, {}).get("imports", ())
                         if row["detail"] in {edge["specifier"], edge["target"]}), None)
            row.update(_from_span(row["code"], path or "manifest.json", _MANUAL, edge["span"] if edge else None))
        if any(row["code"] == "import_cycle" for row in graph["diagnostics"]):
            loading_blocked = True
    return scripts, patterns, graph, closure_complete, loading_blocked, diagnostics


def inspect_script_pack(input_path):
    """Read an add-on and report static script evidence without executing it."""
    return analyze_script_packs(read_addon(input_path))


def analyze_script_packs(packs):
    """Analyze the caller’s strict read_addon snapshot; make no runtime claim.

    Each ``patterns`` row carries the recognizer IR plus pack-local provenance
    and an exact item/component selector when the direct binding is unambiguous.
    ``eligible`` means a generation candidate only; ``partial`` has external
    behavior pending; ``blocked`` lacks a safe selector or required local proof.
    Output emitters must validate item semantics, target API compatibility and
    output ownership separately; this report never overrides conversion gates.
    """
    closures, pack_issues = _dependencies(packs)
    records = {}
    definitions = defaultdict(list)
    for pack in packs:
        entries, declarations, diagnostics = _manifest(pack)
        scripts, patterns, graph, closure_complete, loading_blocked, script_diagnostics = _inventory(pack, entries, declarations)
        assets, asset_diagnostics = index_definitions(pack)
        for asset in assets:
            definitions[asset["kind"], asset["id"]].append((pack.uuid, asset))
        for reason in pack_issues[pack.uuid]:
            if reason.startswith("unresolved pack dependency:"):
                diagnostics.append(diagnostic("unresolved-pack-dependency", "manifest.json",
                                              "Supply the dependency pack at exactly the declared UUID and version.", message=reason))
        if any(row["code"] in {"invalid-module-declaration", "unresolved-pack-dependency"} for row in diagnostics):
            loading_blocked = True
        reachable = {row["path"] for row in scripts}
        unreached = sorted(path for path in pack.files if path.endswith((".js", ".mjs")) and path not in reachable)
        status = "closed" if graph and graph["status"] == "closed" and closure_complete and not diagnostics else (
            "partial" if patterns else "unknown" if entries or declarations or unreached or scripts else "no-script-module")
        records[pack.uuid] = dict(uuid=pack.uuid, name=pack.name, source=pack.source, kind=pack.kind, version=pack.version,
                                  dependencies=sorted(closures[pack.uuid] - {pack.uuid}), module_dependencies=declarations,
                                  entries=entries, scripts=scripts, graph=graph, import_closure_complete=closure_complete,
                                  loading_blocked=loading_blocked, status=status, independence_proven=False, unreached_scripts=unreached,
                                  patterns=patterns, items=[a for a in assets if a["kind"] == "items"],
                                  other_content=[a for a in assets if a["kind"] != "items"],
                                  diagnostics=diagnostics + script_diagnostics + asset_diagnostics)
    _resolve_bindings(records, definitions, closures)
    records = list(records.values())
    scripts = [row for pack in records for row in pack["scripts"]]
    return dict(packs=records, pending_v0_7_x=["unknown and indirect JavaScript effects", "tag production and persistent state",
                                              "arbitrary callbacks, dynamic imports and cross-pack scripts",
                                              "block, entity and other item mechanics"],
                metrics=dict(scripts_analyzed=len(scripts),
                             functions_recognized=sum(row["confidence"] == "direct-pattern" for s in scripts for row in s["calls"]),
                             events_recognized=sum(row["confidence"] == "direct-pattern" for s in scripts for row in s["events"]),
                             patterns_recognized=sum(len(pack["patterns"]) for pack in records), mechanics_fully_translated=0,
                             mechanics_partially_translated=0, elements_unlocked=0, functional_entities_generated=0,
                             mechanics_emitted=0, behaviors_verified_in_game=0))


def _resolve_bindings(records, definitions, closures):
    registrations = defaultdict(list)
    binding_uses = defaultdict(list)
    for uuid, pack in records.items():
        literal_refs = defaultdict(list)
        for script in pack["scripts"]:
            for ref in script["references"]:
                literal_refs[ref["value"]].append(dict(path=script["path"], span=ref["span"], confidence=ref["confidence"]))
        for pattern in pack["patterns"]:
            registrations[pattern["component_id"]].append(pattern)
        for asset in pack["items"] + pack["other_content"]:
            asset["independence_proven"] = False
            asset["status"] = "unknown"
            if asset["id"] in literal_refs:
                asset["script_references"] = literal_refs[asset["id"]]
            counts = Counter(row["component"] for row in asset["bindings"])
            for binding in asset["bindings"]:
                binding_uses[binding["component"]].append((uuid, asset, binding, counts[binding["component"]]))

    for component, uses in binding_uses.items():
        candidates = registrations.get(component, ())
        for uuid, asset, binding, count in uses:
            pack = records[uuid]
            if len(candidates) > 1:
                code = "ambiguous-registration"
            elif not candidates:
                code = "unresolved-registration"
            elif candidates[0]["pack_uuid"] not in closures[uuid]:
                code = "registration-outside-dependencies"
            elif candidates[0]["pack_uuid"] != uuid:
                code = "cross-pack-binding"
            elif any(records[linked]["loading_blocked"] for linked in closures[uuid]):
                code = "incomplete-script-loading"
            elif asset["kind"] != "items" or binding["form"] != "direct" or not binding["valid"]:
                code = "unsupported-binding-form"
            elif len(definitions["items", asset["id"]]) != 1 or count != 1:
                code = "ambiguous-item-binding"
            else:
                code = None
            binding["status"] = "resolved" if code is None else "blocked"
            binding["registration"] = (dict(pack_uuid=candidates[0]["pack_uuid"], path=candidates[0]["path"],
                                            span=candidates[0]["spans"]["registration"]) if len(candidates) == 1 else None)
            if code:
                remediation = ("Resolve the manifest and static import errors before generating from this registration."
                               if code == "incomplete-script-loading" else
                               "Provide one recognized in-pack registration and one exact, unambiguous direct item binding, or port it manually.")
                pack["diagnostics"].append(diagnostic(code, binding["path"], remediation,
                                                      line=binding["line"], column=binding["column"], pointer=binding["pointer"],
                                                      component=component, item=asset["id"]))

    unknown_packs = {uuid for uuid, pack in records.items() if pack["status"] not in {"closed", "no-script-module"}}
    scripted_packs = {uuid for uuid, pack in records.items() if pack["patterns"]}
    for uuid, pack in records.items():
        common_pending = []
        if unknown_packs & closures[uuid]:
            common_pending.append("unclassified-script-effects")
        if unknown_packs - closures[uuid]:
            common_pending.append("other-pack-script-effects")
        if scripted_packs - {uuid}:
            common_pending.append("other-pack-registered-mechanics")
        if any(d["code"] == "invalid-definition" for d in pack["diagnostics"]):
            common_pending.append("unclassified-content")
        selected = defaultdict(list)
        for pattern in pack["patterns"]:
            component = pattern["component_id"]
            selectors = []
            for use_uuid, asset, binding, _ in binding_uses.get(component, ()):
                if use_uuid != uuid or binding["status"] != "resolved":
                    continue
                pending = list(common_pending)
                if len(asset["bindings"]) > 1:
                    pending.append("other-item-bindings")
                if any(dep["kind"] == "tag" for dep in pattern["dependencies"]):
                    pending.append("external-tag-producer")
                selectors.append(dict(item=asset["id"], component=component, path=asset["path"], line=binding["line"],
                                      column=binding["column"], pointer=binding["pointer"], pending=pending,
                                      status="partial" if pending else "eligible"))
                selected[asset["id"]].append(selectors[-1]["status"])
                if pending:
                    pack["diagnostics"].append(diagnostic("partial-item-mechanic", binding["path"],
                                                          "Port the listed external behavior before claiming parity; explicitly opt in to isolated branch generation otherwise.",
                                                          line=binding["line"], column=binding["column"], item=asset["id"],
                                                          component=component, pending=pending))
            pattern["selectors"] = selectors
            pattern["generation_status"] = ("eligible" if any(x["status"] == "eligible" for x in selectors) else
                                             "partial" if selectors else "blocked")
            for dep in pattern["dependencies"]:
                if dep["kind"] == "item_binding" and selectors:
                    dep["status"] = "resolved"
            if not selectors:
                pack["diagnostics"].append(_from_span("no-usable-item-binding", pattern["path"],
                                                      "Supply an exact, unique direct item binding before generation.",
                                                      pattern["spans"]["registration"], component=component))
        for asset in pack["items"] + pack["other_content"]:
            if asset["bindings"]:
                states = selected.get(asset["id"], ()) if asset["kind"] == "items" else ()
                asset["status"] = "resolved" if "eligible" in states else "partial" if states else "blocked"
