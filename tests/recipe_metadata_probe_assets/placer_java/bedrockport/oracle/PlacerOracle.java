package bedrockport.oracle;

import java.util.function.Consumer;
import net.fabricmc.api.ModInitializer;
import net.minecraft.core.BlockPos;
import net.minecraft.core.Direction;
import net.minecraft.core.Registry;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.core.registries.Registries;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.resources.Identifier;
import net.minecraft.resources.ResourceKey;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.InteractionHand;
import net.minecraft.world.item.BlockItem;
import net.minecraft.world.item.Item;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.Items;
import net.minecraft.world.item.crafting.Recipe;
import net.minecraft.world.level.GameType;
import net.minecraft.world.level.block.Blocks;
import net.minecraft.world.phys.BlockHitResult;
import net.minecraft.world.phys.Vec3;

public final class PlacerOracle implements ModInitializer {
    private static final String PROBE = "recipe_metadata_probe";

    @Override
    public void onInitialize() {
        register("placer_unlock", test -> verifyPlacerUnlock(test, item(test, PROBE, "placer"), true));
        register("placer_unrelated", test -> verifyPlacerUnlock(test, Items.STONE, false));
        register("placer_placement", PlacerOracle::verifyPlacerPlacement);
        register("placer_registry_identity", PlacerOracle::verifyPlacerIdentity);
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

    private static void verifyPlacerUnlock(GameTestHelper test, Item trigger, boolean expected) {
        var recipe = key(PROBE, "placer_unlock");
        test.assertTrue(test.getLevel().getServer().getRecipeManager().byKey(recipe).isPresent(),
                "Placer recipe must be loaded even in the negative control");
        ServerPlayer player = test.makeMockServerPlayerInLevel();
        try {
            test.assertTrue(player.getInventory().isEmpty(), "Fresh player inventory was not empty");
            test.assertFalse(player.getRecipeBook().contains(recipe), "Fresh player already knows the placer recipe");
            player.getInventory().setItem(0, new ItemStack(trigger));
            player.containerMenu.broadcastChanges();
            test.assertValueEqual(player.getRecipeBook().contains(recipe), expected, "Placer recipe knowledge");
            test.succeed();
        } finally {
            test.getLevel().getServer().getPlayerList().remove(player);
        }
    }

    private static void verifyPlacerPlacement(GameTestHelper test) {
        var level = test.getLevel();
        var relativeSupport = new BlockPos(2, 1, 2);
        test.setBlock(relativeSupport, Blocks.STONE);
        var support = test.absolutePos(relativeSupport);
        var placed = support.above();
        test.assertTrue(level.getBlockState(placed).isAir(), "Placement target must start empty");
        var id = Identifier.fromNamespaceAndPath(PROBE, "placer");
        var block = BuiltInRegistries.BLOCK.getOptional(id)
                .orElseThrow(() -> test.assertionException("Missing placer block: " + id));
        ServerPlayer player = test.makeMockServerPlayerInLevel();
        try {
            var stand = test.absolutePos(new BlockPos(0, 1, 2));
            player.snapTo(stand.getX() + 0.5, stand.getY(), stand.getZ() + 0.5, 0, 0);
            player.setGameMode(GameType.SURVIVAL);
            var stack = new ItemStack(item(test, PROBE, "placer"), 2);
            player.setItemInHand(InteractionHand.MAIN_HAND, stack);
            var hit = new BlockHitResult(Vec3.atCenterOf(support).add(0, 0.5, 0), Direction.UP, support, false);
            var result = player.gameMode.useItemOn(player, level, stack, InteractionHand.MAIN_HAND, hit);
            test.assertTrue(result.consumesAction(), "Survival use did not place a block");
            test.assertTrue(level.getBlockState(placed).is(block), "Wrong block placed by the inventory item");
            test.assertTrue(level.getBlockState(support).is(Blocks.STONE), "Support block changed");
            test.assertValueEqual(player.getMainHandItem().getCount(), 1, "Placement must consume exactly one item");
            test.succeed();
        } finally {
            level.getServer().getPlayerList().remove(player);
        }
    }

    private static void verifyPlacerIdentity(GameTestHelper test) {
        var id = Identifier.fromNamespaceAndPath(PROBE, "placer");
        var block = BuiltInRegistries.BLOCK.getOptional(id)
                .orElseThrow(() -> test.assertionException("Missing placer block: " + id));
        var item = item(test, PROBE, "placer");
        test.assertTrue(item instanceof BlockItem, "Placer Item Registry entry is not a BlockItem");
        test.assertTrue(((BlockItem) item).getBlock() == block, "BlockItem must target the same-ID Block Registry entry");
        test.assertTrue(block.asItem() == item, "Block's own item must be the single registered BlockItem");
        long matches = BuiltInRegistries.ITEM.stream()
                .filter(candidate -> candidate instanceof BlockItem placer && placer.getBlock() == block).count();
        test.assertValueEqual(matches, 1L, "Exactly one registered BlockItem must target the placer block");
        test.assertValueEqual(new ItemStack(item).getMaxStackSize(), 16, "Placer stack limit");
        test.assertTrue(!(item(test, PROBE, "input") instanceof BlockItem), "Standalone control is not a BlockItem");
        test.succeed();
    }

}
