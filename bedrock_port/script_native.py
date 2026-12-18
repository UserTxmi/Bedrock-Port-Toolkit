"""Opt-in Fabric generation from a static consumption proof and source snapshot."""
from hashlib import sha256
import re
import struct

from . import entity_native, script_java
from .generator import _BUILD, _SETTINGS, _json
from .ownership import GENERATED, PREVIEW_MARKER
from .planner import _identifier
from .reader import InputError, read_addon, read_definition_json, safe_path
from .script_patterns import _PAIR_IDS
from .script_report import analyze_script_packs


# Direct V2 item binding layouts evidenced by the public fixture and the sealed pilot.
_DIRECT_ITEM_VERSIONS = ("1.21.100", "1.26.0")
_TAG = re.compile(r"[A-Za-z0-9_:.+-]{1,255}")
_FOOD_COMPONENTS = {"minecraft:food", "minecraft:use_animation", "minecraft:use_modifiers", "minecraft:max_stack_size"}


def _java_float(value):
    return struct.unpack(">f", struct.pack(">f", value))[0]


def _food(document, path, component):
    if document.get("format_version") not in _DIRECT_ITEM_VERSIONS:
        raise InputError(f"{path}: unsupported item format_version for direct custom components")
    item = document["minecraft:item"]
    if set(document) != {"format_version", "minecraft:item"} or set(item) != {"description", "components"}:
        raise InputError(f"{path}: unsupported item definition fields")
    description = item["description"]
    if description.keys() - {"identifier", "menu_category"}:
        raise InputError(f"{path}: unsupported item description fields")
    if "menu_category" in description:
        menu = description["menu_category"]
        if (not isinstance(menu, dict) or menu.keys() - {"category", "group", "is_hidden_in_commands"}
                or menu.get("category") not in ("construction", "nature", "equipment", "items", "none")
                or ("group" in menu and not isinstance(menu["group"], str))
                or ("is_hidden_in_commands" in menu and type(menu["is_hidden_in_commands"]) is not bool)):
            raise InputError(f"{path}: unsupported item menu_category")
    fields = item["components"]
    if "minecraft:custom_components" in fields:
        raise InputError(f"{path}: minecraft:custom_components is not supported with a direct custom component binding")
    if fields[component] != {}:
        raise InputError(f"{path}: the selected component must have empty binding parameters")
    food = fields.get("minecraft:food")
    use = fields.get("minecraft:use_modifiers")

    def number(value, low, high):
        return type(value) in {int, float} and low <= value <= high

    if (not isinstance(food, dict) or food.keys() - {"nutrition", "saturation_modifier", "can_always_eat"}
            or not isinstance(use, dict) or use.keys() != {"use_duration", "movement_modifier"}
            or fields.get("minecraft:use_animation") != "eat"):
        raise InputError(f"{path}: expected plain food, eat animation and explicit use duration and movement")
    nutrition = food.get("nutrition")
    # Not a Bedrock default: absence forces a synthetic carrier. Its neutral
    # saturation keeps the local callback test decoupled from unknown food data.
    saturation_unknown = "saturation_modifier" not in food
    saturation = food.get("saturation_modifier", 0)
    always_edible = food.get("can_always_eat", False)
    duration, movement = use["use_duration"], use["movement_modifier"]
    stack_size = fields.get("minecraft:max_stack_size", 64)
    if (type(nutrition) is not int or not 0 <= nutrition <= 20 or not number(saturation, 0, 20)
            or type(always_edible) is not bool or not number(duration, 0.05, 60)
            or not number(movement, 0, 1) or type(stack_size) is not int or not 1 <= stack_size <= 64):
        raise InputError(f"{path}: food or use values are outside the native subset")
    use_ticks = duration * 20
    if int(use_ticks) != use_ticks:
        raise InputError(f"{path}: use duration must be a whole number of ticks")
    if int(_java_float(_java_float(duration) * 20)) != use_ticks:
        raise InputError(f"{path}: use duration cannot be represented exactly in Java ticks")
    if any(value and not _java_float(value) for value in (saturation, movement)):
        raise InputError(f"{path}: saturation or movement underflows Java float precision")
    extra = sorted(fields.keys() - _FOOD_COMPONENTS - {component})
    if "menu_category" in description:
        extra.append("description.menu_category")
    return {
        "nutrition": nutrition, "saturation_modifier": saturation, "always_edible": always_edible,
        "duration": duration, "use_ticks": int(use_ticks), "movement_modifier": movement, "stack_size": stack_size,
    }, extra, saturation_unknown


def _opcode(pattern, *, allow_pair=False):
    guards = pattern["guards"]
    tag = guards[1].get("tag") if len(guards) == 2 else None
    valid = guards == [{"op": "source_valid"}]
    tagged = isinstance(tag, str) and _TAG.fullmatch(tag) and guards == [
        {"op": "source_valid"}, {"op": "source_has_tag", "tag": tag},
    ]
    action = pattern["action"]
    if not isinstance(action, dict):
        raise InputError("mechanic has unsupported action")
    if pattern["trigger"] == "item_finished_consuming" and action.get("op") == "source_add_status_effect_pair":
        if not allow_pair:
            raise InputError("the ordered player effect pair is standalone-only; this route cannot emit it")
        actions = action.get("actions")
        if (set(action) != {"op", "actions"} or guards != [{"op": "source_valid"}, {"op": "source_is_player"}]
                or not isinstance(actions, list) or len(actions) != 2
                or not all(isinstance(entry, dict) and isinstance(entry.get("effect"), str) for entry in actions)
                or {entry["effect"] for entry in actions} != _PAIR_IDS):
            raise InputError("unsupported player effect pair operands or guards")
        return (None, *_operands(actions[0]), _operands(actions[1]))
    if pattern["trigger"] != "item_finished_consuming" or not (valid or tagged):
        raise InputError("mechanic has unsupported trigger or guards")
    return (tag, *_operands(action))


def _operands(action):
    if not isinstance(action, dict) or set(action) != {"op", "effect", "duration_ticks", "amplifier", "show_particles"}:
        raise InputError("mechanic has unsupported status effect operands")
    effect = script_java.EFFECTS.get(action["effect"]) if isinstance(action["effect"], str) else None
    ticks, amplifier, particles = action["duration_ticks"], action["amplifier"], action["show_particles"]
    if (action["op"] != "source_add_status_effect" or effect is None or type(ticks) is not int
            or not 1 <= ticks <= 20_000_000 or type(amplifier) is not int or not 0 <= amplifier <= 255
            or (particles is not None and type(particles) is not bool)):
        raise InputError("mechanic has unsupported status effect operands")
    return effect, ticks, amplifier, particles is not False


def _project_files(report, mod, java):
    package = f"bedrockport.{mod}"
    resources = f"{GENERATED}/resources"
    namespace, name = report["generated_item"].split(":")
    assets = f"{resources}/assets/{namespace}"
    partial = report["status"] == "partial"
    model = f"{namespace}:item/{name}"
    return {
        PREVIEW_MARKER: b"Bedrock Port Toolkit native script mechanic\n",
        "mechanic-report.json": _json(report),
        "build.gradle": (_BUILD.replace("bedrock_port_generated { sourceSet", f"{mod} {{ sourceSet")
                          + "\ntasks.named('runGameTest') { enabled = false }\n").encode(),
        "settings.gradle": _SETTINGS.encode(),
        f"{GENERATED}/java/{package.replace('.', '/')}/MechanicMod.java": java.encode(),
        f"{resources}/fabric.mod.json": _json({
            "schemaVersion": 1, "id": mod, "version": "1.0.0",
            "name": "Bedrock Partial Consumption Probe" if partial else "Bedrock Native Consumption Mechanic",
            "environment": "*", "entrypoints": {"main": [f"{package}.MechanicMod"]},
            "depends": {"minecraft": "26.3", "java": ">=25", "fabricloader": ">=0.20.1", "fabric-api": "*"},
        }),
        f"{assets}/items/{name}.json": _json({"model": {"type": "minecraft:model", "model": model}}),
        f"{assets}/models/item/{name}.json": _json({"parent": "minecraft:item/generated",
                                                    "textures": {"layer0": "minecraft:item/cookie"}}),
        f"{assets}/lang/en_us.json": _json({f"item.{namespace}.{name}": "Partial Consumption Probe" if partial else name}),
    }


def resolve_mechanic(packs, report, item, component, *, partial=False, allow_pair=False):
    """Validate a binding against this snapshot. Never emits files or enables partial by default."""
    for label, identifier in (("item", item), ("component", component)):
        if not _identifier(identifier) or identifier.startswith("minecraft:"):
            raise InputError(f"expected an exact custom {label} ID")
    definitions = [(pack, definition) for pack in report["packs"] for definition in pack["items"]
                   if definition["id"] == item]
    if len(definitions) != 1:
        raise InputError(f"expected exactly one item definition for {item}")
    record, definition = definitions[0]
    patterns = [pattern for pack in report["packs"] for pattern in pack["patterns"]
                if pattern["component_id"] == component]
    if len(patterns) != 1:
        raise InputError(f"expected exactly one recognized registration for {component}")
    pattern = patterns[0]
    selections = [row for row in pattern["selectors"] if row["item"] == item and row["component"] == component]
    if len(selections) != 1 or selections[0]["status"] not in {"eligible", "partial"}:
        raise InputError(f"no unambiguous supported binding of {component} to {item}")
    selected = selections[0]
    version = record["module_dependencies"].get("@minecraft/server")
    if not isinstance(version, str) or not re.fullmatch(r"2\.[0-9]+\.[0-9]+", version):
        raise InputError("mechanic requires a stable @minecraft/server 2.x declaration")
    pack, = (pack for pack in packs if pack.uuid == record["uuid"])
    item_path, script_path = definition["path"], pattern["path"]
    food, extra, saturation_unknown = _food(read_definition_json(pack, item_path), item_path, component)
    opcode = _opcode(pattern, allow_pair=allow_pair)
    pending = list(selected["pending"])
    if saturation_unknown:
        pending.append("unproven-source-saturation")
    if extra:
        pending.append("unsupported-item-components-or-metadata")
    if len(record["patterns"]) != 1:
        pending.append("other-registered-mechanics")
    if pending and not partial:
        raise InputError("mechanic is partial; generation requires --partial")
    mod = "bpt_mechanic_" + sha256(f"{item}/{component}".encode()).hexdigest()[:32]
    generated_item = f"{mod}:partial_consumption_probe" if pending else item
    namespace, name = generated_item.split(":")
    # Validate constructed filesystem leaves before any directories are created.
    safe_path(namespace)
    safe_path(name + ".json")
    limitations = ["No original visuals, acquisition, or whole-addon conversion.",
                   "Only server players are supported; effect stacking follows native Java rules."]
    if pending:
        limitations.append("Synthetic carrier isolates only the selected local completion branch.")
    if saturation_unknown:
        limitations.append("Synthetic carrier saturation is zero; this is not a Bedrock default or parity claim.")
    output = {
        "status": "partial" if pending else "complete", "generated_item": generated_item, "original_item": item,
        "component": component, "mod_id": mod, "runtime_validation": "not_run", "pending": pending,
        "limitations": limitations, "unsupported_item_fields": extra, "food": food,
        "mechanic": pattern,
        "input": {"pack_uuid": pack.uuid, "pack_source": pack.source, "api_version": version,
                  "manifest_sha256": sha256(pack.files["manifest.json"]).hexdigest(),
                  "item_path": item_path, "item_sha256": sha256(pack.files[item_path]).hexdigest(),
                  "script_path": script_path, "script_sha256": sha256(pack.files[script_path]).hexdigest(),
                  "binding": selected},
        "metrics": report["metrics"] | {"mechanics_emitted": 1, "mechanics_fully_translated": int(not pending),
                                       "mechanics_partially_translated": int(bool(pending)),
                                       "elements_unlocked": int(not pending)},
    }
    return output, opcode


def generate_mechanic(input_path, output_path, item, component, partial=False):
    """Generate a complete supported mechanic or an explicitly isolated branch."""
    root = entity_native._output(input_path, output_path)
    packs = read_addon(input_path)
    output, opcode = resolve_mechanic(packs, analyze_script_packs(packs), item, component, partial=partial, allow_pair=True)
    mod = output["mod_id"]
    namespace, name = output["generated_item"].split(":")
    java = script_java.source(f"bedrockport.{mod}", namespace, name, output["food"], *opcode)
    files = _project_files(output, mod, java)
    entity_native._output(input_path, root)
    entity_native._materialize(root, files)
    return output
