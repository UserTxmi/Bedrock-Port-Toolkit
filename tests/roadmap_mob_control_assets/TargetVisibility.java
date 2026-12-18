package bedrockport.mobcontrol;

import java.util.function.Consumer;
import net.fabricmc.api.ModInitializer;
import net.minecraft.core.Registry;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.resources.Identifier;
import net.minecraft.world.entity.EntityTypes;
import net.minecraft.world.entity.PathfinderMob;
import net.minecraft.world.level.block.Blocks;

/** Tracks actual server target behavior of the generated, target-only Hinge variant. */
public final class TargetVisibility implements ModInitializer {
    @Override public void onInitialize() {
        register("reacquire_after_occlusion", test -> observe(test, false));
        register("never_acquire_behind_wall", test -> observe(test, true));
    }

    private static void register(String name, Consumer<GameTestHelper> test) {
        Registry.register(BuiltInRegistries.TEST_FUNCTION,
            Identifier.fromNamespaceAndPath("bedrock_port_gametest", name), test);
    }

    private static void barrier(GameTestHelper test, boolean blocked) {
        for (int y = 1; y <= 3; y++) {
            for (int z = 4; z <= 8; z++) {
                test.setBlock(5, y, z, blocked ? Blocks.STONE : Blocks.AIR);
            }
        }
    }

    private static void observe(GameTestHelper test, boolean alwaysClosed) {
        if (alwaysClosed) barrier(test, true);
        var id = Identifier.parse("behavior_probe:hinge");
        var type = BuiltInRegistries.ENTITY_TYPE.getOptional(id)
            .orElseThrow(() -> test.assertionException("Missing generated Hinge"));
        var entity = test.spawn(type, 2, 1, 6);
        if (!(entity instanceof PathfinderMob mob)) throw test.assertionException("Expected pathfinding Hinge");
        var cow = test.spawnWithNoFreeWill(EntityTypes.COW, 8, 1, 6);
        var start = mob.position();
        var health = cow.getHealth();

        test.assertTrue(mob.distanceTo(cow) < 10 && mob.hasLineOfSight(cow) != alwaysClosed,
            "Setup must keep the cow in range and give it the prescribed line of sight");
        test.onEachTick(() -> {
            test.assertTrue(mob.distanceTo(cow) < 10 && cow.isAlive() && cow.getHealth() == health,
                "Cow must stay alive, unwounded and within both range limits");
            test.assertTrue(mob.position().distanceTo(start) < 0.25,
                "Use the Hinge goals variant without pursuit; it must stay still");
            test.assertTrue(mob.getTarget() == null || mob.getTarget() == cow, "Unexpected target");
            if (alwaysClosed || (test.getTick() >= 30 && test.getTick() < 55)) {
                test.assertTrue(!mob.hasLineOfSight(cow), "Expected the same in-range cow to remain shielded");
                test.assertTrue(mob.getTarget() == null, "Hinge picked or retained the cow behind the wall");
            }
        });
        if (!alwaysClosed) {
            test.runAfterDelay(15, () -> {
                test.assertTrue(mob.hasLineOfSight(cow) && mob.getTarget() == cow,
                    "The visible cow must be acquired before closing the barrier");
                barrier(test, true);
            });
            test.runAfterDelay(55, () -> barrier(test, false));
        }
        test.runAfterDelay(75, () -> {
            test.assertTrue(mob.hasLineOfSight(cow) != alwaysClosed, "Unexpected final visibility");
            test.assertTrue(alwaysClosed ? mob.getTarget() == null : mob.getTarget() == cow,
                alwaysClosed ? "Shielded cow became a target" : "Hinge did not reacquire the visible cow");
            test.succeed();
        });
    }
}
