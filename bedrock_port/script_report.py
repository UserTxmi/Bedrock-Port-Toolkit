"""Aggregate static Script API evidence from bounded manifest-root inputs."""
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import asdict
import re

from .geometry import parse_geometry
from .partial_export import _companion_edges
from .planner import _dependencies
from .reader import InputError, read_addon, read_definition_json, read_json, safe_path, _version
from .script_analysis import analyze_pack_scripts
from .script_bindings import diagnostic, index_definitions, _locations
from .script_graph import DeclarativeAsset, EffectScope, ScriptModule, analyze_script_graph
from .script_linkage import ScriptLinkages, registration_attempts, registration_evidence
from .script_patterns import recognize_script
from .script_state import analyze_state_flow


_MANUAL = "Trace this behavior and implement its native equivalent manually; it is not proven independent."
_SERVER = "@minecraft/server"
# Narrow, reviewed Script API v2 spellings. Unknown members remain candidates.
_SIGNALS = {
    ("system", "beforeEvents"): {"startup"},
    ("world", "beforeEvents"): {"playerBreakBlock", "playerInteractWithBlock", "playerInteractWithEntity", "itemUse"},
    ("world", "afterEvents"): {"entityDie", "entitySpawn", "entityHurt", "playerSpawn", "playerBreakBlock",
                                "playerPlaceBlock", "playerInteractWithBlock", "playerInteractWithEntity", "itemUse"},
}
_SYSTEM_CALLS = {"run", "runTimeout", "runInterval", "clearRun", "runJob", "clearJob"}


def _api_rows(script, server_version):
    supported = server_version and re.fullmatch(r"2\.[0-9]+\.[0-9]+", server_version)
    calls, events = [], []
    for use in script.calls:
        row = asdict(use)
        members = use.members
        signal = (len(members) == 3 and members[2] in {"subscribe", "unsubscribe"}
                  and members[1] in _SIGNALS.get((use.root, members[0]), ()))
        scheduled = use.root == "system" and len(members) == 1 and members[0] in _SYSTEM_CALLS
        if not (supported and (signal or scheduled)):
            row["confidence"] = "candidate"
        calls.append(row)
    for use in script.events:
        row = asdict(use)
        if not (supported and use.handler is not None and use.event in _SIGNALS.get((use.root, use.phase), ())):
            row["confidence"] = "candidate"
        events.append(row)
    return calls, events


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


def _inventory(pack, entries, declarations, assets):
    scripts, modules, patterns = [], [], []
    graph_input = analyze_pack_scripts(pack.files, (entry for entry in entries if entry is not None))
    diagnostics = [_from_span(d.code, d.path, d.message, asdict(d.span) if d.span else None)
                   for d in graph_input.diagnostics]
    visited = {script.path for script in graph_input.scripts}
    linkages = ScriptLinkages(graph_input.scripts)
    loading_blocked = None in entries or bool(graph_input.diagnostics)
    closure_complete = bool(visited) and None not in entries and not graph_input.diagnostics
    for script in graph_input.scripts:
        path = script.path
        imports, specifiers, blockers = [], [], []
        for edge, record in zip(script.modules, linkages.imports(script), strict=True):
            linkage = record["linkage"]
            if linkage not in {"dynamic", "side-effect", "resolved-symbols", "platform-declaration", "unverified"}:
                loading_blocked = True
                closure_complete = False
                blockers.append(linkage)
                if linkage != "unsupported-module":  # The scan already reports this malformed edge.
                    diagnostics.append(_from_span(linkage, path,
                                                  "Verify the exact in-pack export and its transitive module evaluation, without import attributes.",
                                                  record["span"], specifier=edge.specifier, target=edge.target))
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
            if (record["status"] in {"missing", "unsafe", "undeclared", "external", "unsupported", "dynamic"}
                    or edge.target is not None and edge.target not in visited):
                loading_blocked = True
            if edge.target and any(char in edge.target for char in "%#"):
                loading_blocked = True
                closure_complete = False
            imports.append(record)
        diagnostics.extend(_from_span(d.code, path, d.message, asdict(d.span) if d.span else None)
                           for d in script.diagnostics)
        neutral = linkages.symbols.locally_neutral(path)
        match = recognize_script(path, pack.files[path]) if not neutral else {"closed": True, "patterns": [], "diagnostics": []}
        recognized = match["patterns"] if script.scan.complete and declarations.get(_SERVER) else []
        # A complete local startup proof can exceed the declaration grammar
        # without proving any of its imports. Keep the dependency checks separate.
        pending = match["diagnostics"]
        imports_only = (recognized and pending and all(row["code"] == "unresolved-import" for row in pending))
        local_closed = match["closed"] or imports_only
        declaration_error = linkages.symbols.declaration_error(path)
        if declaration_error and declaration_error.code != "unsupported-import-attributes" and not local_closed:
            code = declaration_error.code
            diagnostics.append(_from_span(code, path, "Use a supported ES module declaration or review the source manually.",
                                          asdict(declaration_error.span), message=declaration_error.message))
            if code in {"invalid-module-binding", "duplicate-module-binding", "duplicate-module-export", "unresolved-local-export"}:
                loading_blocked = True
                closure_complete = False
                blockers.append(code)
        if imports_only:
            inert_specifiers = sorted(edge["span"]["start"] for edge in imports if edge["linkage"] == "side-effect"
                                      and edge["status"] == "resolved" and edge["target"] in linkages.symbols.neutral)
            # Inventory edges locate the specifier; the matcher spans the whole import.
            pending = [row for row in pending if bisect_left(inert_specifiers, row["span"]["start"]) ==
                       bisect_left(inert_specifiers, row["span"]["end"])]
        for row in pending:
            if "helper" not in row:  # Registration evidence reports structured helper failures once.
                diagnostics.append(_from_span(row["code"], path, _MANUAL, row.get("span"), message=row["message"]))
        patterns.extend(dict(pattern, path=path, pack_uuid=pack.uuid, pack_source=pack.source) for pattern in recognized)
        attempts = list(registration_attempts(script.scan.tokens, recognized))
        for attempt in attempts:
            if attempt["confidence"] == "candidate" and attempt["component"] is None:
                diagnostics.append(_from_span("unresolved-registration-id", path,
                                              "Resolve the registration target and component ID before generation.", attempt["span"]))
        if script.diagnostics or not script.scan.complete or not local_closed:
            blockers.append("unproven-module")
        if not script.scan.complete:
            closure_complete = False
            loading_blocked = True
        scope = (EffectScope(reads=("entities",), writes=("entities",), reaches=("items",)) if recognized
                 else EffectScope() if neutral else None)
        modules.append(ScriptModule(path, tuple(specifiers), scope, tuple(dict.fromkeys(blockers))))
        calls, events = _api_rows(script, declarations.get(_SERVER))
        scripts.append(dict(path=path, imports=imports, calls=calls, registration_attempts=attempts,
                            symbol_exports=linkages.symbols.exports(path), symbol_analysis=linkages.symbols.module_evidence(path),
                            member_accesses=[asdict(x) for x in script.member_accesses], events=events,
                            references=[asdict(x) for x in script.references], complete=script.scan.complete,
                            status="partial" if recognized and blockers else "recognized" if recognized else
                            "no-local-effects" if neutral else "unknown"))
    graph = analyze_script_graph(pack.uuid, entries, modules, assets) if entries else None
    if graph:
        by_path = {script["path"]: script for script in scripts}
        for row in graph["diagnostics"]:
            path = row["source"]
            edge = next((edge for edge in by_path.get(path, {}).get("imports", ())
                         if row["detail"] in {edge["specifier"], edge["target"]}), None)
            row.update(_from_span(row["code"], path or "manifest.json", _MANUAL, edge["span"] if edge else None))
        if any(row["code"] in {"import_cycle", "invalid_entry", "invalid_module_path", "invalid_import",
                               "missing_module", "module_case_mismatch", "ambiguous_module"}
               for row in graph["diagnostics"]):
            loading_blocked = True
    state_flow = analyze_state_flow(graph_input) if entries else None
    return scripts, patterns, graph, closure_complete, loading_blocked, diagnostics, state_flow


def _geometry_assets(pack, diagnostics):
    assets, ids, ambiguous = [], set(), False
    for path in sorted(pack.files):
        if not (path.startswith("models/") and path.endswith(".json")):
            continue
        try:
            document = read_definition_json(pack, path)
            if not isinstance(document, dict) or not any(k.startswith("geometry.") or k == "minecraft:geometry" for k in document):
                continue
            models = parse_geometry(document)
            folded = {key.casefold() for key in models}
            if len(folded) != len(models) or folded & ids:
                raise ValueError("duplicate geometry identifiers")
        except ValueError as exc:
            ambiguous = True
            diagnostics.append(diagnostic("unverified-geometry", path, "Validate unique geometry definitions in the linked resource pack.",
                                          pack_uuid=pack.uuid, message=str(exc)))
            continue
        ids.update(folded)
        if models:
            assets.append(DeclarativeAsset(path, "geometry_bytes"))
    return [] if ambiguous else assets


def _limit_geometry_proofs(records, companions, pack_issues):
    # Matchings outside an exact companion and any unknown pack in the input
    # are not evidence of independence. This never changes gameplay eligibility.
    reviewed_issues = {"unsupported manifest module: script", "unsupported module dependency: @minecraft/server"}
    all_closed = all(
        (r["status"] == "closed" and set(pack_issues[uuid]) <= reviewed_issues)
        or (r["status"] == "no-script-module" and not pack_issues[uuid])
        for uuid, r in records.items()
    )
    for uuid, companion in companions.items():
        for asset in records[uuid]["graph"]["assets"]:
            asset.update(pack_uuid=companion.uuid, pack_source=companion.source)
            if not all_closed and asset["status"] == "independent":
                asset.update(status="unknown", reason="not every input pack has a closed or absent script graph")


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
    ``state_flow`` inventories candidate sites in manifest-reached scripts only.
    Its aggregate counts and lexical contexts are not execution or writer proof.
    """
    packs = tuple(packs)
    closures, pack_issues = _dependencies(packs)
    by_id = {pack.uuid: pack for pack in packs}
    records = {}
    definitions = defaultdict(list)
    companions = {}
    for pack in packs:
        entries, declarations, diagnostics = _manifest(pack)
        geometry = []
        if entries and pack.kind == "data" and not any(r.startswith("unresolved pack dependency:") for r in pack_issues[pack.uuid]):
            edges, _ = _companion_edges(pack, by_id)
            if edges:
                companion = by_id[edges[0]["to"]["uuid"]]
                companions[pack.uuid] = companion
                geometry = _geometry_assets(companion, diagnostics)
        scripts, patterns, graph, closure_complete, loading_blocked, script_diagnostics, state_flow = _inventory(
            pack, entries, declarations, geometry)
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
                                  registrations=[], patterns=patterns, items=[a for a in assets if a["kind"] == "items"],
                                  other_content=[a for a in assets if a["kind"] != "items"],
                                  diagnostics=diagnostics + script_diagnostics + asset_diagnostics)
        if state_flow is not None:
            records[pack.uuid]["state_flow"] = state_flow
    for record, path, row in registration_evidence(records, packs):
        details = {key: row[key] for key in ("helper", "call_span", "definition_span", "span") if key in row}
        if "helper" not in details:
            details.clear()
        record["diagnostics"].append(_from_span(row["code"], path, _MANUAL, row["span"],
                                                message=row["message"]) | details)
    _limit_geometry_proofs(records, companions, pack_issues)
    _resolve_bindings(records, definitions, closures)
    records = list(records.values())
    scripts = [row for pack in records for row in pack["scripts"]]
    registrations = [row for pack in records for row in pack["registrations"]]
    state_flows = [pack["state_flow"] for pack in records if "state_flow" in pack]
    state_flow_metrics = dict(candidate_sites=sum(len(flow["sites"]) for flow in state_flows),
                              key_groups=sum(len(flow["keys"]) for flow in state_flows),
                              wrapper_key_groups=sum(len(flow["wrapper_keys"]) for flow in state_flows))
    return dict(packs=records, state_flow_metrics=state_flow_metrics, pending_v0_7_x=["unknown and indirect JavaScript effects", "tag production and persistent state",
                                              "arbitrary callbacks, dynamic imports and cross-pack scripts",
                                              "block, entity and other item mechanics"],
                metrics=dict(scripts_analyzed=len(scripts),
                             functions_recognized=sum(row["confidence"] == "direct-pattern" for s in scripts for row in s["calls"]),
                             events_recognized=sum(row["confidence"] == "direct-pattern" for s in scripts for row in s["events"]),
                             functions_candidates=sum(row["confidence"] == "candidate" for s in scripts for row in s["calls"]),
                             events_candidates=sum(row["confidence"] == "candidate" for s in scripts for row in s["events"]),
                             registration_sites=len(registrations),
                             registrations_resolved=sum(row["status"] == "resolved" for row in registrations),
                             registrations_selected=sum(bool(p["selectors"]) for pack in records for p in pack["patterns"]),
                             patterns_recognized=sum(len(pack["patterns"]) for pack in records), mechanics_fully_translated=0,
                             mechanics_partially_translated=0, elements_unlocked=0, functional_entities_generated=0,
                             mechanics_emitted=0, behaviors_verified_in_game=0))


def _resolve_bindings(records, definitions, closures):
    patterns = defaultdict(list)
    registrations = defaultdict(list)
    candidate_attempts = defaultdict(list)
    binding_uses = defaultdict(list)
    for uuid, pack in records.items():
        literal_refs = defaultdict(list)
        for script in pack["scripts"]:
            for attempt in script["registration_attempts"]:
                if attempt["confidence"] == "candidate":
                    candidate_attempts[attempt["component"]].append(dict(attempt, pack_uuid=uuid, path=script["path"]))
            for ref in script["references"]:
                literal_refs[ref["value"]].append(dict(path=script["path"], span=ref["span"], confidence=ref["confidence"]))
        for row in pack["registrations"]:
            registrations[row["component_id"]].append(dict(row, pack_uuid=uuid))
        for pattern in pack["patterns"]:
            patterns[pattern["component_id"]].append(pattern)
        for asset in pack["items"] + pack["other_content"]:
            asset["independence_proven"] = False
            asset["status"] = "unknown"
            if asset["id"] in literal_refs:
                asset["script_references"] = literal_refs[asset["id"]]
            counts = Counter(row["component"] for row in asset["bindings"])
            for binding in asset["bindings"]:
                binding_uses[binding["component"]].append((uuid, asset, binding, counts[binding["component"]]))

    for component, uses in binding_uses.items():
        candidates = patterns.get(component, ())
        sites = registrations.get(component, ())
        site = sites[0] if len(sites) == 1 else None
        proven_pattern = candidates[0] if len(candidates) == 1 else None
        exact_match = site and proven_pattern and all(site[key] == proven_pattern[key]
                                                     for key in ("pack_uuid", "path", "component_id")) and (
            site["span"] == proven_pattern["spans"]["registration"])
        for uuid, asset, binding, count in uses:
            pack = records[uuid]
            competing = candidate_attempts.get(component, ()) if component else ()
            opaque = candidate_attempts.get(None, ())
            if candidates and any(records[linked]["loading_blocked"] for linked in closures[uuid]):
                code = "incomplete-script-loading"
            elif len(candidates) > 1 or len(sites) > 1 or candidates and competing and not exact_match:
                code = "ambiguous-registration"
            elif not exact_match:
                code = "unresolved-registration"
            elif site["status"] != "resolved":
                code = ("ambiguous-registration" if competing else "unresolved-registration-id" if opaque else
                        "unproven-registration-coverage" if site["status"] == "ambiguous" else
                        "unresolved-registration")
            elif site["pack_uuid"] not in closures[uuid]:
                code = "registration-outside-dependencies"
            elif site["pack_uuid"] != uuid:
                code = "cross-pack-binding"
            elif asset["kind"] != "items" or binding["form"] != "direct" or not binding["valid"]:
                code = "unsupported-binding-form"
            elif len(definitions["items", asset["id"]]) != 1 or count != 1:
                code = "ambiguous-item-binding"
            else:
                code = None
            binding["status"] = "resolved" if code is None else "blocked"
            binding["registration"] = (dict(pack_uuid=site["pack_uuid"], path=site["path"], span=site["span"])
                                       if exact_match else None)
            if code:
                remediation = ("Resolve the manifest and static import errors before generating from this registration."
                               if code == "incomplete-script-loading" else
                               "Provide one recognized in-pack registration and one exact, unambiguous direct item binding, or port it manually.")
                pack["diagnostics"].append(diagnostic(code, binding["path"], remediation,
                                                      line=binding["line"], column=binding["column"], pointer=binding["pointer"],
                                                      component=component, item=asset["id"]))
                if code in {"ambiguous-registration", "unresolved-registration-id"}:
                    binding["competing_attempts"] = list(competing or opaque)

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
                                      registration=binding["registration"],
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
