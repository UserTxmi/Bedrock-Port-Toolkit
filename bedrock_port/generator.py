"""Render the planner's supported subset as a standalone Fabric project."""
import json
from pathlib import Path

from .biome_native import biome_resources, custom_rule_resources
from . import faced_cube, half_piece
from .block_rules import render_registration, render_resources
from .consume_fragment import CONSUMPTION_JAVA, CONSUMPTION_PACKAGE, ConsumptionEntry
from .custom_biomes import CustomBiomePlan, CustomBiomeRulePlan
from .equipment import render_equipment_item_model, render_equipment_registration
from .gametest import (GAMETEST_MOD_ID, GAMETEST_ROOT, RECIPE_TYPES, equipment_payload,
                       gametest_files, generated_id, recipe_payload)
from .mob_fragment import fragment_files, mob_layout
from .ownership import GENERATED, RUNTIME_HELPERS, worldgen_id, write_project
from .planner import _identifier
from .reader import InputError
from .resource_locations import block_loot_location
from .structure_gametest import structure_id
from .world_composition import CompositionPlan
from .template_native import TEMPLATE_TYPE
from .template_placement import TemplatePlacementPlan
from .world_features import FeatureTranslation
from .world_rules import FeatureRulePlan, _identifier as _worldgen_identifier


_SETTINGS = """\
pluginManagement {
    repositories {
        maven { url = 'https://maven.fabricmc.net/' }
        mavenCentral()
        gradlePluginPortal()
    }
}

rootProject.name = 'bedrock-port-generated'
"""

_BUILD = f"""\
plugins {{
    id 'net.fabricmc.fabric-loom' version '1.19.6'
}}

version = '1.0.0'

repositories {{
    maven {{ url = 'https://maven.fabricmc.net/' }}
    mavenCentral()
}}

java {{
    toolchain.languageVersion = JavaLanguageVersion.of(25)
}}

fabricApi.configureTests {{
    createSourceSet = true
    modId = '{GAMETEST_MOD_ID}'
    enableClientGameTests = false
}}

sourceSets.main {{
    java.srcDir '{GENERATED}/java'
    resources.srcDir '{GENERATED}/resources'
}}

sourceSets {{
    gametest {{
        java.setSrcDirs(['{GAMETEST_ROOT}/java'])
        resources.setSrcDirs(['{GAMETEST_ROOT}/resources'])
    }}
}}

loom {{
    mods {{
        bedrock_port_generated {{ sourceSet sourceSets.main }}
    }}
    runs {{
        gameTest {{
            systemProperties.put('fabric-api.gametest.filter', '{GAMETEST_MOD_ID}:*')
            systemProperties.put('fabric-api.gametest.report-file',
                    layout.buildDirectory.file('test-results/gameTest/results.xml').map {{ it.asFile.absolutePath }})
        }}
    }}
}}

def fabricApiVersion = '0.167.0+26.3'
dependencies {{
    minecraft 'com.mojang:minecraft:26.3'
    implementation 'net.fabricmc:fabric-loader:0.20.1'
    implementation("net.fabricmc.fabric-api:fabric-api:${{fabricApiVersion}}") {{
        exclude group: 'net.fabricmc.fabric-api', module: 'fabric-client-gametest-api-v1'
        exclude group: 'net.fabricmc.fabric-api', module: 'fabric-gametest-api-v1'
    }}
    gametestRuntimeOnly fabricApi.module('fabric-gametest-api-v1', fabricApiVersion)
}}
"""

_MAIN = """\
package bedrockport.generated;

import java.util.function.Function;
import net.fabricmc.api.ModInitializer;
%simport net.minecraft.core.Registry;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.core.registries.Registries;
import net.minecraft.resources.Identifier;
import net.minecraft.resources.ResourceKey;
import net.minecraft.world.entity.EquipmentSlot;
import net.minecraft.world.entity.EquipmentSlotGroup;
import net.minecraft.world.entity.ai.attributes.AttributeModifier;
import net.minecraft.world.entity.ai.attributes.Attributes;
import net.minecraft.world.item.BlockItem;
import net.minecraft.world.item.Item;
import net.minecraft.world.item.component.ItemAttributeModifiers;
import net.minecraft.world.level.block.Block;
import net.minecraft.world.level.block.state.BlockBehaviour;

public final class GeneratedMod implements ModInitializer {
    @Override
    public void onInitialize() {
%s
    }

    private static void registerItem(String namespace, String name, int stackSize) {
        var id = Identifier.fromNamespaceAndPath(namespace, name);
        var key = ResourceKey.create(Registries.ITEM, id);
        var item = new Item(new Item.Properties().setId(key).stacksTo(stackSize));
        Registry.register(BuiltInRegistries.ITEM, key, item);
    }

%s    private static void registerBlock(String namespace, String name) {
        registerBlock(namespace, name, key -> new Block(BlockBehaviour.Properties.of().setId(key)));
    }

    private static void registerBlock(String namespace, String name, Function<ResourceKey<Block>, Block> factory) {
        registerBlock(namespace, name, factory, 0);
    }

    private static void registerBlock(String namespace, String name, int placerStackSize) {
        registerBlock(namespace, name, key -> new Block(BlockBehaviour.Properties.of().setId(key)), placerStackSize);
    }

    private static void registerBlock(String namespace, String name, Function<ResourceKey<Block>, Block> factory,
                                      int placerStackSize) {
        var id = Identifier.fromNamespaceAndPath(namespace, name);
        var blockKey = ResourceKey.create(Registries.BLOCK, id);
        var block = factory.apply(blockKey);
        Registry.register(BuiltInRegistries.BLOCK, blockKey, block);
        var itemKey = ResourceKey.create(Registries.ITEM, id);
        var properties = new Item.Properties().setId(itemKey);
        var item = new BlockItem(block, placerStackSize == 0
                ? properties.useBlockDescriptionPrefix() : properties.stacksTo(placerStackSize));
        item.registerBlocks(Item.BY_BLOCK, item);
        Registry.register(BuiltInRegistries.ITEM, itemKey, item);
    }
}
"""


_GLINT_REGISTRATION = """\
    private static void registerGlintItem(String namespace, String name, int stackSize) {
        var id = Identifier.fromNamespaceAndPath(namespace, name);
        var key = ResourceKey.create(Registries.ITEM, id);
        var properties = new Item.Properties().setId(key).stacksTo(stackSize)
                .component(DataComponents.ENCHANTMENT_GLINT_OVERRIDE, true);
        Registry.register(BuiltInRegistries.ITEM, key, new Item(properties));
    }

"""


def _json(value):
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode("utf-8")


_WORLDGEN_IMPORTS = """\
import net.fabricmc.fabric.api.biome.v1.BiomeModifications;
import net.fabricmc.fabric.api.biome.v1.BiomeSelectors;
import net.minecraft.tags.TagKey;
import net.minecraft.world.level.levelgen.GenerationStep;
"""


def _validate_rule(identifier, rule):
    error = f"invalid placed feature plan: {identifier}"
    if (not isinstance(rule, FeatureRulePlan) or rule.status != "planned" or rule.id != identifier
            or not isinstance(rule.placed_feature, dict) or rule.feature_id != rule.placed_feature.get("feature")
            or not isinstance(rule.placed_feature.get("placement"), list)
            or rule.dimension != "minecraft:overworld"
            or rule.generation_step not in ("UNDERGROUND_ORES", "VEGETAL_DECORATION")):
        raise InputError(error)
    try:
        _worldgen_identifier(rule.feature_id, error)
        if isinstance(rule, CustomBiomeRulePlan):
            if not isinstance(rule.biome_ids, tuple) or not rule.biome_ids or rule.biome_selector is not None:
                raise ValueError(error)
            for biome in rule.biome_ids:
                _worldgen_identifier(biome, error, placed=True)
            if tuple(sorted(set(rule.biome_ids))) != rule.biome_ids:
                raise ValueError(error)
        elif isinstance(rule.biome_selector, str):
            _worldgen_identifier(rule.biome_selector.removeprefix("#"), error)
        else:
            raise ValueError(error)
    except ValueError as exc:
        raise InputError(error) from exc


def _attach_feature(identifier, rule):
    tag = rule.biome_selector.startswith("#")
    biome = rule.biome_selector.removeprefix("#")
    selector = (f'BiomeSelectors.tag(TagKey.create(Registries.BIOME, Identifier.parse("{biome}")))' if tag
                else f'BiomeSelectors.includeByKey(ResourceKey.create(Registries.BIOME, Identifier.parse("{biome}")))')
    # This limits biome eligibility, not the dimensions where the modified biome can be reused.
    return (f'        BiomeModifications.addFeature(BiomeSelectors.foundInOverworld().and({selector}), '
            f'GenerationStep.Decoration.{rule.generation_step}, '
            f'ResourceKey.create(Registries.PLACED_FEATURE, Identifier.parse("{identifier}")));')


def _project_files(entries):
    files = {"settings.gradle": _SETTINGS.encode(), "build.gradle": _BUILD.encode()}
    item_registrations = []
    consumption = []
    has_glint = False
    block_registrations = []
    feature_attachments = []
    worldgen_registrations = []
    mob_registration = []
    blocks = {}
    template_paths = {}
    languages = {}
    walls = []

    def asset(path, value):
        path = f"{GENERATED}/resources/{path}"
        if path in files:
            raise InputError(f"conflicting generated path: {path!r}")
        files[path] = value

    def resource(path, value):
        asset(path, _json(value))

    manifest = {"schemaVersion": 1, "id": "bedrock_port_generated",
        "version": "1.0.0", "name": "Bedrock Port Generated", "environment": "*",
        "entrypoints": {"main": ["bedrockport.generated.GeneratedMod"]},
        "depends": {"minecraft": "26.3", "java": ">=25", "fabricloader": ">=0.20.1"}}
    entries = sorted(entries, key=lambda entry: (entry.kind, entry.id))
    mob_count = sum(entry.kind == "entity" for entry in entries)
    if mob_count > 2:
        raise InputError("ordinary conversion supports at most one static pair")
    paired_mobs = mob_count == 2
    for entry in entries:
        kind = entry.kind
        if kind == "entity":
            package, _ = mob_layout(entry.id, paired=paired_mobs)
            for path, raw in fragment_files(entry.mob, entry.id, paired=paired_mobs).items():
                project_path = f"{GENERATED}/{path}"
                if project_path in files:
                    raise InputError(f"conflicting generated mob path: {project_path!r}")
                files[project_path] = raw
            mob_registration.append(f"        new {package}.PreviewMod().onInitialize();")
            manifest["entrypoints"].setdefault("client", []).append(f"{package}.PreviewClient")
            manifest["depends"]["fabric-api"] = "*"
            continue
        if kind == "structure":
            namespace, name = structure_id(entry.id)
            if not isinstance(entry.structure_nbt, bytes) or not entry.structure_nbt:
                raise InputError(f"missing Java structure NBT: {entry.id}")
            asset(f"data/{namespace}/structure/{name}.nbt", entry.structure_nbt)
            continue
        if kind == "biome":
            worldgen_id(entry.id)
            biome = getattr(entry, "custom_biome", None)
            if (not isinstance(biome, CustomBiomePlan) or biome.status != "planned"
                    or biome.id != entry.id or not isinstance(biome.payload, dict)):
                raise InputError(f"invalid custom biome plan: {entry.id}")
            for path, value in biome_resources(biome).items():
                resource(path, value)
            continue
        if kind in ("world_feature", "feature_rule"):
            namespace, name = worldgen_id(entry.id)
            if kind == "world_feature":
                feature = entry.world_feature
                if (not isinstance(feature, (FeatureTranslation, CompositionPlan)) or feature.status != "automatic"
                        or feature.identifier != entry.id or not isinstance(feature.configured_feature, dict)):
                    raise InputError(f"invalid configured feature plan: {entry.id}")
                runtime = getattr(feature, "runtime", None)
                feature_type = feature.configured_feature.get("type")
                expected = RUNTIME_HELPERS.get(feature_type) if isinstance(feature_type, str) else None
                if (runtime != (expected[0] if expected else None)
                        or (feature_type == TEMPLATE_TYPE and not isinstance(feature, TemplatePlacementPlan))):
                    raise InputError(f"invalid configured feature runtime: {entry.id}")
                if expected is not None:
                    registered_runtime, helper = expected
                    if helper not in files:
                        files[helper] = registered_runtime.java_source.encode()
                        worldgen_registrations.append(f"        {registered_runtime.registration}")
                resource(f"data/{namespace}/worldgen/feature/{name}.json", feature.configured_feature)
                if feature_type == TEMPLATE_TYPE:
                    if feature.template_id != feature.configured_feature.get("template"):
                        raise InputError(f"invalid template reference for configured feature: {entry.id}")
                    template_namespace, template_name = structure_id(feature.template_id)
                    template_paths[feature.template_id] = (
                        f"{GENERATED}/resources/data/{template_namespace}/structure/{template_name}.nbt")
            else:
                rule = entry.world_rule
                _validate_rule(entry.id, rule)
                if isinstance(rule, CustomBiomeRulePlan):
                    for path, value in custom_rule_resources(rule).items():
                        resource(path, value)
                else:
                    feature_attachments.append(_attach_feature(entry.id, rule))
                    resource(f"data/{namespace}/worldgen/placed_feature/{name}.json", rule.placed_feature)
            continue
        namespace, name = generated_id(entry.id)
        data = entry.data
        if kind == "recipe_shaped" or kind in RECIPE_TYPES:
            if kind == "recipe_shaped":
                recipe = {"type": "minecraft:crafting_shaped", "pattern": data["pattern"], "key": data["key"],
                          "result": {"id": data["result"], "count": data["count"]}}
            else:
                recipe = recipe_payload(entry)
            resource(f"data/{namespace}/recipe/{name}.json", recipe)
            advancement = getattr(entry, "recipe_advancement", None)
            if advancement is not None:
                resource(f"data/{namespace}/advancement/recipes/{name}.json", advancement)
            continue
        if kind not in ("item", "block"):
            raise InputError(f"unsupported planned kind: {kind}")

        assets = f"assets/{namespace}"
        model = f"{namespace}:{kind}/{name}"
        if isinstance(entry, ConsumptionEntry):
            if not consumption:
                item_registrations.append(f"        new {CONSUMPTION_PACKAGE}.MechanicMod().onInitialize();")
            consumption.append((namespace, name, data["food"], *entry.opcode))
            resource(f"{assets}/items/{name}.json", {"model": {"type": "minecraft:model", "model": model}})
            resource(f"{assets}/models/item/{name}.json",
                     {"parent": "minecraft:item/generated", "textures": {"layer0": "minecraft:item/cookie"}})
            languages.setdefault((namespace, "en_us"), {})[f"item.{namespace}.{name}"] = name
            continue
        block_plan = getattr(entry, "block_plan", None) if kind == "block" else None
        cube_faces = data.get("cube_face_textures") if kind == "block" else None
        if cube_faces is not None and (block_plan is not None or "light_emission" in data):
            raise InputError(f"conflicting six-face cube payload: {entry.id}")
        placer_stack_size = getattr(entry, "placer_stack_size", None)
        if placer_stack_size is not None and (type(placer_stack_size) is not int or not 1 <= placer_stack_size <= 64):
            raise InputError(f"invalid block placer stack size: {entry.id}")
        if block_plan is None:
            if kind == "item" or placer_stack_size is None:
                resource(f"{assets}/items/{name}.json", {"model": {"type": "minecraft:model", "model": model}})
            if cube_faces is None:
                asset(f"{assets}/textures/{kind}/{name}.png", entry.texture_bytes)
        if kind == "item":
            equipment = equipment_payload(entry)
            item_model = None
            if equipment is None:
                if placer_stack_size is None:
                    glint = data.get("glint") is True
                    has_glint |= glint
                    method = "registerGlintItem" if glint else "registerItem"
                    item_registrations.append(f'        {method}("{namespace}", "{name}", {data["stack_size"]});')
            else:
                item_registrations.append(render_equipment_registration(equipment))
                item_model = render_equipment_item_model(equipment)
            if item_model is None:
                item_model = (f"{assets}/models/item/{name}.json", {"parent": "minecraft:item/generated",
                    "textures": {"layer0": model}})
            resource(*item_model)
        else:
            base = None
            registration = f'        registerBlock("{namespace}", "{name}"'
            if block_plan is None:
                light = data.get("light_emission", 0)
                if type(light) is not int or not 0 <= light <= 15:
                    raise InputError(f"invalid cube light emission: {entry.id}")
                if light:
                    registration += (", blockKey -> new Block(BlockBehaviour.Properties.of()"
                                     f".setId(blockKey).lightLevel(state -> {light}))")
                if placer_stack_size is not None:
                    registration += f", {placer_stack_size}"
                resource(f"{assets}/blockstates/{name}.json", {"variants": {"": {"model": model}}})
                if cube_faces is None:
                    definition = {"parent": "minecraft:block/cube_all", "textures": {"all": model}}
                else:
                    definition, face_assets = faced_cube.model_and_assets(
                        namespace, name, cube_faces, getattr(entry, "textures", None))
                    for path, raw in face_assets.items():
                        asset(path, raw)
                resource(f"{assets}/models/block/{name}.json", definition)
            else:
                if (block_plan.status != "planned" or block_plan.id != entry.id
                        or block_plan.family not in ("pillar", "slab", "stairs", "wall", "half_piece")):
                    raise InputError(f"invalid block plan: {entry.id}")
                if block_plan.family == "half_piece":
                    files[f"{GENERATED}/java/{half_piece.SOURCE}"] = half_piece.JAVA
                base = block_plan.base_block
                if block_plan.family == "stairs" and not _identifier(base):
                    raise InputError(f"unresolved stair base: {base}")
                registration += ", blockKey -> " + render_registration(block_plan)
                textures = getattr(entry, "textures", None) or {}
                refs = {}
                for index, key in enumerate(block_plan.texture_keys):
                    # The atlas key selects bytes, never a generated path or identifier.
                    location = f"block/{'pillar_end/' if index else ''}{name}"
                    if not isinstance(textures.get(key), bytes) or not textures[key]:
                        raise InputError(f"missing block texture: {entry.id}")
                    refs[key] = f"{namespace}:{location}"
                    asset(f"{assets}/textures/{location}.png", textures[key])
                for path, value in render_resources(block_plan, refs).items():
                    if path == "data/minecraft/tags/block/walls.json":
                        walls.extend(value["values"])
                    else:
                        resource(path, value)
            blocks[entry.id] = base, registration + ");"
            loot = getattr(entry, "loot_json", None)
            if loot is None:
                loot = {"type": "minecraft:block", "pools": [{"rolls": 1,
                    "entries": [{"type": "minecraft:item", "name": entry.id}],
                    "conditions": [{"condition": "minecraft:survives_explosion"}]}]}
            _, path = block_loot_location(entry.id)
            resource(path, loot)
        for locale, translation in data["names"].items():
            languages.setdefault((namespace, locale.lower()), {})[f"{kind}.{namespace}.{name}"] = translation

    if consumption:
        from . import script_java

        if len(consumption) == 1:
            source = script_java.source(CONSUMPTION_PACKAGE, *consumption[0])
        elif len(consumption) == 2 and consumption[0][:2] != consumption[1][:2]:
            source = script_java.pair_source(CONSUMPTION_PACKAGE, consumption)
        else:
            raise InputError("expected one or two distinct proven consumption registrations")
        files[f"{GENERATED}/{CONSUMPTION_JAVA}"] = source.encode()

    for identifier, path in template_paths.items():
        if path not in files:
            raise InputError(f"missing Java structure NBT: {identifier}")

    # Base blocks must already be registered when the stair constructor reads their state.
    # Iterate sorted entries in passes to support dependency chains without recursing on input.
    registered = set()
    for base, _ in blocks.values():
        if base is not None and base not in blocks:
            raise InputError(f"unresolved stair base: {base}")
    pending = blocks
    while pending:
        deferred = {}
        for identifier, (base, registration) in pending.items():
            if base is not None and base not in registered:
                deferred[identifier] = (base, registration)
            else:
                block_registrations.append(registration)
                registered.add(identifier)
        if len(deferred) == len(pending):
            raise InputError(f"cyclic stair base: {next(iter(deferred))}")
        pending = deferred
    if walls:
        resource("data/minecraft/tags/block/walls.json", {"replace": False, "values": sorted(walls)})
    for (namespace, locale), translations in languages.items():
        resource(f"assets/{namespace}/lang/{locale}.json", translations)
    resource("fabric.mod.json", manifest)
    imports = "import net.minecraft.core.component.DataComponents;\n" if has_glint else ""
    if feature_attachments:
        imports += _WORLDGEN_IMPORTS
    files[f"{GENERATED}/java/bedrockport/generated/GeneratedMod.java"] = (
        _MAIN % (imports,
                 "\n".join(worldgen_registrations + block_registrations + item_registrations
                           + mob_registration + feature_attachments),
                 _GLINT_REGISTRATION if has_glint else "")).encode()
    return files


def convert_addon(plan, source, output):
    """Render the complete plan before writing and report only successful emissions."""
    if Path(output).exists():
        for entry in plan.entries:
            if entry.kind == "structure" and (entry.data or {}).get("block_position_data") == "malformed":
                raise InputError(f"malformed block position data in {entry.source}: {entry.reason}; "
                                 "output was not changed")
    planned = plan.planned
    files = _project_files(planned)
    structure_placements = {}
    files.update(gametest_files(plan, structure_placements=structure_placements))
    write_project(source, output, files)
    return {"inventory": plan.report(),
            "counts": {"planned": len(planned), "emitted": len(planned),
                       "unsupported": len(plan.entries) - len(planned)},
            "emitted": [{"type": entry.kind, "id": entry.id,
                         **({"limitations": list(entry.limitations)} if getattr(entry, "limitations", ()) else {}),
                         **({"placement_validation": structure_placements[entry.id]}
                            if entry.kind == "structure" else {})}
                        for entry in planned]}
