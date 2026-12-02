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
import net.minecraft.world.item.Items;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.level.block.Block;
import net.minecraft.world.level.block.Blocks;
import net.minecraft.world.level.block.entity.BarrelBlockEntity;
import net.minecraft.world.level.block.entity.EnchantingTableBlockEntity;
import net.minecraft.world.level.block.entity.EnderChestBlockEntity;
import net.minecraft.world.level.block.piston.PistonBaseBlock;
import net.minecraft.world.level.block.state.BlockState;
import net.minecraft.world.level.block.state.properties.BlockStateProperties;
import net.minecraft.world.level.block.state.properties.SlabType;
import net.minecraft.world.level.levelgen.structure.templatesystem.StructurePlaceSettings;

public final class StructurePositionOracle implements ModInitializer {
    @Override
    public void onInitialize() {
        register("layout", StructurePositionOracle::layout);
        register("predicates", StructurePositionOracle::predicates);
    }

    private static void register(String name, Consumer<GameTestHelper> test) {
        Registry.register(BuiltInRegistries.TEST_FUNCTION,
                Identifier.parse("bedrock_port_gametest:position_oracle/" + name), test);
    }

    private static void layout(GameTestHelper test) {
        var level = test.getLevel();
        var template = level.getStructureTemplateManager().get(Identifier.parse("position_lab:layout"))
                .orElseThrow(() -> test.assertionException("Missing synthetic position template"));
        var origin = test.absolutePos(BlockPos.ZERO);
        var settings = new StructurePlaceSettings();
        boolean turned = @ROTATION@ == 90;
        // Authored positions for the unrotated and clockwise 90-degree fixture.
        test.assertValueEqual(template.getSize().getX(), 3, "Width");
        test.assertValueEqual(template.getSize().getY(), 1, "Height");
        test.assertValueEqual(template.getSize().getZ(), 3, "Depth");
        var barrel = turned ? new BlockPos(2, 0, 0) : BlockPos.ZERO;
        var table = turned ? new BlockPos(0, 0, 1) : new BlockPos(1, 0, 2);
        var bottom = turned ? BlockPos.ZERO : new BlockPos(0, 0, 2);
        var top = turned ? new BlockPos(2, 0, 1) : new BlockPos(1, 0, 0);
        var air = new BlockPos(1, 0, 1);
        var omitted = turned ? new BlockPos(1, 0, 0) : new BlockPos(0, 0, 1);
        var ender = turned ? new BlockPos(1, 0, 2) : new BlockPos(2, 0, 1);

        var barrels = template.filterBlocks(origin, settings, Blocks.BARREL);
        var tables = template.filterBlocks(origin, settings, Blocks.ENCHANTING_TABLE);
        test.assertValueEqual(barrels.size(), 1, "Template barrel count");
        test.assertValueEqual(tables.size(), 1, "Template enchanting table count");
        var barrelNBT = barrels.getFirst().nbt();
        var tableNBT = tables.getFirst().nbt();
        test.assertTrue(barrelNBT != null && barrelNBT.getStringOr("id", "").equals("minecraft:barrel")
                && barrelNBT.getList("Items").filter(items -> items.size() == 5).isPresent(), "Loaded barrel NBT");
        test.assertTrue(tableNBT != null && tableNBT.getStringOr("id", "").equals("minecraft:enchanting_table"),
                "Loaded enchanting table NBT");

        var enderChests = template.filterBlocks(origin, settings, Blocks.ENDER_CHEST);
        test.assertValueEqual(enderChests.size(), 1, "Template ender chest count");
        var enderNBT = enderChests.getFirst().nbt();
        test.assertTrue(enderNBT != null && enderNBT.getStringOr("id", "").equals("minecraft:ender_chest")
                && enderNBT.getList("Items").isEmpty(), "Loaded ender chest NBT has no block inventory");

        test.setBlock(air, Blocks.GOLD_BLOCK);
        test.setBlock(omitted, Blocks.GOLD_BLOCK);
        test.setBlock(barrel, Blocks.BARREL);
        ((BarrelBlockEntity) level.getBlockEntity(test.absolutePos(barrel))).setItem(1, new ItemStack(Items.DIAMOND));
        test.assertTrue(template.placeInWorld(level, origin, origin, settings, level.getRandom(), Block.UPDATE_ALL),
                "Template did not place");
        test.assertBlockPresent(Blocks.AIR, air);
        test.assertBlockPresent(Blocks.GOLD_BLOCK, omitted);
        test.assertBlockPresent(Blocks.BARREL, barrel);
        test.assertBlockPresent(Blocks.ENCHANTING_TABLE, table);
        var inventory = (BarrelBlockEntity) level.getBlockEntity(test.absolutePos(barrel));
        test.assertTrue(inventory != null, "Missing placed barrel entity");
        for (int slot = 0; slot < inventory.getContainerSize(); ++slot) {
            var expected = switch (slot) {
                case 0 -> new ItemStack(Items.COOKED_COD, 3);
                case 5 -> new ItemStack(Items.COOKED_CHICKEN, 7);
                case 8 -> new ItemStack(Items.COOKED_MUTTON, 2);
                case 11 -> new ItemStack(Items.EMERALD, 9);
                case 26 -> new ItemStack(Items.COOKIE, 64);
                default -> ItemStack.EMPTY;
            };
            var actual = inventory.getItem(slot);
            test.assertTrue(ItemStack.matches(actual, expected), "Unexpected stack in barrel slot " + slot);
            test.assertTrue(actual.isEmpty() || actual.getMaxStackSize() == 64, "Unexpected stack limit at slot " + slot);
        }
        test.assertTrue(level.getBlockEntity(test.absolutePos(table)) instanceof EnchantingTableBlockEntity,
                "Missing placed enchanting table entity");
        var barrelState = level.getBlockState(test.absolutePos(barrel));
        test.assertValueEqual(barrelState.getValue(BlockStateProperties.FACING), turned ? Direction.EAST : Direction.NORTH,
                "Barrel facing");
        test.assertTrue(!barrelState.getValue(BlockStateProperties.OPEN), "Barrel must be closed");
        test.assertBlockPresent(Blocks.ENDER_CHEST, ender);
        var enderPos = test.absolutePos(ender);
        test.assertTrue(level.getBlockEntity(enderPos) instanceof EnderChestBlockEntity, "Missing placed ender chest entity");
        var enderState = level.getBlockState(enderPos);
        test.assertValueEqual(enderState.getValue(BlockStateProperties.HORIZONTAL_FACING),
                turned ? Direction.NORTH : Direction.WEST, "Ender chest facing");
        test.assertTrue(!enderState.getValue(BlockStateProperties.WATERLOGGED), "Ender chest must be dry");
        test.assertTrue(!PistonBaseBlock.isPushable(enderState, level, enderPos, Direction.EAST, false, Direction.EAST),
                "Ender chest must not be piston-pushable");
        slab(test, bottom, SlabType.BOTTOM);
        slab(test, top, SlabType.TOP);
        test.succeed();
    }

    private static void slab(GameTestHelper test, BlockPos pos, SlabType type) {
        test.assertBlockPresent(Blocks.POLISHED_TUFF_SLAB, pos);
        var state = test.getLevel().getBlockState(test.absolutePos(pos));
        test.assertValueEqual(state.getValue(BlockStateProperties.SLAB_TYPE), type, "Slab half");
        test.assertTrue(!state.getValue(BlockStateProperties.WATERLOGGED), "Slab must be dry");
    }

    private static void predicates(GameTestHelper test) {
        var grass = Blocks.GRASS_BLOCK.defaultBlockState();
        attempt(test, "grass", grass, Blocks.DIAMOND_BLOCK, true);
        attempt(test, "grass", grass.setValue(BlockStateProperties.SNOWY, true), Blocks.DIAMOND_BLOCK, true);
        attempt(test, "grass", Blocks.SHORT_GRASS.defaultBlockState(), Blocks.DIAMOND_BLOCK, false);
        attempt(test, "deadbush", Blocks.DEAD_BUSH.defaultBlockState(), Blocks.DIAMOND_BLOCK, true);
        attempt(test, "deadbush", Blocks.FERN.defaultBlockState(), Blocks.DIAMOND_BLOCK, false);
        attempt(test, "diamond_block", Blocks.DIAMOND_BLOCK.defaultBlockState(), Blocks.OBSIDIAN, true);
        attempt(test, "diamond_block", Blocks.DIAMOND_ORE.defaultBlockState(), Blocks.OBSIDIAN, false);
        test.succeed();
    }

    private static void attempt(GameTestHelper test, String name, BlockState existing, Block marker, boolean matches) {
        var level = test.getLevel();
        var id = ResourceKey.create(Registries.FEATURE, Identifier.parse("position_lab:" + name));
        var feature = level.registryAccess().lookupOrThrow(Registries.FEATURE).getOrThrow(id).value();
        var local = new BlockPos(4, 2, 4);
        test.setBlock(local, existing);
        var pos = test.absolutePos(local);
        test.assertValueEqual(level.getBlockState(pos), existing, "Predicate precondition for " + name);
        test.assertValueEqual(feature.place(level, level.getChunkSource().getGenerator(), level.getRandom(), pos), matches,
                "Placement result for " + name + " on " + existing);
        test.assertValueEqual(level.getBlockState(pos), matches ? marker.defaultBlockState() : existing,
                "Block after " + name + " on " + existing);
    }
}
