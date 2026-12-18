"""Compose the existing Bedrock analyzers into a read-only reference inventory."""
from collections import Counter, defaultdict
import json

from .animation import parse_animations
from .behavior_source import plan_pack_behaviors
from .block_rules import _STAIR_TRAITS_ONLY, plan_block
from .eligibility import declarative_issues
from .entity_export import _entries as visual_entries, _safe_id, _short
from .geometry import parse_geometry
from .planner import _dependencies, _identifier, _png, _source, plan_packs
from .port_relations import (
    Relations, authored_id, block_placement_reference, loot_reference_path, loot_references, obj, recipe_references,
    texture_path, world_references,
)
from .reader import InputError, read_addon, read_definition_json
from .resource_locations import block_loot_location
from .shape_evidence import stair_candidate, stair_geometry, straight_stair_tread
from .structure_codec import StructureError, decode_mcstructure


_STATUSES = ("automatic", "partial", "manual", "blocked")
_FAMILIES = ("item", "block", "recipe", "loot_table", "structure", "biome", "worldgen", "model",
             "texture", "animation", "entity", "behavior", "script", "mechanic", "unknown")
_WORLD = {"world_feature", "feature_rule"}
_DECLARATIVE = {"item", "block", "recipe", "structure", "biome", "worldgen"}
_MAX_NODES = 50_000


def _documents(pack):
    for path in sorted(pack.files):
        if path == "manifest.json" or path.lower().endswith(".mcpack"):
            continue
        doc, error = None, None
        folder = path.lower().partition("/")[0]
        if path.lower().endswith(".json") and folder in {
            "items", "blocks", "recipes", "loot_tables", "biomes", "features", "feature_rules", "models",
            "animations", "animation_controllers", "textures", "entities", "entity", "spawn_rules",
        }:
            try:
                doc = read_definition_json(pack, path)
            except InputError as exc:
                error = str(exc)
        yield path, doc, error


def _node(pack, path, family, kind, status, *, entry="$", occurrence=1, identifier=None, reason=None):
    # A rejected document field can share a display location with a real declaration.
    key = json.dumps((pack.uuid, family, _source(pack, path), entry, occurrence), separators=(",", ":"))
    row = dict(key=key, family=family, kind=kind, pack_uuid=pack.uuid, path=path,
               source=_source(pack, path), entry=entry, status=status, emission="not_planned")
    if isinstance(identifier, str):
        row["id"] = identifier
    if reason:
        row["reason"] = _short(reason)
    return row


def _classify(pack, path, doc, error, entry, individual):
    folder = path.lower().split("/", 1)[0]
    kind = entry.kind if entry else ""
    identifier = entry.id if entry else None
    if pack.kind == "data" and folder == "recipes" and kind.startswith("recipe_"):
        family = "recipe"
    elif pack.kind == "data" and (kind, folder) in {("world_feature", "features"), ("feature_rule", "feature_rules")}:
        family = "worldgen"
    elif pack.kind == "data" and kind in {"item", "block", "biome", "structure"} and folder == kind + "s":
        family = kind
    elif pack.kind == "data" and folder == "loot_tables" and path.endswith(".json"):
        family = kind = "loot_table"
    elif pack.kind == "data" and folder == "spawn_rules":
        family, kind = "behavior", "spawn_rules"
    elif ((pack.kind == "data" and folder == "entities") or (pack.kind == "resources" and folder == "entity")):
        family, kind = "entity", "entity" if pack.kind == "data" else "client_entity"
    elif path.endswith((".js", ".mjs")) or folder == "scripts":
        family = kind = "script"
    elif pack.kind == "resources" and folder == "textures":
        family = "texture"
        kind = "texture_atlas" if path.endswith(".json") else "texture"
    else:
        return _node(pack, path, "unknown", "unknown", "blocked" if error else "manual",
                     reason=error or "No supported inventory analyzer for this asset")

    status, reason = ("blocked", error) if error else ("manual", "No whole-pack conversion for this asset")
    if family in _DECLARATIVE:
        reason = entry.reason
        report = entry.report()
        if reason is None:
            status = "partial" if entry.manual or report.get("limitations") else "automatic"
        elif (error or individual or identifier is None or reason.startswith(("duplicate ", "conflicting ",
                     "unresolved ", "ambiguous ", "missing texture:"))):
            status = "blocked"
        else:
            status = "manual"
    elif family == "texture" and path.endswith(".png"):
        try:
            _png(pack.files[path], path)
        except InputError as exc:
            status, reason = "blocked", str(exc)
        else:
            status, reason = "partial", "Static source PNG validated; target use not verified"
    row = _node(pack, path, family, kind, status, identifier=identifier, reason=reason)
    if family in _DECLARATIVE:
        if entry.reason is None:
            row["emission"] = "planned"
        if report.get("limitations"):
            row["limitations"] = [_short(reason) for reason in report["limitations"]]
        if individual:
            row["standalone_status"] = {"eligible": "partial", "partial": "partial", "manual": "manual",
                                        "unsupported": "blocked"}[individual["status"]]
            if "reason" in individual:
                row["standalone_reason"] = _short(individual["reason"])
    return row


def _visuals(pack, path, doc, error, models, stair_treads):
    family = "model" if models else "animation"
    entries = [("$", None, None, error)] if error else visual_entries(doc, models=models)
    occurrences = Counter()
    for location, identifier, singleton, reason in entries:
        occurrences[location] += 1
        kind = "animation_controller" if location.startswith("animation_controllers.") else family
        tread = None
        if reason is None:
            if not _safe_id(identifier):
                reason = "Unsafe visual export identifier"
            else:
                try:
                    if models:
                        parsed = parse_geometry(singleton)
                        if pack.kind == "resources":
                            tread = straight_stair_tread(parsed[identifier])
                    else:
                        parse_animations(singleton, allow_time_expressions=True)
                except ValueError as exc:
                    reason = str(exc)
        # The standalone artifact exporter only emits RP models and clips.
        reusable = reason is None and pack.kind == "resources"
        row = _node(pack, path, family, kind, "partial" if reusable else "blocked" if error else "manual",
                    entry=location, occurrence=occurrences[location], identifier=identifier,
                    reason=reason or ("Standalone export; no in-game verification" if reusable
                                      else "Behavior-pack playback is not emitted"))
        if tread is not None:
            stair_treads[row["key"]] = tread
        yield row


def _script_info(graph, pack_rows, source_nodes):
    for pack in pack_rows:
        uuid = pack["uuid"]
        scripts = {s["path"]: s for s in pack["scripts"]}
        for path, script in scripts.items():
            node = source_nodes[uuid, path]
            node["script_status"] = script["status"]
            if node["status"] != "blocked":
                node.update(status="partial" if script["status"] in {"recognized", "partial"} else "manual",
                            reason="Static script analysis only; no JavaScript execution or full translation")
            for edge in script["imports"]:
                status, linkage = edge["status"], edge["linkage"]
                evidence = dict(kind="script_import", path=path, span=edge["span"], linkage=linkage,
                                specifier=edge["specifier"])
                target = source_nodes.get((uuid, edge["target"]))
                if status == "resolved" and target is not None and linkage in {"side-effect", "resolved-symbols"}:
                    graph.add(node, target, evidence)
                elif status == "resolved" and target is not None:
                    graph.add(node, target, evidence, certainty="uncertain")
                    graph.unresolved(node, edge["specifier"], ("script",), "unresolved", evidence)
                else:
                    resolution = {"missing": "missing", "bedrock": "external", "external": "external",
                                  "dynamic": "unknown"}.get(status, "unresolved")
                    graph.unresolved(node, edge["specifier"], ("script",), resolution, evidence,
                                     certainty="uncertain" if status == "dynamic" else "proven")
        for entry in pack["entries"]:
            node = source_nodes.get((uuid, entry))
            if node is None:
                graph.unresolved(None, entry, ("script",), "missing" if entry else "unresolved",
                                 dict(kind="manifest_script_entry", path="manifest.json", field="modules[].entry"),
                                 pack_uuid=uuid)
            elif pack["loading_blocked"]:
                node.update(status="blocked", reason="Static report could not prove script loading")
        for asset in pack["items"] + pack["other_content"]:
            node = source_nodes.get((uuid, asset["path"]))
            if node is None:
                continue
            for binding in asset["bindings"]:
                if binding["status"] != "resolved":
                    graph.unresolved(node, binding["component"], ("mechanic",), "unresolved",
                                     dict(kind="script_binding", path=asset["path"], pointer=binding["pointer"]))


def _link_patterns(graph, patterns, source_nodes, *, registration_sites=None):
    for node, pattern in patterns:
        uuid = node["pack_uuid"]
        source = source_nodes[uuid, node["path"]]
        span = pattern["spans"]["registration"]
        site = None if registration_sites is None else registration_sites.get((uuid, node["path"], span["start"], node["id"]))
        certainty = "proven" if registration_sites is None or (site and site["status"] == "resolved") else "uncertain"
        graph.add(node, source, dict(kind="script_registration", path=node["path"], span=span), certainty=certainty)
        for selector in pattern["selectors"]:
            if item := source_nodes.get((uuid, selector["path"])):
                graph.add(item, node, dict(kind="script_binding", path=selector["path"], pointer=selector["pointer"],
                                           registration=selector["registration"]["span"]))
        for dep in pattern["dependencies"]:
            if dep["kind"] == "tag":
                graph.unresolved(node, dep["id"], ("tag_producer",), "external",
                                 dict(kind="script_pattern_guard", path=node["path"], span=pattern["spans"]["registration"]),
                                 phase="validation")


def _visual_links(graph, node, document, companion_scope):
    uuid, kind = node["pack_uuid"], node["kind"]
    if kind == "client_entity":
        body = obj(obj(document.get("minecraft:client_entity")).get("description"))
        scope = frozenset((uuid,))
        for field, kinds in (("geometry", ("model",)), ("textures", ("texture",)),
                             ("animations", ("animation", "animation_controller"))):
            for alias, value in sorted(obj(body.get(field)).items()):
                path_ref = field == "textures"
                target = texture_path(value) if path_ref else value if _safe_id(value) else None
                graph.reference(node, target, kinds, f"description.{field}.{alias}", scope=scope,
                                field="path" if path_ref else "id", unreadable_kinds=() if path_ref else kinds,
                                necessity="required" if field != "animations" and alias == "default" else "optional")
    elif kind == "entity" and _identifier(node.get("id")):
        # Exact client identifiers are Bedrock linkage only across authored RP dependencies.
        if companion_scope:
            graph.reference(node, node["id"], ("client_entity",), "description.identifier", scope=companion_scope,
                            necessity="optional", phase="validation", unreadable_kinds=("client_entity",))
    elif kind == "spawn_rules":
        graph.reference(node, authored_id(node.get("id")), ("entity",), "description.identifier",
                        phase="validation", external=bool(node.get("id", "").startswith("minecraft:")))
    elif kind == "block":
        geometry = obj(obj(document.get("minecraft:block")).get("components")).get("minecraft:geometry")
        value = obj(geometry).get("identifier") if isinstance(geometry, dict) else geometry
        if isinstance(value, str) and value.startswith("geometry.") and _safe_id(value):
            graph.reference(node, value, ("model",), "components.minecraft:geometry")


def _texture_links(graph, node, document, atlas_entries):
    kind = node["kind"]
    components = obj(obj(document.get(f"minecraft:{kind}")).get("components"))
    if kind == "item":
        icon = components.get("minecraft:icon")
        keys = [("components.minecraft:icon", obj(obj(icon).get("textures")).get("default") if isinstance(icon, dict) else icon)]
    else:
        keys = [(f"components.minecraft:material_instances.{key}.texture", obj(value).get("texture"))
                for key, value in sorted(obj(components.get("minecraft:material_instances")).items())]
    allowed = graph.closures[node["pack_uuid"]]
    for field, key in keys:
        if not isinstance(key, str) or not key.strip():
            continue
        sources = atlas_entries.get((kind, key), {})
        candidates = sources if len(sources) < len(allowed) else allowed
        matches = []
        for uuid in candidates:
            if uuid in allowed and uuid in sources:
                matches.append((uuid, sources[uuid]))
                if len(matches) == 2:
                    break
        if len(matches) != 1:
            graph.unresolved(node, key, ("texture_atlas",), "ambiguous" if matches else "not_visible" if sources else "missing",
                             dict(kind="atlas_key", path=node["path"], field=field))
            continue
        uuid, (atlas, value) = matches[0]
        target_path = texture_path(obj(value).get("textures"))
        evidence = dict(kind="atlas_binding", path=node["path"], field=field, key=key, atlas=atlas, atlas_pack_uuid=uuid)
        if target_path is None:
            graph.unresolved(node, key, ("texture",), "unknown", evidence, certainty="uncertain")
            continue
        target, resolution = graph.resolve(node["pack_uuid"], target_path, ("texture",), "path", frozenset((uuid,)))
        if target is not None:
            graph.add(node, target, evidence | {"texture": target_path})
        else:
            graph.unresolved(node, target_path, ("texture",), resolution, evidence)


def analyze_script_packs(packs):
    # Keep the script analyzer out of unrelated CLI commands' startup path.
    from .script_report import analyze_script_packs as analyze

    return analyze(packs)


def unified_inventory(input_path) -> dict:
    """Return deterministic, JSON-ready source nodes, typed edges and unresolved requirements."""
    return _inventory(read_addon(input_path))


def _inventory(packs, *, dossier=None) -> dict:
    effective = plan_packs(packs)
    closures, _ = _dependencies(packs)
    other_issues = declarative_issues(effective.pack_issues, effective.script_blockers)
    plan_entries = {(e.pack_uuid, e.source): e for e in effective.entries}
    script_report = analyze_script_packs(packs)
    behavior_rows, behavior_errors, _ = plan_pack_behaviors(packs)
    by_uuid = {pack.uuid: pack for pack in packs}
    companions = {pack.uuid: frozenset(uuid for uuid, version in pack.dependencies
                                      if uuid in by_uuid and by_uuid[uuid].version == version
                                      and by_uuid[uuid].kind == "resources") for pack in packs}
    behavior = {(r["pack_uuid"], r["source"]): (r, True) for r, _, _ in behavior_rows}
    behavior.update({(r["pack_uuid"], r["source"]): (r, False) for r in behavior_errors})
    nodes, files, patterns = [], [], []
    source_nodes, atlas_entries = {}, defaultdict(dict)
    visual_ids = Counter()
    unreadable = defaultdict(set)
    stair_treads = {}
    script_bindings = {(record["uuid"], asset["path"]): asset["bindings"]
                       for record in script_report["packs"] for asset in record["other_content"]
                       if asset["kind"] == "blocks" and asset["bindings"]}

    def add(node):
        if len(nodes) == _MAX_NODES:
            raise InputError(f"inventory exceeds {_MAX_NODES} reference nodes")
        nodes.append(node)
        return node

    for pack in packs:
        for path, doc, error in _documents(pack):
            folder = path.lower().partition("/")[0]
            source = _source(pack, path)
            lookup = pack.uuid, source
            entry = plan_entries.get(lookup)
            if path.lower().endswith(".json") and folder in {"models", "animations", "animation_controllers"}:
                if error and (pack.kind == "resources" or dossier is not None):
                    # Both animation folders are read by the same declaration parser.
                    kinds = ("model",) if folder == "models" else ("animation", "animation_controller")
                    for kind in kinds:
                        unreadable[kind].add(pack.uuid)
                for row in _visuals(pack, path, doc, error, folder == "models", stair_treads):
                    add(row)
                    if dossier is not None:
                        dossier["documents"][pack.uuid, path] = doc
                        if error:
                            dossier["unreadable"][row["key"]] = error
                    if pack.kind == "resources" and row["kind"] != "animation_controller" and _safe_id(row.get("id")):
                        visual_ids[row["kind"], row["id"].casefold()] += 1
                continue
            node = add(_classify(pack, path, doc, error, entry, effective.individual_eligibility.get(lookup)))
            source_nodes[pack.uuid, path] = node
            if error and node["kind"] == "client_entity":
                unreadable["client_entity"].add(pack.uuid)
            if dossier is not None:
                dossier["documents"][pack.uuid, path] = doc
                if error:
                    dossier["unreadable"][node["key"]] = error
                    if pack.kind == "data":
                        hidden_kind = {"items": "item", "blocks": "block", "entities": "entity", "biomes": "biome",
                                       "features": "world_feature"}.get(folder)
                        if hidden_kind is not None:
                            unreadable[hidden_kind].add(pack.uuid)
            document = obj(doc)
            if node["kind"] in {"entity", "client_entity", "spawn_rules"}:
                identifier = obj(obj(document.get(f"minecraft:{node['kind']}")).get("description")).get("identifier")
                if isinstance(identifier, str):
                    node["id"] = identifier
            if lookup in behavior:
                row, reusable = behavior[lookup]
                detail = _node(pack, path, "behavior", "behavior_profile", "partial" if reusable else "manual",
                               identifier=row["id"], reason=row.get("reason") or "Standalone behavior profile; native parity unverified")
                if row.get("blockers"):
                    detail["limitations"] = [_short(reason) for reason in row["blockers"]]
                add(detail)
                files.append((pack, detail, None, None))
            if pack.kind == "resources" and path in {"textures/item_texture.json", "textures/terrain_texture.json"}:
                kind = "item" if path.endswith("item_texture.json") else "block"
                if document.get("texture_name") == ("atlas.items" if kind == "item" else "atlas.terrain"):
                    for key, value in obj(document.get("texture_data")).items():
                        atlas_entries[kind, key][pack.uuid] = (path, value)
            if node["family"] not in {"unknown", "texture", "script"}:
                files.append((pack, node, document, entry))
    registrations = []
    for record, pack in zip(script_report["packs"], packs, strict=True):
        recognized = set()
        for pattern in record["patterns"]:
            start = pattern["spans"]["registration"]["start"]
            recognized.add((pattern["path"], start, pattern["component_id"]))
            node = add(_node(pack, pattern["path"], "mechanic", "mechanic",
                             "blocked" if pattern["generation_status"] == "blocked" else "partial",
                             entry=f"registration@{start}", identifier=pattern["component_id"],
                             reason="Recognized script pattern; target generation and parity not verified"))
            patterns.append((node, pattern))
        for site in record["registrations"]:
            path, start, identifier = site["path"], site["span"]["start"], site["component_id"]
            if (path, start, identifier) not in recognized:
                node = add(_node(pack, path, "mechanic", "mechanic", "manual" if site["status"] == "resolved" else "blocked",
                                 entry=f"registration@{start}", identifier=identifier,
                                 reason=f"Registration {site['status']}; no supported static pattern for generation"))
                registrations.append((node, site))
    for node in nodes:
        if node["family"] in {"model", "animation"} and node.get("id") and visual_ids[node["kind"], node["id"].casefold()] > 1:
            node.update(status="blocked", reason="Conflicting visual export identifier")
        if other_issues[node["pack_uuid"]] and node["status"] != "blocked":
            node.update(status="blocked", reason=_short("; ".join(other_issues[node["pack_uuid"]])))

    # Both entries carry the marker only for a pair accepted by the conversion planner.
    placer_blocks = {(entry.pack_uuid, entry.source) for entry in effective.planned
                     if entry.kind == "block" and entry.placer_stack_size is not None}
    graph = Relations(nodes, closures, unreadable, placer_blocks=placer_blocks, strict_ids=dossier is not None)
    if dossier is not None:
        dossier.update(graph=graph, patterns=patterns, registrations=registrations, scripts=script_report["packs"])
    loot_outputs = defaultdict(dict)
    for pack, node, doc, entry in files:
        kind, uuid = node["kind"], pack.uuid
        if kind.startswith("recipe_"):
            recipe_references(graph, node, kind, obj(doc.get(f"minecraft:{kind}")), dossier=dossier is not None)
        elif kind in _WORLD | {"structure"}:
            data = (entry.data or {}) if entry else {}
            if kind == "structure" and effective.pack_issues[uuid] and node.get("id"):
                # Manifest blockers bypass template planning; use the bounded decoder for references only.
                try:
                    structure = decode_mcstructure(pack.files[node["path"]])
                except StructureError:
                    pass
                else:
                    data = {"dependencies": [{"id": name, "status": "unverified"} for name in
                                             dict.fromkeys(structure.palette[index].name for _, index in structure.cells)]}
            world_references(graph, node, doc, data)
        if kind in {"item", "block"}:
            _texture_links(graph, node, doc, atlas_entries)
        if dossier is not None:
            if kind == "item":
                block_placement_reference(graph, node, doc)
            if kind == "block" and entry:
                if entry.block_plan is not None:
                    dossier["native_blocks"][node["key"]] = entry.block_plan, "whole_pack_plan"
                elif node.get("standalone_status") == "partial":
                    # The public eligibility report intentionally omits the
                    # conditional payload. Reuse the same shape validator.
                    body = obj(doc.get("minecraft:block"))
                    components = obj(body.get("components"))
                    plan = plan_block({**doc, "minecraft:block": {**body, "components": {
                        key: value for key, value in components.items() if key != "minecraft:loot"}}})
                    if plan.status == "planned":
                        dossier["native_blocks"][node["key"]] = plan, "declarative_only"
        if kind in {"block", "client_entity", "entity", "spawn_rules"}:
            _visual_links(graph, node, doc, companions[uuid])
        if kind == "behavior_profile":
            graph.add(source_nodes[uuid, node["path"]], node, dict(kind="behavior_profile", path=node["path"]))
        if kind == "block":
            block = obj(doc.get("minecraft:block"))
            # Only enrich the existing conservative stair decision. The
            # declarative recheck does not clear script or conversion blockers.
            if (_STAIR_TRAITS_ONLY in (node.get("reason"), node.get("standalone_reason"))
                    and _safe_id(geometry := stair_geometry(block)) and geometry.startswith("geometry.")):
                model, _ = graph.resolve(uuid, geometry, ("model",))
                # Standalone export IDs collide globally; block references resolve
                # within the exact dependency closure. A tread already proves
                # the resolved resource model passed parsing and shape checks.
                if model and not other_issues[model["pack_uuid"]] and (tread := stair_treads.get(model["key"])):
                    node["shape_candidate"] = stair_candidate(
                        node, block, model, tread, effective.script_blockers.get(uuid),
                        script_bindings.get((uuid, node["path"])),
                    )
            path = loot_reference_path(graph, node, obj(block.get("components")), "minecraft:loot",
                                       "components.minecraft:loot", dossier=dossier is not None)
            if path is not None:
                table, resolution = graph.resolve(uuid, path, ("loot_table",), "path")
                evidence = dict(kind="source_reference", path=node["path"], field="components.minecraft:loot", value=path)
                if dossier is not None and table is not None and table["key"] in dossier["unreadable"]:
                    table, resolution = None, "unreadable"
                if table is None:
                    # Missing source input still blocks conversion of the owning block.
                    graph.unresolved(node, path, ("loot_table",), resolution, evidence)
                else:
                    # The block registry identity determines the emitted table, not the source filename.
                    graph.add(table, node, evidence)
                    if entry is not None and entry.loot_json is not None:
                        identifier, location = block_loot_location(entry.id)
                        loot_outputs[table["key"]][location] = (identifier, node["key"])
    for _, node, doc, _ in files:
        if node["kind"] == "loot_table":
            loot_references(graph, node, doc, unreadable_rows=None if dossier is None else dossier["unreadable"])
            if outputs := loot_outputs.get(node["key"]):
                locations = sorted(outputs)
                node.update(status="partial", emission="embedded", reason="Emitted only via its owning Java blocks",
                            resource_locations=locations, resource_owners={path: outputs[path][1] for path in locations})
                if len(locations) == 1:
                    node["id"] = outputs[locations[0]][0]

    _script_info(graph, script_report["packs"], source_nodes)
    sites = None if dossier is None else {
        (record["uuid"], site["path"], site["span"]["start"], site["component_id"]): site
        for record in script_report["packs"] for site in record["registrations"]}
    _link_patterns(graph, patterns, source_nodes, registration_sites=sites)
    for node, site in registrations:
        graph.add(node, source_nodes[node["pack_uuid"], node["path"]],
                  dict(kind="script_registration", path=node["path"], span=site["span"]),
                  certainty="proven" if site["status"] == "resolved" else "uncertain")
    pack_summary = []
    for pack, record in zip(packs, script_report["packs"], strict=True):
        for uuid, version in pack.dependencies:
            if uuid not in by_uuid or by_uuid[uuid].version != version:
                graph.unresolved(None, uuid, ("pack",), "missing" if uuid not in by_uuid else "unresolved",
                                 dict(kind="manifest_dependency", path="manifest.json",
                                      version=list(version) if isinstance(version, tuple) else version), pack_uuid=pack.uuid)
        for module, version in sorted(record["module_dependencies"].items()):
            graph.unresolved(None, module, ("script_api",), "external" if version else "unresolved",
                             dict(kind="manifest_module_dependency", path="manifest.json", version=version),
                             pack_uuid=pack.uuid)
        codes = Counter(d["code"] for d in record["diagnostics"])
        version = pack.version if isinstance(pack.version, str) else list(pack.version)
        show = dict(uuid=pack.uuid, source=pack.source, kind=pack.kind, version=version,
                    dependencies=[uuid for uuid, _ in pack.dependencies],
                    issues=[_short(issue) for issue in effective.pack_issues[pack.uuid]])
        if record["status"] != "no-script-module":
            flow = record.get("state_flow") or {}
            sites = Counter((site["kind"], site["operation"]) for site in flow.get("sites", ()))
            show["script"] = dict(status=record["status"], import_closure_complete=record["import_closure_complete"],
                                  loading_blocked=record["loading_blocked"], diagnostics=dict(sorted(codes.items())),
                                  state_sites={f"{kind}:{operation}": count for (kind, operation), count in sorted(sites.items())},
                                  registration_sites=dict(sorted(Counter(r["status"] for r in record["registrations"]).items())),
                                  execution_proven=False)
        pack_summary.append(show)
    totals = Counter((row["family"], row["status"]) for row in nodes)
    return dict(nodes=sorted(nodes, key=lambda row: row["key"]), edges=graph.edges, requirements=graph.requirements,
                packs=pack_summary, metrics={family: {s: totals[family, s] for s in _STATUSES} for family in _FAMILIES},
                unknown={"unclassified_assets": sum(totals["unknown", s] for s in _STATUSES),
                         "requirements": dict(sorted(Counter(r["resolution"] for r in graph.requirements).items())),
                         "parity": "not_verified"})
