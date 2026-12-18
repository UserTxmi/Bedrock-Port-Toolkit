"""Inventory Bedrock definitions and produce plans only for the supported subset."""
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field, replace
from pathlib import Path
import re
import struct
import unicodedata
import zlib

from . import eligibility, faced_cube, half_piece
from .block_rules import BlockPlan, plan_block
from .custom_biomes import CustomBiomePlan
from .equipment import EquipmentPlan, plan_equipment
from .mob_fragment import MobFragment, plan_single_mob
from .reader import InputError, Pack, read_addon, read_definition_json, read_json, safe_path
from .recipe_loot import convert_block_loot, convert_recipe, recipe_unlock, valid_definition_version
from .structure_plan import conflicting_structures, plan_structure, structure_data, structure_identifier
from .vanilla_items import resolve_vanilla_item
from .world_features import FeatureTranslation
from .world_plan import WORLD_KINDS, plan_world, read_world_definition
from .world_rules import FeatureRulePlan


_ID = re.compile(r"[a-z0-9_][a-z0-9_.-]*:[a-z0-9_][a-z0-9_.-]*")
_LOCALE = re.compile(r"[a-z]{2,3}_[A-Z]{2}")
_TYPES = {"items": ("item",), "blocks": ("block",),
          "recipes": ("recipe_shaped", "recipe_shapeless", "recipe_furnace")}
_COMPATIBILITY = ("automatic", "manual", "unsupported")
_SIMPLE_ITEM_COMPONENTS = {"minecraft:icon", "minecraft:max_stack_size"}
_ITEM_DISPLAY_NAME = "minecraft:display_name"
_AUTHORED_LABEL = re.compile(r"[A-Za-z][A-Za-z0-9]*(?: [A-Za-z0-9]+)+")
_LOCAL_KEY = re.compile(r"[a-z0-9_][a-z0-9_.:-]*")
_COMPONENT_FORMAT = re.compile(r"1\.(0|[1-9][0-9]{0,2})\.(0|[1-9][0-9]{0,2})")


@dataclass(frozen=True)
class Entry:
    kind: str
    id: str | None
    source: str
    pack_uuid: str
    reason: str | None = None
    data: dict | None = None
    texture_bytes: bytes | None = field(default=None, repr=False)
    equipment: EquipmentPlan | None = None
    block_plan: BlockPlan | None = None
    textures: dict[str, bytes] | None = field(default=None, repr=False)
    recipe_json: dict | None = None
    recipe_advancement: dict | None = None
    loot_json: dict | None = None
    manual: bool = False
    limitations: tuple[str, ...] = ()
    structure_nbt: bytes | None = field(default=None, repr=False)
    world_feature: FeatureTranslation | None = None
    world_rule: FeatureRulePlan | None = None
    custom_biome: CustomBiomePlan | None = None
    placer_stack_size: int | None = None  # Present on both entries of a validated pair.
    mob: MobFragment | None = field(default=None, repr=False)

    @property
    def compatibility(self) -> str:
        if self.manual:
            return "manual"
        return "automatic" if self.reason is None else "unsupported"

    def report(self):
        value = {"type": self.kind, "id": self.id, "source": self.source, "pack_uuid": self.pack_uuid,
                 "compatibility": self.compatibility}
        if self.reason is None:
            value.update(status="planned", data=self.data)
            limitations = list(self.limitations)
            if self.data is not None and self.data.get("menu_category") is not None:
                limitations.append(
                    "Emission does not preserve description.menu_category (creative menu category, group, or visibility)."
                )
            if limitations:
                value["limitations"] = limitations
        else:
            value.update(status="unsupported", reason=self.reason)
            if (self.kind == "structure" or self.kind in WORLD_KINDS) and self.data is not None:
                value["data"] = self.data
        return value


@dataclass(frozen=True)
class Plan:
    packs: tuple[Pack, ...]
    entries: tuple[Entry, ...]
    pack_issues: dict[str, tuple[str, ...]]
    script_blockers: dict[str, tuple[tuple[str, str], ...]] = field(default_factory=dict)
    individual_eligibility: dict[tuple[str, str], dict] = field(default_factory=dict)

    @property
    def planned(self) -> tuple[Entry, ...]:
        return tuple(entry for entry in self.entries if entry.reason is None)

    def report(self) -> dict:
        totals = Counter(entry.compatibility for entry in self.entries)
        report = {"compatibility_totals": {key: totals[key] for key in _COMPATIBILITY},
                  "packs": [{"source": pack.source, "uuid": pack.uuid, "name": pack.name,
                             "type": pack.kind, "version": (pack.version if isinstance(pack.version, str)
                                                             else list(pack.version)),
                             "dependencies": [uuid for uuid, _ in pack.dependencies],
                             "issues": list(self.pack_issues[pack.uuid])} for pack in self.packs],
                  "entries": [entry.report() for entry in self.entries]}
        if self.script_blockers:
            for pack in report["packs"]:
                if blockers := self.script_blockers.get(pack["uuid"]):
                    pack["whole_pack"] = eligibility.pack_report(blockers)
            individual_totals = Counter()
            for entry in report["entries"]:
                if diagnosis := self.individual_eligibility.get((entry["pack_uuid"], entry["source"])):
                    entry["individual_eligibility"] = diagnosis
                    individual_totals[diagnosis["status"]] += 1
            report["individual_eligibility_totals"] = {key: individual_totals[key] for key in eligibility.STATUSES}
        return report


def _require(condition, message):
    if not condition:
        raise InputError(message)


def _fields(value, allowed, label):
    _require(isinstance(value, dict), f"{label} must be an object")
    extra = sorted(value.keys() - allowed)
    _require(not extra, f"unsupported {label}: {', '.join(extra)}")
    return value


def _string(value, message):
    _require(isinstance(value, str) and bool(value.strip()), message)
    return value


def _identifier(value):
    return isinstance(value, str) and len(value) <= 255 and _ID.fullmatch(value) is not None


def _dependencies(packs):
    by_id = {pack.uuid: pack for pack in packs}
    direct = {}
    for pack in packs:
        links, issues = [], list(pack.issues)
        for uuid, version in pack.dependencies:
            target = by_id.get(uuid)
            if target is None or version != target.version:
                label = version if isinstance(version, str) else ".".join(map(str, version))
                issues.append(f"unresolved pack dependency: {uuid} @ {label}")
            else:
                links.append(uuid)
        direct[pack.uuid] = links, issues
    closures, all_issues = {}, {}
    for pack in packs:
        seen, issues = set(), []
        pending = [pack.uuid]
        while pending:
            uuid = pending.pop()
            if uuid not in seen:
                seen.add(uuid)
                links, errors = direct[uuid]
                issues.extend(errors)
                pending.extend(reversed(links))
        closures[pack.uuid] = seen
        all_issues[pack.uuid] = tuple(dict.fromkeys(issues))
    return closures, all_issues


def _source(pack, path):
    if pack.source == ".":
        return path
    return pack.source + ("" if pack.source.endswith("!") else "/") + path


def _is_structure(pack, path):
    return pack.kind == "data" and path.startswith("structures/") and path.endswith(".mcstructure")


@dataclass
class _Definition:
    pack: Pack
    path: str
    source: str
    kind: str
    id: str | None = None
    reason: str | None = None
    document: dict | None = None
    body: dict | None = None
    menu_category: dict = field(default_factory=dict)
    native_shape: bool = False

    @property
    def is_world(self):
        folder, sep, _ = self.path.partition("/")
        return bool(sep and self.pack.kind == "data" and self.path.endswith(".json")
                    and WORLD_KINDS.get(self.kind) == folder)

    @property
    def is_structure(self):
        return _is_structure(self.pack, self.path)

    def entry(self, **fields):
        return Entry(self.kind, self.id, self.source, self.pack.uuid, **fields)


def _definitions(pack):
    for path, raw in sorted(pack.files.items()):
        folder, sep, _ = path.partition("/")
        if path in {"manifest.json", "pack_icon.png"} or path.lower().endswith(".mcpack"):
            continue
        if pack.kind == "resources" and (path in {
            "textures/item_texture.json", "textures/terrain_texture.json",
            "textures/flipbook_textures.json", "texts/languages.json",
        } or (folder == "textures" and path.endswith(".png"))
            or (folder == "texts" and path.endswith(".lang"))):
            continue
        expected = _TYPES.get(folder, ()) if sep and pack.kind == "data" else ()
        definition = _Definition(pack, path, _source(pack, path), expected[0] if expected else folder)
        if definition.is_structure:
            definition.kind = "structure"
            try:
                definition.id = structure_identifier(path)
            except InputError as exc:
                definition.reason = str(exc)
            yield definition
            continue
        if sep and pack.kind == "data" and folder in WORLD_KINDS.values() and path.endswith(".json"):
            read_world_definition(definition, raw, folder)
            yield definition
            continue
        try:
            if not path.endswith(".json") or (pack.kind == "data" and folder == "loot_tables"):
                raise InputError(f"unsupported {pack.kind} content: {folder}")
            document = read_definition_json(pack, path)
            _require(isinstance(document, dict), "definition must be an object")
            keys = sorted(key for key in document if key.startswith("minecraft:"))
            _require(len(keys) == 1, "expected exactly one minecraft definition type")
            key = keys[0]
            definition.kind = key.removeprefix("minecraft:")
            body = document[key]
            if isinstance(body, dict) and isinstance(body.get("description"), dict):
                id_ = body["description"].get("identifier")
                if _identifier(id_):
                    definition.id = id_
            _require(definition.kind in expected, f"unsupported definition type: {key}")
            definition.document, definition.body = document, body
            description = body.get("description") if isinstance(body, dict) else None
            definition.native_shape = definition.kind == "block" and (
                (isinstance(body, dict) and "permutations" in body)
                or (isinstance(description, dict) and bool(description.keys() & {"states", "traits"}))
            )
            envelope = {"format_version", key}
            if definition.native_shape:
                envelope.add("use_beta_features")
            _fields(document, envelope, "definition fields")
            version = document.get("format_version")
            _require(valid_definition_version(key, version), "unsupported definition format_version")
            _require(isinstance(body, dict), "definition body must be an object")
            fields = {"identifier"}
            if definition.kind in {"item", "block"}:
                fields.add("menu_category")
            if definition.native_shape:
                fields.update({"states", "traits"})
            description = _fields(description, fields, "description fields")
            _require(definition.id is not None and not definition.id.startswith("minecraft:"),
                     "expected a custom namespaced identifier")
            if "menu_category" in description:
                menu = _fields(description["menu_category"], {"category", "group", "is_hidden_in_commands"},
                               "menu category fields")
                _require(menu.get("category") in ("construction", "nature", "equipment", "items", "none"),
                         "unsupported menu category")
                if "group" in menu:
                    _require(isinstance(menu["group"], str), "menu category group must be a string")
                if "is_hidden_in_commands" in menu:
                    _require(isinstance(menu["is_hidden_in_commands"], bool),
                             "menu category is_hidden_in_commands must be a boolean")
                definition.menu_category = menu
        except InputError as exc:
            definition.reason = str(exc)
        yield definition


def _png(raw, path):
    message = f"invalid or unsupported static PNG: {path}"
    _require(raw.startswith(b"\x89PNG\r\n\x1a\n"), message)
    offset, stride, height = 8, 0, 0
    palette, ended = False, False
    compressed = []
    color = None
    while offset + 12 <= len(raw):
        length, kind = struct.unpack_from(">I4s", raw, offset)
        finish = offset + 12 + length
        _require(finish <= len(raw), message)
        chunk = memoryview(raw)[offset + 8:finish - 4]
        crc, = struct.unpack_from(">I", raw, finish - 4)
        _require(zlib.crc32(chunk, zlib.crc32(kind)) == crc, message)
        if offset == 8:
            _require(kind == b"IHDR" and length == 13, message)
            width, height, depth, color, compression, filtering, interlace = struct.unpack(">IIBBBBB", chunk)
            depths = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}
            _require(0 < width <= 1024 and 0 < height <= 1024 and depth in depths.get(color, ())
                     and (compression, filtering, interlace) == (0, 0, 0), message)
            channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color]
            stride = (width * channels * depth + 7) // 8 + 1
        elif kind == b"PLTE":
            _require(not palette and not compressed and color not in (0, 4)
                     and 0 < length <= 768 and length % 3 == 0, message)
            palette = True
        elif kind == b"IDAT":
            _require(not ended and (color != 3 or palette), message)
            compressed.append(chunk)
        elif kind == b"IEND":
            _require(length == 0 and finish == len(raw) and compressed, message)
            break
        else:
            _require(97 <= kind[0] <= 122 and kind not in (b"acTL", b"fcTL", b"fdAT"), message)
            ended = bool(compressed)
        offset = finish
    else:
        raise InputError(message)
    try:
        decoder = zlib.decompressobj()
        pixels = decoder.decompress(b"".join(compressed), stride * height + 1)
    except zlib.error as exc:
        raise InputError(message) from exc
    _require(decoder.eof and not decoder.unused_data and len(pixels) == stride * height
             and all(method <= 4 for method in pixels[::stride]), message)


class _Resources:
    def __init__(self):
        # A shared atlas/locale/PNG is parsed once regardless of how many entities use it.
        self.parsed = {}
        self.half_model_paths = {}
        self.half_texture_checks = {}
        self.explicit_locale_entries = {}

    def half_model_path(self, pack):
        if pack.uuid not in self.half_model_paths:
            paths = [p for p in pack.files if p.startswith("models/") and p.endswith(".json")]
            self.half_model_paths[pack.uuid] = paths[0] if len(paths) == 1 and paths[0].startswith("models/blocks/") else None
        return self.half_model_paths[pack.uuid]

    def half_texture_ok(self, pack, path, raw):
        key = (pack.uuid, path)
        if key not in self.half_texture_checks:
            self.half_texture_checks[key] = half_piece.uniform_opaque(raw)
        return self.half_texture_checks[key]

    def read(self, pack, path, parse=None):
        key = pack.uuid, path
        if key not in self.parsed:
            try:
                self.parsed[key] = (read_definition_json(pack, path) if parse is None
                                    else parse(pack.files[path]))
            except InputError as exc:
                self.parsed[key] = exc
        result = self.parsed[key]
        if isinstance(result, InputError):
            raise result
        return result

    def texture(self, packs, kind, key):
        prefix = "item" if kind == "item" else "terrain"
        atlas_path = f"textures/{prefix}_texture.json"
        candidates = []
        for pack in packs:
            if atlas_path in pack.files:
                doc = self.read(pack, atlas_path)
                _require(isinstance(doc, dict) and isinstance(doc.get("texture_data"), dict)
                         and doc.get("texture_name") == ("atlas.items" if kind == "item" else "atlas.terrain"),
                         f"invalid texture atlas: {atlas_path}")
                if key in doc["texture_data"]:
                    candidates.append((pack, doc["texture_data"][key]))
        _require(len(candidates) == 1, f"{'ambiguous' if candidates else 'unresolved'} texture key: {key}")
        pack, entry = candidates[0]
        entry = _fields(entry, {"textures"}, "texture entry fields")
        path = safe_path(_string(entry.get("textures"), "expected one static texture path"))
        _require(path.startswith("textures/"), "texture path must be under textures/")
        if not path.endswith(".png"):
            path += ".png"
        _require(path in pack.files, f"missing texture: {path}")
        if "textures/flipbook_textures.json" in pack.files:
            flipbooks = self.read(pack, "textures/flipbook_textures.json")
            _require(isinstance(flipbooks, list) and all(isinstance(row, dict) for row in flipbooks),
                     "invalid flipbook texture definitions")
            _require(not any(row.get("atlas_tile") == key for row in flipbooks), f"animated texture: {key}")
        self.read(pack, path, lambda raw: _png(raw, path))
        return path, pack.files[path]

    def _explicit_locale(self, pack, path):
        key = pack.uuid, path
        if key not in self.explicit_locale_entries:
            # Share validation with conventional names. Index the untrimmed
            # selected values separately so explicit names cannot lose style.
            self.read(pack, path, _language)
            entries = defaultdict(list)
            for line in pack.files[path].decode("utf-8-sig").splitlines():
                if line.strip() and not line.lstrip().startswith("#"):
                    label, _, text = line.partition("=")
                    entries[label.strip().casefold()].append((label, text))
            self.explicit_locale_entries[key] = entries
        return self.explicit_locale_entries[key]

    def explicit_item_names(self, packs, id_, component, format_version):
        """Resolve a plain item's explicit name without guessing locale fallback."""
        version = _COMPONENT_FORMAT.fullmatch(format_version)
        _require(version is not None and tuple(map(int, version.groups())) >= (20, 0),
                 "requires item format_version 1.20.0 or newer")
        shape = "expected an object with one nonempty string value"
        _require(isinstance(component, dict) and component.keys() == {"value"}, shape)
        value = component["value"]
        _require(isinstance(value, str) and 1 <= len(value) <= 128, shape)
        canonical = {f"item.{id_}", f"item.{id_}.name"}
        # Conventional names and explicit labels are not merged; do not invent
        # which source wins. One companion catalog owns the explicit mapping.
        candidates = []
        for pack in packs:
            paths = {p for p in pack.files if p.lower().startswith("texts/") and p.lower().endswith(".lang")}
            manifests = {p for p in pack.files if p.lower() == "texts/languages.json"}
            _require(not manifests or manifests == {"texts/languages.json"}, "case alias for languages.json")
            if manifests or paths:
                candidates.append((pack, paths))
        _require(len(candidates) <= 1, "multiple resource locale catalogs are ambiguous")
        locales = {}
        if candidates:
            (pack, paths), = candidates
            expected = {"texts/en_US.lang"}
            if "texts/languages.json" in pack.files:
                declared = self.read(pack, "texts/languages.json", read_json)
                message = "languages.json must declare unique locales including en_US"
                _require(isinstance(declared, list) and all(
                    isinstance(loc, str) and _LOCALE.fullmatch(loc) for loc in declared), message)
                _require("en_US" in declared and len(set(declared)) == len(declared), message)
                expected = {f"texts/{loc}.lang" for loc in declared}
            _require(paths == expected, "locale files must match the catalog exactly")
            related = {key.casefold() for key in canonical | {value}}
            for path in sorted(paths):
                table = self._explicit_locale(pack, path)
                near = [row for key in related for row in table.get(key, ())]
                _require(all(key.strip() == value for key, _ in near),
                         "conflicts with a conventional name or key alias")
                _require(all(key == value for key, _ in near), "whitespace alias for locale key")
                _require(len(near) <= 1, "duplicate display name locale key")
                locales[Path(path).stem] = near[0][1] if near else None
        if _AUTHORED_LABEL.fullmatch(value) and all(text is None for text in locales.values()):
            # English vanilla catalog at Mojang/bedrock-samples v1.26.60.5 has
            # no whitespace-bearing keys. Still refuse this shape as a literal
            # if the exact string exists as a key in a linked add-on catalog.
            return {"en_US": value}
        namespace = id_.partition(":")[0]
        owned = value in canonical or value.startswith((namespace + ".", namespace + ":"))
        _require(owned and _LOCAL_KEY.fullmatch(value), "expected a plain multiword label or an owned locale key")
        _require(bool(locales) and all(text is not None for text in locales.values()),
                 "locale key is missing in a declared locale")
        _require(all(1 <= len(text) <= 128 and text == text.strip()
                     and all(c == " " or unicodedata.category(c)[0] in "LMN" for c in text)
                     for text in locales.values()), "expected unformatted nonempty locale text")
        return locales

    def names(self, packs, kind, id_):
        keys = (f"item.{id_}", f"item.{id_}.name") if kind == "item" else (f"tile.{id_}.name",)
        names = {}
        for pack in packs:
            paths = sorted(path for path in pack.files if path.startswith("texts/") and path.endswith(".lang"))
            if "texts/languages.json" in pack.files:
                locales = self.read(pack, "texts/languages.json", read_json)
                _require(isinstance(locales, list) and all(isinstance(loc, str) and _LOCALE.fullmatch(loc)
                                                          for loc in locales), "invalid resource languages.json")
                paths = [f"texts/{loc}.lang" for loc in sorted(set(locales))]
            for path in paths:
                locale = path.removeprefix("texts/").removesuffix(".lang")
                _require(_LOCALE.fullmatch(locale) and path in pack.files, f"invalid locale file: {path}")
                values = self.read(pack, path, _language)
                matches = [key for key in keys if key in values]
                if matches:
                    key = matches[0]
                    _require(len(values[key]) == 1, f"duplicate locale key {locale}: {key}")
                    _require(locale not in names and len(matches) == 1, f"ambiguous name in locale {locale}: {id_}")
                    names[locale] = _string(values[key][0], f"empty name in locale {locale}: {id_}")
        return names


def _language(raw):
    values = {}
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeError as exc:
        raise InputError("locale file must be UTF-8") from exc
    for line in text.splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            key, equal, name = line.partition("=")
            _require(equal and bool(key.strip()), "invalid locale entry")
            values.setdefault(key.strip(), []).append(name.partition("\t#")[0].strip())
    return values


def _forced_item_glint(components, format_version):
    # Only the documented literal true, on the already-supported simple item subset.
    # In particular, Java false would suppress ordinary enchanted items' native foil.
    if components.get("minecraft:glint") is not True:
        return False
    if components.keys() - (_SIMPLE_ITEM_COMPONENTS | {"minecraft:glint"}):
        return False
    version = _COMPONENT_FORMAT.fullmatch(format_version)
    return version is not None and tuple(map(int, version.groups())) >= (20, 30)


def _entity(definition, packs, resources, *, same_id_placer=False, pack_closure=()):
    kind, body = definition.kind, definition.body
    fields = {"description", "components"}
    if definition.native_shape:
        fields.add("permutations")
    _fields(body, fields, f"{kind} fields")
    components = body.get("components")
    menu = definition.menu_category
    extra_menu = menu.keys() - {"category"}
    data = {"menu_category": menu.get("category"), **{f"menu_{key}": menu[key] for key in sorted(extra_menu)}}
    limitations = []
    equipment = block_plan = textures = names = None
    if kind == "item":
        _require(isinstance(components, dict), "components must be an object")
        if same_id_placer:
            _fields(components, {"minecraft:icon", "minecraft:max_stack_size", "minecraft:block_placer"}, "components")
            equipment = None
        else:
            equipment = plan_equipment(body)
        if equipment is not None and equipment.status == "manual":
            return definition.entry(reason="; ".join(equipment.reasons), manual=True)
        if equipment is not None and equipment.status == "not_applicable":
            equipment = None
            if _forced_item_glint(components, definition.document["format_version"]):
                data["glint"] = True
            else:
                _fields(components, _SIMPLE_ITEM_COMPONENTS | {_ITEM_DISPLAY_NAME}, "components")
                if _ITEM_DISPLAY_NAME in components:
                    try:
                        names = resources.explicit_item_names(packs, definition.id, components[_ITEM_DISPLAY_NAME],
                                                              definition.document["format_version"])
                    except InputError as exc:
                        return definition.entry(reason=f"{_ITEM_DISPLAY_NAME}: {exc}", manual=True)
        icon = components.get("minecraft:icon")
        if isinstance(icon, dict):
            icon = _fields(icon, {"textures"}, "icon fields")
            icon = _fields(icon.get("textures"), {"default"}, "icon textures").get("default")
        texture_key = _string(icon, "expected one default item icon")
        size = components.get("minecraft:max_stack_size", 64)
        _require(type(size) is int and 1 <= size <= 64, "max stack size must be an integer from 1 to 64")
        data["stack_size"] = equipment.stack_size if equipment is not None else size
        if equipment is not None:
            if equipment.durability is not None:
                limitations.append("Java durability capacity is emitted, but Bedrock wear hooks require manual implementation.")
            if equipment.slot is not None:
                limitations.append("Java equipment slot is emitted, but Bedrock worn visuals require manual implementation.")
    elif definition.native_shape:
        _require(isinstance(components, dict), "components must be an object")
        shape_body = {**body, "components": {key: value for key, value in components.items() if key != "minecraft:loot"}}
        half_texture = None
        if (body["description"].get("traits") == half_piece.TRAIT
                and isinstance(components.get("minecraft:geometry"), str)
                and components["minecraft:geometry"].startswith("geometry.")):
            try:
                if any(p.startswith("scripts/") for p in definition.pack.files):
                    raise InputError("non-merging half block: pack contains scripts")
                key, half_texture = half_piece.material(definition.document, packs, resources)
            except InputError as exc:
                return definition.entry(reason=str(exc), manual=True)
            block_plan = BlockPlan(definition.id, "half_piece", (key,))
            limitations.append("Only non-merging placement, geometry, outline and collision are mapped; native Bedrock parity is not verified.")
        else:
            block_plan = plan_block({**definition.document, "minecraft:block": shape_body})
        if block_plan.status == "manual":
            return definition.entry(reason=block_plan.reason, manual=True)
        resolved = ({block_plan.texture_keys[0]: half_texture} if half_texture is not None else
                    {key: resources.texture(packs, kind, key) for key in block_plan.texture_keys})
        textures = {key: raw for key, (_, raw) in resolved.items()}
        path, texture = resolved[block_plan.texture_keys[0]]
    elif isinstance(components, dict) and faced_cube.candidate(components.get("minecraft:material_instances")):
        paths, textures = faced_cube.resolve(definition.document, components, packs, resources,
                                              pack_closure=pack_closure)
        data.update(cube_face_textures=paths, runtime_validation="not_run")
        data.update(texture=paths["up"], names=resources.names(packs, kind, definition.id))
        return definition.entry(data=data, texture_bytes=textures["up"], textures=textures,
                                manual=True, limitations=(faced_cube.LIMITATION,))
    else:
        light_component = "minecraft:light_emission"
        _fields(components, {"minecraft:geometry", "minecraft:material_instances", "minecraft:loot",
                             light_component}, "components")
        if light_component in components:
            version = _COMPONENT_FORMAT.fullmatch(definition.document["format_version"])
            _require(version and tuple(map(int, version.groups())) >= (19, 40),
                     "minecraft:light_emission requires block format_version 1.19.40 or newer")
            light = components[light_component]
            _require(type(light) is int and 0 <= light <= 15,
                     "minecraft:light_emission must be an integer from 0 to 15")
            _require(not any(path.startswith("scripts/") for path in definition.pack.files),
                     "constant cube light is not supported in a pack with scripts")
            if light:
                data["light_emission"] = light
        geometry = components.get("minecraft:geometry")
        if isinstance(geometry, dict):
            geometry = _fields(geometry, {"identifier"}, "geometry fields").get("identifier")
        _require(geometry == "minecraft:geometry.full_block", "only full-block geometry is supported")
        materials = _fields(components.get("minecraft:material_instances"), {"*"}, "material instances")
        material = _fields(materials.get("*"), {"texture", "render_method"}, "material fields")
        _require(material.get("render_method") == "opaque", "only opaque block material is supported")
        texture_key = _string(material.get("texture"), "expected one block texture")
    if block_plan is None:
        path, texture = resources.texture(packs, kind, texture_key)
    data.update(texture=path, names=resources.names(packs, kind, definition.id) if names is None else names)
    return definition.entry(data=data, texture_bytes=texture, equipment=equipment, block_plan=block_plan,
                            textures=textures, manual=bool(limitations or extra_menu), limitations=tuple(limitations))


def _shaped_recipe(body, resolve_ingredient, resolve_result):
    _fields(body, {"description", "tags", "pattern", "key", "result", "unlock"}, "recipe fields")
    _require(body.get("tags") == ["crafting_table"], "only crafting_table recipes are supported")
    pattern = body.get("pattern")
    _require(isinstance(pattern, list) and 1 <= len(pattern) <= 3
             and all(isinstance(row, str) and 1 <= len(row) <= 3 for row in pattern)
             and len({len(row) for row in pattern}) == 1,
             "recipe pattern must be a nonempty rectangle up to 3x3")
    symbols = set("".join(pattern)) - {" "}
    _require(bool(symbols) and all(33 <= ord(symbol) <= 126 for symbol in symbols), "invalid recipe pattern symbols")
    key = body.get("key")
    _require(isinstance(key, dict) and key.keys() == symbols, "recipe keys must match pattern symbols")

    def resolve(entry, fields, label, resolver):
        id_ = _fields(entry, fields, label).get("item")
        _require(_identifier(id_), "invalid recipe item identifier")
        target = resolver(id_)
        _require(target is not None, f"unresolved recipe item: {id_}")
        return target

    ingredients = {symbol: resolve(key[symbol], {"item"}, "ingredient fields", resolve_ingredient)[0]
                   for symbol in sorted(key)}
    result, stack_limit = resolve(body.get("result"), {"item", "count"}, "result fields", resolve_result)
    count = body["result"].get("count", 1)
    _require(type(count) is int and 1 <= count <= stack_limit,
             "recipe count must be an integer from 1 to the result stack limit")
    # Java can try a mirrored pattern; Bedrock need not. Require an identical
    # mirrored grid for the new vanilla-ingredient subset. Existing custom
    # ingredients cannot use the reserved minecraft namespace.
    if any(identifier.startswith("minecraft:") for identifier in ingredients.values()):
        for row in pattern:
            resolved = tuple(ingredients.get(symbol) for symbol in row)
            _require(resolved == resolved[::-1], "shaped recipes with vanilla ingredients require horizontal symmetry")
    return {"pattern": pattern, "key": ingredients, "result": result, "count": count}


def _visible_item(entities, allowed, identifier):
    target = entities.get(identifier)
    if target is not None and target.pack_uuid in allowed:
        return target.id, target.data.get("stack_size", 64)
    return None


def _recipe(definition, custom_item, unsupported_placer):
    def crafting_item(identifier):
        return resolve_vanilla_item(identifier) or custom_item(identifier)

    def unlock_item(identifier):
        target = crafting_item(identifier)
        if target is None and (reason := unsupported_placer(identifier)) is not None:
            raise InputError(reason)
        return target

    kind, body = definition.kind, definition.body
    advancement = None
    document = definition.document
    if kind != "recipe_furnace" and "unlock" in body:
        advancement = recipe_unlock(definition.id, body["unlock"], unlock_item)
        if kind == "recipe_shapeless":
            document = {**document, "minecraft:recipe_shapeless": {
                key: value for key, value in body.items() if key != "unlock"
            }}
    if kind == "recipe_shaped":
        # Share known ingredient IDs with shapeless crafting, not its output rules.
        return definition.entry(data=_shaped_recipe(body, crafting_item, custom_item), recipe_advancement=advancement)
    _, payload = convert_recipe(document, crafting_item if kind == "recipe_shapeless" else custom_item)
    return definition.entry(data={}, recipe_json=payload, recipe_advancement=advancement)


def _resolve_loot(definitions, entries, entities, visible, resources):
    # A drop can refer to its owning block item, or to another block with its own loot.
    # Validate against the provisional registrations, then propagate failed registrations.
    dependents, failures, tables = defaultdict(list), deque(), set()
    for index, entry in entries.items():
        if entry.reason is not None or entry.kind != "block":
            continue
        definition = definitions[index]
        components = definition.body["components"]
        if "minecraft:loot" not in components:
            continue
        packs = visible[entry.pack_uuid]
        allowed = {pack.uuid for pack in packs}
        dependencies = set()

        def resolve_item(identifier):
            target = _visible_item(entities, allowed, identifier)
            if target is not None:
                dependencies.add(identifier)
            return target

        def resolve_table(path):
            candidates = [pack for pack in packs if pack.kind == "data" and path in pack.files]
            tables.update((pack.uuid, path) for pack in candidates)
            _require(len(candidates) <= 1, f"ambiguous loot table: {path}")
            if candidates:
                return resources.read(candidates[0], path)
            return None

        try:
            loot = convert_block_loot(components["minecraft:loot"], resolve_table, resolve_item)
        except InputError as exc:
            entries[index] = definition.entry(reason=str(exc))
            failures.append(entry.id)
        else:
            entries[index] = replace(entry, loot_json=loot)
            for identifier in dependencies:
                dependents[identifier].append(index)

    while failures:
        identifier = failures.popleft()
        del entities[identifier]
        for index in dependents[identifier]:
            entry = entries[index]
            if entry.reason is None:
                entries[index] = definitions[index].entry(reason=f"unresolved item: {identifier}")
                failures.append(entry.id)
    return tables


def _plan_structures(definitions, structures, entries, closures, issues, rotation):
    blocks = defaultdict(list)
    for index, entry in entries.items():
        definition = definitions[index]
        if (entry.kind == "block" and entry.id is not None and definition.pack.kind == "data"
                and definition.path.startswith("blocks/")):
            blocks[entry.id].append(entry)
    conflicts = conflicting_structures(
        definitions[index].id for index in structures
        if definitions[index].id is not None and not issues[definitions[index].pack.uuid]
    )
    for index in structures:
        definition = definitions[index]
        uuid = definition.pack.uuid
        reason = "; ".join(issues[uuid]) or definition.reason
        if reason is None and definition.id in conflicts:
            reason = f"conflicting Java structure output: {definition.id}"
        if reason is not None:
            entries[index] = definition.entry(reason=reason, data=structure_data(rotation))
            continue

        def lookup_block(identifier):
            candidates = blocks.get(identifier, ())
            visible = [entry for entry in candidates if entry.pack_uuid in closures[uuid]]
            if not visible:
                reason = "block is not visible through manifest dependencies" if candidates else "no block definition"
                return None, f"{identifier}: {reason}"
            # Duplicate IDs are rejected during entity planning, even across packs.
            return visible[0], None

        entries[index] = definition.entry(**plan_structure(definition.pack.files[definition.path], rotation, lookup_block))


def _same_id_target(definition):
    if (definition.kind != "item" or not definition.path.startswith("items/")
            or not isinstance(definition.body, dict)):
        return None
    components = definition.body.get("components")
    placer = components.get("minecraft:block_placer") if isinstance(components, dict) else None
    if isinstance(placer, dict) and placer.get("block") == definition.id:
        return placer
    return None


def _placer_reason(identifier, reason):
    return f"unsupported same-ID block placer: {identifier}: {reason}"


def _plan_placers(definitions, by_id, issues, visible, resources, entries, entities):
    pairs, failed = {}, {}
    for (recipe, identifier), indices in by_id.items():
        if recipe:
            continue
        explicit = [index for index in indices if _same_id_target(definitions[index]) is not None]
        if not explicit:
            continue
        item_index = explicit[0]
        item = definitions[item_index]
        item_packs = {definitions[index].pack.uuid for index in explicit}
        if len(indices) == 1:
            reason = item.reason or "no same-ID block declaration"
            if not issues[item.pack.uuid]:
                entries[item_index] = item.entry(reason=_placer_reason(identifier, reason))
        elif len(indices) != 2 or len(explicit) != 1 or not any(definitions[i].kind == "block" for i in indices):
            reason = "ambiguous declarations"
        else:
            block_index = next(index for index in indices if index != item_index)
            block = definitions[block_index]
            uuid = item.pack.uuid
            if block.pack.uuid != uuid:
                reason = "block and item must belong to the same behavior pack"
            elif issues[uuid]:
                reason = "; ".join(issues[uuid])
            else:
                linked = [pack for pack in visible[uuid] if pack.kind == "resources"]
                try:
                    _require(block.reason is None, block.reason)
                    _require(item.reason is None, item.reason)
                    _require(_same_id_target(item).keys() == {"block"}, "expected only a block target")
                    _require(not block.native_shape, "only stateless full blocks are supported")
                    block_entry = _entity(block, linked, resources, pack_closure=visible[uuid])
                    item_entry = _entity(item, linked, resources, same_id_placer=True)
                except InputError as exc:
                    reason = str(exc)
                    failure = _placer_reason(identifier, reason)
                    entries[block_index] = block.entry(reason=failure)
                    entries[item_index] = item.entry(reason=failure)
                else:
                    stack = item_entry.data["stack_size"]
                    entries[block_index] = replace(block_entry, placer_stack_size=stack)
                    entries[item_index] = entities[identifier] = replace(item_entry, placer_stack_size=stack)
                    pairs[identifier] = block_index, item_index
                    continue
        failed[identifier] = item_packs, _placer_reason(identifier, reason)
    return pairs, failed


def _plan_entries(definitions, closures, issues, by_id, visible, resources, rotation):
    entries, entities, recipes, structures, world = {}, {}, [], [], []
    pairs, failed_placers = _plan_placers(definitions, by_id, issues, visible, resources, entries, entities)
    for index, definition in enumerate(definitions):
        if index in entries:
            continue
        if definition.is_world:
            world.append(index)
            continue
        if definition.is_structure:
            structures.append(index)
            continue
        pack_uuid = definition.pack.uuid
        recipe = definition.kind.startswith("recipe_")
        try:
            _require(definition.reason is None, definition.reason)
            _require(not issues[pack_uuid], "; ".join(issues[pack_uuid]))
            _require(len(by_id.get((recipe, definition.id), ())) == 1, f"duplicate identifier: {definition.id}")
            if recipe:
                recipes.append(index)
                continue
            linked = [pack for pack in visible[pack_uuid] if pack.kind == "resources"]
            entry = _entity(definition, linked, resources, pack_closure=visible[pack_uuid])
            if entry.reason is None:
                entities[entry.id] = entry
        except InputError as exc:
            entry = definition.entry(reason=str(exc))
        entries[index] = entry

    tables = _resolve_loot(definitions, entries, entities, visible, resources)
    for identifier, (block_index, item_index) in pairs.items():
        block = entries[block_index]
        if block.reason is not None:
            reason = _placer_reason(identifier, block.reason)
            entries[block_index] = definitions[block_index].entry(reason=reason)
            entries[item_index] = definitions[item_index].entry(reason=reason)
            failed_placers[identifier] = {block.pack_uuid}, reason
    _plan_structures(definitions, structures, entries, closures, issues, rotation)
    plan_world(definitions, world, entries, closures, issues)
    for index in recipes:
        definition = definitions[index]
        allowed = closures[definition.pack.uuid]

        def unsupported_placer(identifier):
            packs, reason = failed_placers.get(identifier, ((), None))
            return reason if allowed.intersection(packs) else None

        try:
            entry = _recipe(definition, lambda id_: _visible_item(entities, allowed, id_), unsupported_placer)
        except InputError as exc:
            entry = definition.entry(reason=str(exc))
        entries[index] = entry
    return entries, tables


def plan_addon(path: str | Path, *, rotation: int = 0) -> Plan:
    """Read, inventory and validate a local add-on without writing any files."""
    if type(rotation) is not int or rotation not in (0, 90, 180, 270):
        raise InputError("rotation must be 0, 90, 180, or 270 degrees")
    return plan_packs(read_addon(path), rotation=rotation)


def plan_packs(packs: tuple[Pack, ...], *, rotation: int = 0) -> Plan:
    """Plan the already validated snapshot returned by read_addon."""
    closures, issues = _dependencies(packs)
    definitions = [definition for pack in packs for definition in _definitions(pack)]
    by_id = defaultdict(list)
    for index, definition in enumerate(definitions):
        if (definition.id is not None and definition.pack.kind == "data"
                and definition.kind != "entity" and not definition.is_structure and not definition.is_world):
            # The dedicated mob fragment checks cross-family conflicts without
            # letting an unsupported mob invalidate an unrelated block/item.
            by_id[definition.kind.startswith("recipe_"), definition.id].append(index)
    visible = {uuid: [pack for pack in packs if pack.uuid in allowed] for uuid, allowed in closures.items()}
    resources = _Resources()
    entries, tables = _plan_entries(definitions, closures, issues, by_id, visible, resources, rotation)
    inventory = tuple(entries[index] for index, definition in enumerate(definitions)
                      if (definition.pack.uuid, definition.path) not in tables)
    blockers = eligibility.script_blockers(packs, visible)
    affected = {index: entry for index, entry in entries.items()
                if blockers and entry.pack_uuid in blockers
                and (entry.pack_uuid, definitions[index].path) not in tables}
    diagnoses = {}
    if affected:
        # Recheck the same graph once, sharing parsed inputs and keeping conditional payloads out of Plan.planned.
        static_issues = eligibility.declarative_issues(issues, blockers)
        static_entries, _ = _plan_entries(definitions, closures, static_issues, by_id, visible, resources,
                                           rotation)
        diagnoses = {(entry.pack_uuid, entry.source): eligibility.individual_report(static_entries[index])
                     for index, entry in affected.items()}
    plan = Plan(packs, inventory, issues, blockers, diagnoses)
    if blockers:
        from .consume_fragment import plan_consumption
        plan = plan_consumption(plan)
    return plan_single_mob(plan)
