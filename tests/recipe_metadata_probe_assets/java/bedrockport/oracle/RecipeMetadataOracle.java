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
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.item.Item;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.Items;
import net.minecraft.world.item.crafting.CraftingInput;
import net.minecraft.world.item.crafting.Recipe;
import net.minecraft.world.item.crafting.RecipeManager;
import net.minecraft.world.item.crafting.ShapelessRecipe;
import net.minecraft.world.item.crafting.display.RecipeDisplayEntry;

public final class RecipeMetadataOracle implements ModInitializer {
    private static final String PROBE = "recipe_metadata_probe";
    private static final String FOREIGN = "recipe_metadata_foreign";

    @Override
    public void onInitialize() {
        register("unrelated", test -> verifyInventory(test, item(test, "minecraft", "red_dye"), false, false));
        register("custom_alternative_only", test -> verifyInventory(test, item(test, PROBE, "input"), true, true));
        register("vanilla_alternative_only", test -> verifyInventory(test, item(test, "minecraft", "black_dye"), false, true));
        register("group_and_result", RecipeMetadataOracle::verifyGroups);
    }

    private static void register(String name, Consumer<GameTestHelper> test) {
        Registry.register(BuiltInRegistries.TEST_FUNCTION,
                Identifier.fromNamespaceAndPath("bedrock_port_gametest", "recipe_metadata_oracle/" + name), test);
    }

    private static Item item(GameTestHelper test, String namespace, String name) {
        var id = Identifier.fromNamespaceAndPath(namespace, name);
        return BuiltInRegistries.ITEM.getOptional(id).orElseThrow(() -> test.assertionException("Missing item: " + id));
    }

    private static ResourceKey<Recipe<?>> key(String namespace, String name) {
        return ResourceKey.create(Registries.RECIPE, Identifier.fromNamespaceAndPath(namespace, name));
    }

    private static void verifyInventory(GameTestHelper test, Item item, boolean single, boolean alternatives) {
        // Each named case logs in a fresh mock ServerPlayer with a distinct UUID and empty inventory.
        ServerPlayer player = test.makeMockServerPlayerInLevel();
        try {
            test.assertTrue(player.getInventory().isEmpty(), "Fresh player inventory was not empty");
            verifyKnowledge(test, player, false, false);
            player.getInventory().setItem(0, new ItemStack(item));
            // Drive the same inventory-menu listener used by the normal player tick. Do not award recipes,
            // grant advancements, or call the trigger directly from this oracle.
            player.containerMenu.broadcastChanges();
            verifyKnowledge(test, player, single, alternatives);
            test.succeed();
        } finally {
            test.getLevel().getServer().getPlayerList().remove(player);
        }
    }

    private static void verifyKnowledge(GameTestHelper test, ServerPlayer player, boolean single, boolean alternatives) {
        var book = player.getRecipeBook();
        test.assertValueEqual(book.contains(key(PROBE, "single")), single, "Single-trigger recipe knowledge");
        test.assertValueEqual(book.contains(key(PROBE, "alternatives")), alternatives, "OR-trigger recipe knowledge");
        for (String name : new String[]{"control", "grouped", "grouped_peer", "ungrouped"}) {
            test.assertTrue(!book.contains(key(PROBE, name)), "No-unlock recipe unexpectedly learned: " + name);
        }
        test.assertTrue(!book.contains(key(FOREIGN, "grouped")), "Unrelated grouped recipe unexpectedly learned");
    }

    private static void verifyGroups(GameTestHelper test) {
        var manager = test.getLevel().getServer().getRecipeManager();
        var grouped = verifyShapeless(test, manager, PROBE, "grouped", "recipe_metadata_probe:probe", 1, 1);
        var peer = verifyShapeless(test, manager, PROBE, "grouped_peer", "recipe_metadata_probe:probe", 2, 2);
        var ungrouped = verifyShapeless(test, manager, PROBE, "ungrouped", "", 1, 1);
        var foreign = verifyShapeless(test, manager, FOREIGN, "grouped", "recipe_metadata_foreign:probe", 1, 1);
        test.assertTrue(grouped.group().isPresent(), "Grouped recipe missing its recipe-book group");
        test.assertValueEqual(peer.group(), grouped.group(), "Different results in the same group should share its ID");
        test.assertTrue(ungrouped.group().isEmpty(), "Identical result must not give the control a group");
        test.assertTrue(foreign.group().isPresent() && !foreign.group().equals(grouped.group()),
                "Same source label in another namespace must not share the group");
        test.succeed();
    }

    private static RecipeDisplayEntry verifyShapeless(GameTestHelper test, RecipeManager manager, String namespace,
                                                       String name, String group, int slots, int count) {
        var id = key(namespace, name);
        var recipe = manager.byKey(id).orElseThrow(() -> test.assertionException("Missing recipe: " + id)).value();
        test.assertTrue(recipe instanceof ShapelessRecipe, "Not a shapeless recipe: " + id);
        var shapeless = (ShapelessRecipe) recipe;
        test.assertValueEqual(shapeless.group(), group, "Wrong loaded group for " + id);
        var input = CraftingInput.of(slots, 1, Collections.nCopies(slots, new ItemStack(item(test, "minecraft", "black_dye"))));
        var wrong = CraftingInput.of(slots, 1, Collections.nCopies(slots, new ItemStack(Items.INK_SAC)));
        test.assertTrue(shapeless.matches(input, test.getLevel()), "Black dye did not match " + id);
        test.assertTrue(!shapeless.matches(wrong, test.getLevel()), "Ink sacs matched " + id);
        var result = shapeless.assemble(input);
        test.assertTrue(result.is(item(test, "minecraft", "red_dye")), "Wrong result item for " + id);
        test.assertValueEqual(result.getCount(), count, "Wrong result count for " + id);
        var displays = new java.util.ArrayList<RecipeDisplayEntry>();
        manager.listDisplaysForRecipe(id, displays::add);
        test.assertValueEqual(displays.size(), 1, "Expected one recipe display for " + id);
        return displays.getFirst();
    }
}
