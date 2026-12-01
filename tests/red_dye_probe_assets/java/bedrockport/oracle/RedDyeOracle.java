package bedrockport.oracle;

import java.util.Collections;
import java.util.function.Consumer;
import net.fabricmc.api.ModInitializer;
import net.minecraft.core.Registry;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.core.registries.Registries;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.resources.Identifier;
import net.minecraft.resources.ResourceKey;
import net.minecraft.world.item.Item;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.Items;
import net.minecraft.world.item.crafting.CraftingInput;
import net.minecraft.world.item.crafting.Recipe;
import net.minecraft.world.item.crafting.ShapelessRecipe;

public final class RedDyeOracle implements ModInitializer {
    @Override
    public void onInitialize() {
        // Authored from the fixture contract, not from the emitted recipe or generated tests.
        register("modern_result", test -> check(test, "modern", 1, "red_dye", 1));
        register("legacy_count", test -> check(test, "legacy", 2, "red_dye", 2));
        register("black_control", test -> check(test, "black", 3, "black_dye", 1));
        register("nonmatching_input", RedDyeOracle::nonmatch);
        register("invalid_metadata_absent", test -> {
            var manager = test.getLevel().getServer().getRecipeManager();
            test.assertTrue(manager.byKey(key("invalid_metadata")).isEmpty(),
                    "Invalid legacy data=true was registered as a recipe");
            test.succeed();
        });
    }

    private static void register(String path, Consumer<GameTestHelper> test) {
        Registry.register(BuiltInRegistries.TEST_FUNCTION,
                Identifier.fromNamespaceAndPath("bedrock_port_gametest", "red_dye_oracle/" + path), test);
    }

    private static ResourceKey<Recipe<?>> key(String name) {
        return ResourceKey.create(Registries.RECIPE, Identifier.fromNamespaceAndPath("red_dye_probe", name));
    }

    private static ShapelessRecipe recipe(GameTestHelper test, String name) {
        var loaded = test.getLevel().getServer().getRecipeManager().byKey(key(name))
                .orElseThrow(() -> test.assertionException("Missing recipe: " + name)).value();
        if (loaded instanceof ShapelessRecipe shapeless) return shapeless;
        throw test.assertionException("Expected a shapeless recipe: " + name);
    }

    private static CraftingInput input(Item item, int slots) {
        return CraftingInput.of(slots, 1, Collections.nCopies(slots, new ItemStack(item)));
    }

    private static Item vanillaItem(GameTestHelper test, String path) {
        var id = Identifier.fromNamespaceAndPath("minecraft", path);
        return BuiltInRegistries.ITEM.getOptional(id)
                .orElseThrow(() -> test.assertionException("Missing vanilla item: " + id));
    }

    private static void check(GameTestHelper test, String name, int slots, String expected, int count) {
        var recipe = recipe(test, name);
        var input = input(vanillaItem(test, "black_dye"), slots);
        test.assertTrue(recipe.matches(input, test.getLevel()), "Black-dye input did not match " + name);
        var result = recipe.assemble(input);
        test.assertTrue(result.is(vanillaItem(test, expected)), "Wrong result item for " + name);
        test.assertValueEqual(result.getCount(), count, "Wrong result count for " + name);
        test.succeed();
    }

    private static void nonmatch(GameTestHelper test) {
        var level = test.getLevel();
        for (String name : new String[]{"modern", "legacy", "black"}) {
            var recipe = recipe(test, name);
            int slots = switch (name) { case "modern" -> 1; case "legacy" -> 2; default -> 3; };
            test.assertTrue(!recipe.matches(input(Items.INK_SAC, slots), level), "Ink sac matched " + name);
            test.assertTrue(!recipe.matches(CraftingInput.EMPTY, level), "Empty input matched " + name);
        }
        test.succeed();
    }
}
