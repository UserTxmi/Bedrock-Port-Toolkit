package bedrockport.gametest;

import net.minecraft.core.BlockPos;
import net.minecraft.core.Direction;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.resources.Identifier;
import net.minecraft.world.InteractionHand;
import net.minecraft.world.item.BlockItem;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.level.GameType;
import net.minecraft.world.level.LightLayer;
import net.minecraft.world.level.block.Block;
import net.minecraft.world.level.block.Blocks;
import net.minecraft.world.phys.BlockHitResult;
import net.minecraft.world.phys.Vec3;

final class CubeLightGameTest {
    private static final BlockPos SOURCE = new BlockPos(8, 1, 8);
    private static final BlockPos NEIGHBOR = SOURCE.east();

    static void run(GameTestHelper test) {
        test.setBlock(SOURCE.below(), Blocks.STONE);
        test.setBlock(SOURCE, Blocks.AIR);
        test.setBlock(NEIGHBOR, Blocks.AIR);
        // waitUntil consults the real server light engine, which works
        // asynchronously. Empty or stale values may not pass a lit assertion.
        test.startSequence()
                .thenWaitUntil(() -> light(test, 0, 0))
                .thenExecute(() -> place(test, "dark_control", 0))
                .thenIdle(5)
                .thenExecute(() -> light(test, 0, 0))
                .thenExecute(() -> test.setBlock(SOURCE, Blocks.AIR))
                .thenExecute(() -> place(test, "tile", 7))
                .thenWaitUntil(() -> light(test, 7, 6))
                .thenExecute(() -> checkTileLoot(test))
                .thenExecute(() -> test.setBlock(SOURCE, Blocks.AIR))
                .thenWaitUntil(() -> light(test, 0, 0))
                .thenExecute(() -> place(test, "high_light", 15))
                .thenWaitUntil(() -> light(test, 15, 14))
                .thenExecute(() -> test.setBlock(SOURCE, Blocks.AIR))
                .thenWaitUntil(() -> light(test, 0, 0))
                .thenSucceed();
    }

    private static void place(GameTestHelper test, String name, int emitted) {
        var id = Identifier.fromNamespaceAndPath("enamelworks", name);
        var block = BuiltInRegistries.BLOCK.getOptional(id)
                .orElseThrow(() -> test.assertionException("Missing converted block: " + id));
        var item = BuiltInRegistries.ITEM.getOptional(id)
                .orElseThrow(() -> test.assertionException("Missing converted item: " + id));
        test.assertTrue(item instanceof BlockItem && block.asItem() == item, "Not the generated BlockItem");
        var level = test.getLevel();
        var pos = test.absolutePos(SOURCE);
        var player = test.makeMockServerPlayerInLevel();
        try {
            player.setGameMode(GameType.SURVIVAL);
            var stand = pos.offset(-2, 0, 2);
            player.snapTo(stand.getX() + .5, stand.getY(), stand.getZ() + .5, 0, 0);
            var hand = InteractionHand.MAIN_HAND;
            var stack = new ItemStack(item, 2);
            player.setItemInHand(hand, stack);
            var hit = new BlockHitResult(new Vec3(pos.getX() + .5, pos.getY(), pos.getZ() + .5),
                    Direction.UP, pos.below(), false);
            test.assertTrue(player.gameMode.useItemOn(player, level, stack, hand, hit).consumesAction(),
                    "Survival placement failed");
            var state = level.getBlockState(pos);
            test.assertTrue(state.is(block), "Survival placement did not produce " + id);
            test.assertValueEqual(stack.getCount(), 1, "Placement must consume one item");
            test.assertValueEqual(state.getLightEmission(), emitted, "Source-state emission for " + id);
        } finally {
            level.getServer().getPlayerList().remove(player);
        }
    }

    private static void light(GameTestHelper test, int source, int neighbor) {
        var level = test.getLevel();
        var adjacent = test.absolutePos(NEIGHBOR);
        test.assertTrue(level.getBlockState(adjacent).isAir(), "Measurement neighbor must be open air");
        test.assertValueEqual(level.getBrightness(LightLayer.BLOCK, test.absolutePos(SOURCE)),
                source, "Real block light at source");
        test.assertValueEqual(level.getBrightness(LightLayer.BLOCK, adjacent),
                neighbor, "Real block light in adjacent air");
    }

    private static void checkTileLoot(GameTestHelper test) {
        var level = test.getLevel();
        var pos = test.absolutePos(SOURCE);
        var drops = Block.getDrops(level.getBlockState(pos), level, pos, null, null, ItemStack.EMPTY);
        test.assertValueEqual(drops.size(), 1, "Tile loot stack count");
        test.assertValueEqual(BuiltInRegistries.ITEM.getKey(drops.getFirst().getItem()).toString(),
                "enamelworks:chip", "Tile loot item");
        test.assertValueEqual(drops.getFirst().getCount(), 3, "Tile loot item count");
    }
}
