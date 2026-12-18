"""Export an inert consumption-body artifact without changing native selection."""
from dataclasses import asdict
from hashlib import sha256
import json
import re

from .entity_native import _materialize, _output
from .generator import _json
from .planner import _identifier
from .reader import InputError, read_addon, read_definition_json, safe_path
from .script_analysis import MAX_MODULES
from .script_native import _food, _opcode
from .script_registration import _inspect_module
from .script_report import analyze_script_packs


_ADAPTER = b"""\
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.resources.Identifier;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.effect.MobEffectInstance;

/** For a manually wired 26.3 server probe only; does not register a callback or item. */
public final class ConsumptionProbeAdapter {
    private ConsumptionProbeAdapter() {}

    /** Call only after the selected probe item finishes its use, on the authoritative server. */
    public static void afterCompletedUse(ServerPlayer source) {
        boolean valid = source != null && source.isAlive() && !source.isRemoved();
        var effect = ConsumptionCallback.evaluate(valid, tag -> source.entityTags().contains(tag));
        if (effect.isEmpty()) return;
        var action = effect.get();
        var type = BuiltInRegistries.MOB_EFFECT.get(Identifier.parse(action.id())).orElseThrow();
        source.addEffect(new MobEffectInstance(type, action.ticks(), action.amplifier(), false,
                                               action.showParticles(), action.showParticles()));
    }
}
"""


def _fragment(action, tag, ticks, amplifier, particles):
    # _opcode checked the tag alphabet, known effect and numeric operands.
    guard = "sourceValid" if tag is None else f"sourceValid && hasTag.test({json.dumps(tag)})"
    return f'''\
import java.util.Optional;
import java.util.function.Predicate;

/** Local onConsume body only. The caller supplies the original trigger and the event source's state. */
public final class ConsumptionCallback {{
    private ConsumptionCallback() {{}}

    public record Effect(String id, int ticks, int amplifier, boolean showParticles) {{}}

    public static Optional<Effect> evaluate(boolean sourceValid, Predicate<String> hasTag) {{
        if ({guard}) {{
            return Optional.of(new Effect({json.dumps(action["effect"])}, {ticks}, {amplifier}, {str(particles).lower()}));
        }}
        return Optional.empty();
    }}
}}
'''.encode("utf-8")


def _source_selector(source):
    if source is None:
        return None
    path, separator, line = source.rpartition(":")
    if not separator or not path or not re.fullmatch(r"[1-9][0-9]{0,8}", line):
        raise InputError("expected --source PACK_RELATIVE_PATH:LINE")
    return safe_path(path), int(line)


def _select_body(pack, component, source):
    paths = [source[0]] if source else sorted(p for p in pack.files if p.lower().endswith((".js", ".mjs")))
    if len(paths) > MAX_MODULES:
        raise InputError("local script search exceeds the module limit; use --source PACK_RELATIVE_PATH:LINE")
    matches, unproved = [], False
    for path in paths:
        if path not in pack.files or not path.lower().endswith((".js", ".mjs")):
            continue
        module = _inspect_module(pack.files[path])
        if module.failure is not None:
            unproved = True
            continue
        for site in module.sites:
            if site.component == component and (source is None or source[1] == site.span.line):
                matches.append((path, site, module.imports))
    if len(matches) > 1 and source is None:
        raise InputError(f"multiple locally proven callbacks for {component}; use --source PACK_RELATIVE_PATH:LINE")
    if len(matches) != 1:
        raise InputError(f"expected exactly one locally proven callback for {component}")
    if source is None and unproved:
        raise InputError("local callback uniqueness is unproved; use --source PACK_RELATIVE_PATH:LINE")
    return matches[0]


def export_callback(input_path, output_path, item, component, source=None):
    """Select checked local source from the item pack, not from native selectors."""
    root = _output(input_path, output_path)
    for label, identifier in (("item", item), ("component", component)):
        if not _identifier(identifier) or identifier.startswith("minecraft:"):
            raise InputError(f"expected an exact custom {label} ID")
    source = _source_selector(source)
    packs = read_addon(input_path)
    analysis = analyze_script_packs(packs)
    definitions = [(record, row) for record in analysis["packs"] for row in record["items"] if row["id"] == item]
    if len(definitions) != 1:
        raise InputError(f"expected exactly one item definition for {item}")
    record, definition = definitions[0]
    bindings = [row for row in definition["bindings"] if row["component"] == component]
    if len(bindings) != 1 or bindings[0]["form"] != "direct" or not bindings[0]["valid"]:
        raise InputError(f"expected exactly one valid direct binding of {component} to {item}")
    api = record["module_dependencies"].get("@minecraft/server")
    if not isinstance(api, str) or not re.fullmatch(r"2\.[0-9]+\.[0-9]+", api):
        raise InputError("callback export requires a stable @minecraft/server 2.x declaration")
    pack = next(pack for pack in packs if pack.uuid == record["uuid"])
    item_path = definition["path"]
    document = read_definition_json(pack, item_path)
    _, extra, saturation_unknown = _food(document, item_path, component)
    path, site, imports = _select_body(pack, component, source)
    pattern = asdict(site.pattern)
    tag, _, ticks, amplifier, particles = _opcode(pattern, allow_pair=False)
    unresolved = [{"code": "registration-and-reachability",
                   "detail": "Verify pack loading, registration uniqueness and dispatch separately; a local definition is not runtime evidence."}]
    if tag is not None:
        unresolved.append({"code": "external-tag-producer", "tag": tag,
                           "detail": "The body reads this tag; nothing here produces it or proves when it is present."})
    fields = document["minecraft:item"]["components"]
    co_bindings = []
    for row in definition["bindings"]:
        if row is bindings[0]:
            continue
        co_binding = {key: row[key] for key in ("component", "form", "pointer", "line", "column", "valid")}
        if row["form"] == "direct":
            co_binding["parameters"] = fields[row["component"]]
            extra.remove(row["component"])
        co_bindings.append(co_binding)
    if co_bindings:
        unresolved.append({"code": "other-item-bindings", "detail": "Co-binding behavior and execution order are not ported."})
    if saturation_unknown:
        unresolved.append({"code": "unproven-source-saturation", "detail": "No saturation value was declared; no default is inferred."})
    if extra:
        unresolved.append({"code": "unsupported-item-components-or-metadata", "fields": extra})
    report = {
        "status": "artifact-only", "native_eligible": False, "runtime_validation": "not_run",
        "selection": {"item": item, "component": component, "path": item_path,
                      "sha256": sha256(pack.files[item_path]).hexdigest(),
                      "binding": {key: bindings[0][key] for key in ("pointer", "line", "column")},
                      "co_bindings": co_bindings, "format_version": document["format_version"],
                      "original_components": {key: fields[key] for key in (
                          "minecraft:food", "minecraft:use_animation", "minecraft:use_modifiers", "minecraft:max_stack_size"
                      ) if key in fields}},
        "source": {"pack_uuid": pack.uuid, "pack_source": pack.source, "path": path, "api_version": api,
                   "sha256": sha256(pack.files[path]).hexdigest(),
                   "manifest_sha256": sha256(pack.files["manifest.json"]).hexdigest(),
                   "spans": pattern["spans"], "conditional_registration_site": site.conditional,
                   "side_effect_imports": [{"specifier": name, "span": asdict(span)} for name, span in imports],
                   "selection": "explicit-source" if source else "unique-proven-local-definition"},
        "callback": {"trigger": pattern["trigger"], "guards": pattern["guards"], "action": pattern["action"],
                     "input": "The original onConsume event's source: validity and, when required, tag membership.",
                     "output": "No action or one status effect request for that same source."},
        "unresolved": unresolved,
        "diagnostics": [dict(row, pack_uuid=related["uuid"]) for related in analysis["packs"]
                        if related is record or related["uuid"] in record["dependencies"]
                        for row in related["diagnostics"]],
        "metrics": {"callback_artifacts_exported": 1, "mechanics_emitted": 0, "mechanics_fully_translated": 0,
                    "mechanics_partially_translated": 0, "elements_unlocked": 0, "behaviors_verified_in_game": 0},
    }
    files = {"ConsumptionCallback.java": _fragment(pattern["action"], tag, ticks, amplifier, particles),
             "ConsumptionProbeAdapter.java": _ADAPTER, "callback-report.json": _json(report)}
    _output(input_path, root)
    _materialize(root, files)
    return report
