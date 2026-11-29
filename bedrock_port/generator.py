"""Render the planner's supported subset as a standalone Fabric project."""
import json

from .gametest import GAMETEST_MOD_ID, GAMETEST_ROOT, gametest_files
from .ownership import GENERATED, write_project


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

import net.fabricmc.api.ModInitializer;
import net.minecraft.core.Registry;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.core.registries.Registries;
import net.minecraft.resources.Identifier;
import net.minecraft.resources.ResourceKey;
import net.minecraft.world.item.BlockItem;
import net.minecraft.world.item.Item;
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

    private static void registerBlock(String namespace, String name) {
        var id = Identifier.fromNamespaceAndPath(namespace, name);
        var blockKey = ResourceKey.create(Registries.BLOCK, id);
        var block = new Block(BlockBehaviour.Properties.of().setId(blockKey));
        Registry.register(BuiltInRegistries.BLOCK, blockKey, block);
        var itemKey = ResourceKey.create(Registries.ITEM, id);
        var item = new BlockItem(block, new Item.Properties().setId(itemKey).useBlockDescriptionPrefix());
        item.registerBlocks(Item.BY_BLOCK, item);
        Registry.register(BuiltInRegistries.ITEM, itemKey, item);
    }
}
"""


def _json(value):
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _project_files(entries):
    files = {"settings.gradle": _SETTINGS.encode(), "build.gradle": _BUILD.encode()}
    registrations = []
    languages = {}

    def resource(path, value):
        files[f"{GENERATED}/resources/{path}"] = _json(value)

    resource("fabric.mod.json", {"schemaVersion": 1, "id": "bedrock_port_generated",
        "version": "1.0.0", "name": "Bedrock Port Generated", "environment": "*",
        "entrypoints": {"main": ["bedrockport.generated.GeneratedMod"]},
        "depends": {"minecraft": "26.3", "java": ">=25", "fabricloader": ">=0.20.1"}})
    for entry in sorted(entries, key=lambda entry: (entry.kind, entry.id)):
        namespace, name = entry.id.split(":")
        data = entry.data
        if entry.kind == "recipe_shaped":
            resource(f"data/{namespace}/recipe/{name}.json", {"type": "minecraft:crafting_shaped",
                "pattern": data["pattern"], "key": data["key"],
                "result": {"id": data["result"], "count": data["count"]}})
            continue

        kind = entry.kind
        assets = f"assets/{namespace}"
        model = f"{namespace}:{kind}/{name}"
        resource(f"{assets}/items/{name}.json", {"model": {"type": "minecraft:model", "model": model}})
        files[f"{GENERATED}/resources/{assets}/textures/{kind}/{name}.png"] = entry.texture_bytes
        if kind == "item":
            registrations.append(f'        registerItem("{namespace}", "{name}", {data["stack_size"]});')
            resource(f"{assets}/models/item/{name}.json", {"parent": "minecraft:item/generated",
                "textures": {"layer0": model}})
        else:
            registrations.append(f'        registerBlock("{namespace}", "{name}");')
            resource(f"{assets}/blockstates/{name}.json", {"variants": {"": {"model": model}}})
            resource(f"{assets}/models/block/{name}.json", {"parent": "minecraft:block/cube_all",
                "textures": {"all": model}})
            resource(f"data/{namespace}/loot_table/blocks/{name}.json", {"type": "minecraft:block", "pools": [{
                "rolls": 1, "entries": [{"type": "minecraft:item", "name": entry.id}],
                "conditions": [{"condition": "minecraft:survives_explosion"}]}]})
        for locale, translation in data["names"].items():
            languages.setdefault((namespace, locale.lower()), {})[f"{kind}.{namespace}.{name}"] = translation

    for (namespace, locale), translations in languages.items():
        resource(f"assets/{namespace}/lang/{locale}.json", translations)
    files[f"{GENERATED}/java/bedrockport/generated/GeneratedMod.java"] = (
        _MAIN % "\n".join(registrations)).encode()
    return files


def convert_addon(plan, source, output):
    """Render the complete plan before writing and report only successful emissions."""
    planned = plan.planned
    files = _project_files(planned)
    files.update(gametest_files(plan))
    write_project(source, output, files)
    return {"inventory": plan.report(),
            "counts": {"planned": len(planned), "emitted": len(planned),
                       "unsupported": len(plan.entries) - len(planned)},
            "emitted": [{"type": entry.kind, "id": entry.id} for entry in planned]}
