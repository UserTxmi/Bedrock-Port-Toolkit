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
        var cowStart = cow.position();
        var health = cow.getHealth();

        // Use a single observer. succeed() discards both entities synchronously, and
        // GameTest does not promise any ordering between callbacks due on the same tick.
        test.onEachTick(() -> {
            var tick = test.getTick();
            var distance = mob.distanceTo(cow);
            var state = " (tick=" + tick + ", hinge=" + mob.position() + ", cow=" + cow.position()
                + ", distance=" + distance + ", health=" + cow.getHealth() + "/" + health
                + ", removal=" + cow.getRemovalReason() + ")";
            test.assertTrue(cow.isAlive(), "Cow must remain alive" + state);
            test.assertTrue(cow.getHealth() == health, "Cow was wounded" + state);
            test.assertTrue(distance < 10, "Cow must remain within both 10-block range limits" + state);
            test.assertTrue(cow.position().distanceTo(cowStart) < 0.25, "Cow left its starting position" + state);
            test.assertTrue(mob.position().distanceTo(start) < 0.25, "Target-only Hinge moved" + state);
            test.assertTrue(mob.getTarget() == null || mob.getTarget() == cow, "Unexpected target" + state);

            // Sample before changing blocks: shut after tick 15's sample and reopen after tick 55's.
            var blocked = alwaysClosed || (tick > 15 && tick <= 55);
            test.assertTrue(mob.hasLineOfSight(cow) != blocked, "Unexpected line of sight" + state);
            if (alwaysClosed || (tick >= 30 && tick <= 55)) {
                test.assertTrue(mob.getTarget() == null, "Hinge picked or retained the shielded cow" + state);
            }
            if (!alwaysClosed && tick == 15) {
                test.assertTrue(mob.getTarget() == cow, "Visible cow not acquired before occlusion" + state);
                barrier(test, true);
            } else if (!alwaysClosed && tick == 55) {
                barrier(test, false);
            }
            if (tick == 75) {
                test.assertTrue(alwaysClosed ? mob.getTarget() == null : mob.getTarget() == cow,
                    (alwaysClosed ? "Shielded cow became a target" : "Hinge did not reacquire the visible cow") + state);
                test.succeed(); // Last operation, after all observations including the tick-75 checks.
            }
        });
    }
}
