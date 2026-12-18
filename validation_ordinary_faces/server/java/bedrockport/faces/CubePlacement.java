package bedrockport.faces;

import net.fabricmc.api.ModInitializer;
import net.minecraft.core.BlockPos;
import net.minecraft.core.Direction;
import net.minecraft.core.Registry;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.resources.Identifier;
import net.minecraft.world.InteractionHand;
import net.minecraft.world.item.BlockItem;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.level.GameType;
import net.minecraft.world.level.block.Block;
import net.minecraft.world.level.block.Blocks;
import net.minecraft.world.phys.AABB;
import net.minecraft.world.phys.BlockHitResult;
import net.minecraft.world.phys.Vec3;

public final class CubePlacement implements ModInitializer {
    @Override public void onInitialize() {
        Registry.register(BuiltInRegistries.TEST_FUNCTION,
            Identifier.parse("bedrock_port_gametest:six_faces/survival_full_cube"), CubePlacement::observe);
    }

    static void observe(GameTestHelper test) {
        var id = Identifier.parse("claylab:tile");
        var chipId = Identifier.parse("claylab:chip");
        var block = BuiltInRegistries.BLOCK.getOptional(id).orElseThrow();
        var item = BuiltInRegistries.ITEM.getOptional(id).orElseThrow();
        var chip = BuiltInRegistries.ITEM.getOptional(chipId).orElseThrow();
        test.assertTrue(block.getClass() == Block.class && block.asItem() == item &&
            item instanceof BlockItem bi && bi.getBlock() == block, "Regular cube's original same-ID BlockItem");
        test.assertValueEqual(BuiltInRegistries.ITEM.stream().filter(i ->
            i instanceof BlockItem b && b.getBlock() == block).count(), 1L, "Single item identity");
        var level = test.getLevel();
        var relativeSupport = new BlockPos(2, 1, 2);
        test.setBlock(relativeSupport, Blocks.STONE);
        var support = test.absolutePos(relativeSupport);
        var placed = support.above();
        test.assertTrue(level.isEmptyBlock(placed), "Placement target must start empty");
        var player = test.makeMockServerPlayerInLevel();
        try {
            var stand = test.absolutePos(new BlockPos(0, 1, 2));
            player.snapTo(stand.getX() + 0.5, stand.getY(), stand.getZ() + 0.5, 0, 0);
            player.setGameMode(GameType.SURVIVAL);
            var stack = new ItemStack(item, 2);
            test.assertValueEqual(stack.getMaxStackSize(), 8, "Authored stack limit");
            player.setItemInHand(InteractionHand.MAIN_HAND, stack);
            var hit = new BlockHitResult(Vec3.atCenterOf(support).add(0, 0.5, 0), Direction.UP, support, false);
            var placedResult = player.gameMode.useItemOn(player, level, stack, InteractionHand.MAIN_HAND, hit);
            test.assertTrue(placedResult.consumesAction(), "Survival placement did not consume use action");
            test.assertTrue(level.getBlockState(support).is(Blocks.STONE), "Support changed");
            test.assertValueEqual(player.getMainHandItem().getCount(), 1, "Consumed one inventory item");
            var state = level.getBlockState(placed);
            test.assertTrue(state.is(block) && state == block.defaultBlockState(), "Original cube state was not placed");
            var whole = new AABB(0, 0, 0, 1, 1, 1);
            test.assertValueEqual(state.getCollisionShape(level, placed).toAabbs(), java.util.List.of(whole),
                "Full cube collision");
            test.assertValueEqual(state.getShape(level, placed).toAabbs(), java.util.List.of(whole),
                "Full cube outline");
            var drops = Block.getDrops(state, level, placed, null, null, ItemStack.EMPTY);
            test.assertTrue(drops.size() == 1 && drops.getFirst().is(chip) && drops.getFirst().getCount() == 3,
                "Authored custom drops not preserved");
            test.succeed();
        } finally {
            level.getServer().getPlayerList().remove(player);
        }
    }
}
