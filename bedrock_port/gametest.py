"""Render server GameTests for a converted Fabric 26.3 project."""
import json

from .planner import Plan


GAMETEST_ROOT = "src/generated/gametest"
GAMETEST_MOD_ID = "bedrock_port_gametest"
_ENTRYPOINT = "bedrockport.gametest.GeneratedGameTests"

_JAVA = """\
package bedrockport.gametest;

import java.util.ArrayList;
import java.util.function.Consumer;
import net.fabricmc.api.ModInitializer;
import net.minecraft.core.BlockPos;
import net.minecraft.core.Registry;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.core.registries.Registries;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.resources.Identifier;
import net.minecraft.resources.ResourceKey;
import net.minecraft.world.item.Item;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.crafting.CraftingInput;
import net.minecraft.world.item.crafting.Recipe;
import net.minecraft.world.item.crafting.RecipeType;
import net.minecraft.world.level.block.Block;

public final class GeneratedGameTests implements ModInitializer {
    @Override
    public void onInitialize() {
%s
    }

    private static void register(String path, Consumer<GameTestHelper> check) {
        var function = Identifier.fromNamespaceAndPath("%s", path);
        Registry.register(BuiltInRegistries.TEST_FUNCTION, function, check);
    }

    private static Item item(GameTestHelper test, String id) {
        return BuiltInRegistries.ITEM.getOptional(Identifier.parse(id))
                .orElseThrow(() -> test.assertionException("Missing item " + id));
    }

    private static void checkItem(GameTestHelper test, String id, int stackSize) {
        var stack = new ItemStack(item(test, id));
        test.assertValueEqual(stack.getMaxStackSize(), stackSize, "Stack limit for " + id);
        test.succeed();
    }

    private static void checkBlock(GameTestHelper test, String id) {
        var block = BuiltInRegistries.BLOCK.getOptional(Identifier.parse(id))
                .orElseThrow(() -> test.assertionException("Missing block " + id));
        var item = item(test, id);
        var pos = new BlockPos(1, 1, 1);
        test.setBlock(pos, block);
        test.assertBlockPresent(block, pos);
        var level = test.getLevel();
        var absolute = test.absolutePos(pos);
        var drops = Block.getDrops(level.getBlockState(absolute), level, absolute, null, null, ItemStack.EMPTY);
        test.assertValueEqual(drops.size(), 1, "Drop stacks for " + id);
        test.assertTrue(drops.getFirst().is(item), "Wrong dropped item for " + id);
        test.assertValueEqual(drops.getFirst().getCount(), 1, "Drop count for " + id);
        test.succeed();
    }

    private static void checkRecipe(GameTestHelper test, String id, int width, int height,
                                    String resultId, int expectedCount, String... ingredients) {
        var stacks = new ArrayList<ItemStack>(ingredients.length);
        for (var ingredient : ingredients) {
            stacks.add(ingredient == null ? ItemStack.EMPTY : new ItemStack(item(test, ingredient)));
        }
        var input = CraftingInput.of(width, height, stacks);
        var level = test.getLevel();
        var key = ResourceKey.<Recipe<?>>create(Registries.RECIPE, Identifier.parse(id));
        var manager = level.getServer().getRecipeManager();
        var match = manager.getRecipeFor(RecipeType.CRAFTING, input, level, key)
                .orElseThrow(() -> test.assertionException("No recipe matched the input for " + id));
        test.assertValueEqual(match.id(), key, "Matched recipe for " + id);
        var result = match.value().assemble(input);
        test.assertTrue(result.is(item(test, resultId)), "Wrong recipe result for " + id);
        test.assertValueEqual(result.getCount(), expectedCount, "Recipe result count for " + id);
        test.succeed();
    }
}
"""


def gametest_files(plan: Plan) -> dict[str, bytes]:
    """Return project-relative sources and resources for the separate GameTest mod."""
    files = {}
    registrations = []

    def resource(path, data):
        files[f"{GAMETEST_ROOT}/resources/{path}"] = (
            json.dumps(data, indent=2, sort_keys=True) + "\n").encode()

    resource("fabric.mod.json", {"schemaVersion": 1, "id": GAMETEST_MOD_ID, "version": "1.0.0",
        "name": "Bedrock Port GameTests", "environment": "server", "entrypoints": {"main": [_ENTRYPOINT]},
        "depends": {"bedrock_port_generated": "*", "fabric-gametest-api-v1": "*"}})

    for entry in sorted(plan.planned, key=lambda entry: (entry.kind, entry.id)):
        test_path = f"{entry.kind}/{entry.id.replace(':', '/')}"
        data = entry.data
        if entry.kind == "item":
            call = f'checkItem(test, "{entry.id}", {data["stack_size"]})'
        elif entry.kind == "block":
            call = f'checkBlock(test, "{entry.id}")'
        else:  # recipe_shaped
            rows = data["pattern"]
            ingredients = ", ".join(
                "null" if symbol == " " else f'"{data["key"][symbol]}"'
                for row in rows for symbol in row)
            call = (f'checkRecipe(test, "{entry.id}", {len(rows[0])}, {len(rows)}, '
                    f'"{data["result"]}", {data["count"]}, {ingredients})')
        registrations.append(f'        register("{test_path}", test -> {call});')
        resource(f"data/{GAMETEST_MOD_ID}/test_instance/{test_path}.json", {
            "type": "minecraft:function", "function": f"{GAMETEST_MOD_ID}:{test_path}",
            "environment": "minecraft:default", "structure": "fabric-gametest-api-v1:empty", "max_ticks": 20,
        })

    java_path = _ENTRYPOINT.replace(".", "/")
    files[f"{GAMETEST_ROOT}/java/{java_path}.java"] = (
        _JAVA % ("\n".join(registrations), GAMETEST_MOD_ID)).encode()
    return files
