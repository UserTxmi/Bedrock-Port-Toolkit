"""Project explicit source references onto inventory nodes, not text matches."""
from collections import defaultdict

from .planner import _identifier
from .reader import InputError, safe_path
from .template_placement import TEMPLATE_KIND
from .world_composition import composition_dependencies
from .world_features import _block_id, _resource_id
from .world_plan import _selector_leaves


_MAX_RELATIONS = 200_000
_UNPARSEABLE = "Visible candidate definition JSON could not be parsed"
BLOCK_PLACER_POINTER = "/minecraft:item/components/minecraft:block_placer/block"


def obj(value):
    return value if isinstance(value, dict) else {}


def arr(value):
    return value if isinstance(value, list) else ()


def authored_id(value, *, bare=False, validate=_identifier):
    if bare and isinstance(value, str) and ":" not in value:
        value = f"minecraft:{value}"
    return value if validate(value) else None


def texture_path(value):
    if not isinstance(value, str) or not value.startswith("textures/"):
        return None
    try:
        return safe_path(value if value.endswith(".png") else value + ".png")
    except InputError:
        return None


class Relations:
    def __init__(self, nodes, closures, unreadable, *, placer_blocks, strict_ids=False):
        self.closures = closures
        self.unreadable = unreadable
        self.placer_blocks = placer_blocks
        self.strict_ids = strict_ids
        self.requirement_scopes = {}
        self.index = defaultdict(lambda: defaultdict(list))
        for node in nodes:
            family = node["kind"]
            for field in ("id", "path"):
                if field in node:
                    self.index[family, field, node[field]][node["pack_uuid"]].append(node)
        self.edges, self.requirements = [], []
        self.resolutions = {}

    def add(self, dependent, target, evidence, *, necessity="required", certainty="proven", phase="implementation"):
        self.edges.append(dict(prerequisite=target["key"], dependent=dependent["key"], necessity=necessity,
                               certainty=certainty, phase=phase, evidence=evidence))
        self._budget()

    def unresolved(self, dependent, target, families, resolution, evidence, *, necessity="required",
                   certainty="proven", phase="implementation", pack_uuid=None):
        row = dict(target=target, families=list(families), resolution=resolution, necessity=necessity,
                   certainty=certainty, phase=phase, evidence=evidence)
        if dependent is None:
            row["pack_uuid"] = pack_uuid
        else:
            row["dependent"] = dependent["key"]
            if ((necessity, phase) == ("required", "implementation") and (
                    (resolution in {"missing", "not_visible", "ambiguous", "unresolved"} and certainty == "proven")
                    or (resolution == "unknown" and evidence.get("reason") == _UNPARSEABLE))):
                if dependent["status"] != "blocked":
                    dependent.update(status="blocked", reason=f"Required source reference is {resolution}")
        self.requirements.append(row)
        self._budget()

    def _budget(self):
        if len(self.edges) + len(self.requirements) > _MAX_RELATIONS:
            raise InputError(f"inventory exceeds {_MAX_RELATIONS} relationships")

    def resolve(self, uuid, value, kinds, field="id", scope=None, *, recipe_item=False):
        key = uuid, value, kinds, field, scope, recipe_item
        if key not in self.resolutions:
            allowed = self.closures[uuid] if scope is None else scope
            seen, found, ambiguous = False, None, False
            for kind in kinds:
                packs = self.index.get((kind, field, value), {})
                seen |= bool(packs)
                # Scan the smaller side. Stop at the second visible declaration.
                candidates = packs if len(packs) < len(allowed) else allowed
                for candidate in candidates:
                    if candidate not in allowed or not (rows := packs.get(candidate)):
                        continue
                    if (recipe_item and kind == "block" and len(rows) == 1 and found is not None
                            and found["kind"] == "item" and found["pack_uuid"] == candidate
                            and (candidate, rows[0]["source"]) in self.placer_blocks):
                        # The registered BlockItem uses the item declaration. Keep checking
                        # other visible candidates and the usual unreadable-kind safeguard.
                        continue
                    if found is not None or len(rows) != 1:
                        ambiguous = True
                        break
                    found = rows[0]
                if ambiguous:
                    break
            if ambiguous:
                result = None, "ambiguous"
            elif self.strict_ids and field == "id" and self._unreadable_in(allowed, kinds):
                # A readable declaration cannot prove uniqueness when a visible
                # member of the same declaration kind cannot supply its ID.
                result = None, "unknown"
            else:
                result = found, "resolved" if found else "not_visible" if seen else "missing"
            self.resolutions[key] = result
        return self.resolutions[key]

    def _unreadable_in(self, allowed, kinds):
        return any(not allowed.isdisjoint(self.unreadable.get(kind, ())) for kind in kinds)

    def reference(self, node, value, kinds, field_at, *, field="id", scope=None, external=False,
                  necessity="required", certainty="proven", phase="implementation", unreadable_kinds=(),
                  recipe_item=False):
        if value is None:
            return
        evidence = {"kind": "source_reference", "path": node["path"], "field": field_at, "value": value}
        target, resolution = self.resolve(node["pack_uuid"], value, kinds, field, scope, recipe_item=recipe_item)
        attrs = dict(necessity=necessity, certainty=certainty, phase=phase)
        if target is not None:
            self.add(node, target, evidence, **attrs)
        else:
            allowed = self.closures[node["pack_uuid"]] if scope is None else scope
            # A failed parse cannot establish an ID, even for a matching filename.
            if (external and self.strict_ids and field == "id" and value.startswith("minecraft:")
                    and resolution == "unknown"):
                # Built-in references are not declarations in the custom registry.
                resolution = "missing"
            if resolution in {"missing", "not_visible"} and self._unreadable_in(allowed, unreadable_kinds):
                resolution = "unknown"
            if resolution == "unknown":
                evidence["reason"] = _UNPARSEABLE
                attrs["certainty"] = "uncertain"
            if self.strict_ids and scope is not None:
                self.requirement_scopes[len(self.requirements)] = scope
            self.unresolved(node, value, kinds, "external" if external and resolution == "missing" else resolution,
                            evidence, **attrs)


def recipe_references(graph, node, kind, body, *, dossier=False):
    if kind == "recipe_shaped":
        pattern = arr(body.get("pattern"))
        symbols = {char for row in pattern if isinstance(row, str) for char in row if char != " "}
        refs = [(f"key.{key}", value) for key, value in sorted(obj(body.get("key")).items()) if key in symbols]
        refs.append(("result", body.get("result")))
    elif kind == "recipe_shapeless":
        refs = [(f"ingredients[{i}]", value) for i, value in enumerate(arr(body.get("ingredients")))]
        refs.append(("result", body.get("result")))
    elif kind == "recipe_furnace":
        refs = [(key, body.get(key)) for key in ("input", "output")]
    else:
        return
    item_kinds = ("item", "block")
    if kind == "recipe_shapeless" or (dossier and kind == "recipe_shaped"):
        for i, value in enumerate(arr(body.get("unlock"))):
            target = authored_id(obj(value).get("item"), bare=True)
            graph.reference(node, target, item_kinds, f"unlock[{i}]", necessity="optional",
                            phase="validation", external=bool(target and target.startswith("minecraft:")),
                            recipe_item=True)
    if dossier and kind == "recipe_shaped" and isinstance(body.get("result"), list):
        refs[-1:] = [(f"result[{i}]", value) for i, value in enumerate(body["result"])]
    for field, value in refs:
        if isinstance(value, dict) and "tag" in value and "item" not in value:
            tag = value["tag"]
            if isinstance(tag, str):
                graph.reference(node, tag, ("item_tag",), field + ".tag", external=True)
            continue
        target = authored_id(obj(value).get("item") if isinstance(value, dict) else value,
                             bare=kind != "recipe_shaped")
        graph.reference(node, target, item_kinds, field,
                        external=bool(target and target.startswith("minecraft:")), recipe_item=True)


def loot_references(graph, node, document, *, unreadable_rows=None):
    # A drop target is looked up when validating the resource, not when constructing registrations.
    for i, pool in enumerate(arr(document.get("pools"))):
        for j, entry in enumerate(arr(obj(pool).get("entries"))):
            entry = obj(entry)
            field = f"pools[{i}].entries[{j}].name"
            if entry.get("type") == "item":
                target = authored_id(entry.get("name"), bare=True)
                graph.reference(node, target, ("item", "block"), field, phase="validation",
                                external=bool(target and target.startswith("minecraft:")))
            elif entry.get("type") == "loot_table":
                target = loot_reference_path(graph, node, entry, "name", field, dossier=unreadable_rows is not None)
                if unreadable_rows is not None and target is not None:
                    candidate, _ = graph.resolve(node["pack_uuid"], target, ("loot_table",), "path")
                    if candidate is not None and candidate["key"] in unreadable_rows:
                        graph.unresolved(node, target, ("loot_table",), "unreadable",
                                         dict(kind="source_reference", path=node["path"], field=field, value=target),
                                         certainty="uncertain")
                        continue
                graph.reference(node, target, ("loot_table",), field, field="path")


def block_placement_reference(graph, node, document):
    """A replacement item names its placed block explicitly, never by item ID."""
    components = obj(obj(document.get("minecraft:item")).get("components"))
    if "minecraft:block_placer" not in components:
        return
    value = obj(components["minecraft:block_placer"]).get("block")
    target = authored_id(value, bare=True)
    pointer = BLOCK_PLACER_POINTER
    attrs = dict(necessity="optional", phase="validation")
    if target is not None:
        graph.reference(node, target, ("block",), pointer, external=target.startswith("minecraft:"), **attrs)
    else:
        graph.unresolved(node, None, ("block",), "unknown",
                         dict(kind="source_reference", path=node["path"], field=pointer,
                              reason="Unsupported block placer target"), certainty="uncertain", **attrs)


def loot_path(value):
    if isinstance(value, str) and value.startswith("loot_tables/") and value.endswith(".json"):
        try:
            return safe_path(value)
        except InputError:
            pass
    return None


def loot_reference_path(graph, node, container, key, field, *, dossier):
    """Validate a declared loot path without looking it up or normalizing it."""
    value = container.get(key)
    path = loot_path(value)
    if path is None and dossier and key in container:
        literal = value if isinstance(value, str) and len(value) <= 512 else None
        evidence = dict(kind="source_reference", path=node["path"], field=field, reason="Unsupported loot table path")
        if literal is not None:
            evidence["value"] = literal
        graph.unresolved(node, literal, ("loot_table",), "unknown", evidence, certainty="uncertain")
    return path


def world_references(graph, node, document, data):
    kind = node["kind"]
    if kind == "structure":
        for dep in data.get("dependencies", ()):
            target = dep["id"]
            graph.reference(node, target, ("block",), "block_palette", external=target.startswith("minecraft:"),
                            phase="validation" if dep["status"] == "automatic" and target.startswith("minecraft:")
                            else "implementation")
        return
    source_type = data.get("source_type")
    if not source_type:
        return
    body = obj(document.get(source_type))
    if kind == "feature_rule":
        target = authored_id(obj(body.get("description")).get("places_feature"), validate=_resource_id)
        graph.reference(node, target, ("world_feature",), "description.places_feature",
                        external=bool(target and target.startswith("minecraft:")))
        field = "conditions.minecraft:biome_filter"
        if "biome_ids" in data:
            for target in data["biome_ids"]:
                graph.reference(node, target, ("biome",), field)
        elif selector := data.get("biome_selector"):
            graph.unresolved(node, selector, ("biome",), "external",
                             dict(kind="translated_biome_selector", path=node["path"], field=field), phase="validation")
        else:
            for test, value in _selector_leaves(obj(body.get("conditions")).get("minecraft:biome_filter")):
                if test == "is_biome":
                    target = authored_id(value, validate=_resource_id)
                    graph.reference(node, target, ("biome",), field, certainty="uncertain", phase="validation",
                                    external=bool(target and target.startswith("minecraft:")))
        return

    try:
        children = composition_dependencies(document)
    except ValueError:
        children = ()
    for value in children:
        graph.reference(node, value, ("world_feature",),
                        "places_feature" if source_type == "minecraft:scatter_feature" else "features",
                        external=value.startswith("minecraft:"))
    if source_type == TEMPLATE_KIND:
        value = authored_id(body.get("structure_name"), validate=_resource_id)
        graph.reference(node, value, ("structure",), "structure_name", external=bool(value and value.startswith("minecraft:")))
        intersection = obj(obj(body.get("constraints")).get("block_intersection"))
        block_fields = [("constraints.block_intersection.block_allowlist", value)
                        for value in arr(intersection.get("block_allowlist"))]
    elif source_type == "minecraft:ore_feature":
        block_fields = []
        for i, rule in enumerate(arr(body.get("replace_rules"))):
            block_fields.append((f"replace_rules[{i}].places_block", obj(rule).get("places_block")))
            block_fields.extend((f"replace_rules[{i}].may_replace", value) for value in arr(obj(rule).get("may_replace")))
    elif source_type == "minecraft:single_block_feature":
        block_fields = [("places_block", body.get("places_block"))]
        block_fields.extend(("may_replace", value) for value in arr(body.get("may_replace")))
        for face in ("bottom", "top"):
            values = obj(body.get("may_attach_to")).get(face)
            block_fields.extend((f"may_attach_to.{face}", value)
                                for value in ((values,) if isinstance(values, str) else arr(values)))
    elif source_type == "minecraft:tree_feature":
        block_fields = [(f"{form}.{key}", obj(body[form]).get(key))
                        for form, key in (("trunk", "trunk_block"), ("fancy_trunk", "trunk_block"),
                                          ("pine_canopy", "leaf_block"), ("fancy_canopy", "leaf_block")) if form in body]
        block_fields.extend((key, value) for key in ("base_block", "may_grow_on", "may_grow_through", "may_replace")
                            for value in arr(body.get(key)))
    else:
        block_fields = ()
    for field, value in block_fields:
        target = authored_id(obj(value).get("name") if isinstance(value, dict) else value,
                             bare=True, validate=_block_id)
        graph.reference(node, target, ("block",), field, external=bool(target and target.startswith("minecraft:")))
