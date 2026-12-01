package bedrockport.behaviorprobe;

import com.mojang.authlib.GameProfile;
import io.netty.channel.embedded.EmbeddedChannel;
import java.util.UUID;
import java.util.function.Consumer;
import net.fabricmc.api.ModInitializer;
import net.minecraft.core.BlockPos;
import net.minecraft.core.Registry;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.util.Mth;
import net.minecraft.resources.Identifier;
import net.minecraft.network.Connection;
import net.minecraft.network.protocol.PacketFlow;
import net.minecraft.server.level.ClientInformation;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.server.network.CommonListenerCookie;
import net.minecraft.world.InteractionHand;
import net.minecraft.world.entity.EntityTypes;
import net.minecraft.world.entity.PathfinderMob;
import net.minecraft.world.entity.ai.attributes.Attributes;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.Items;
import net.minecraft.world.level.GameType;
import net.minecraft.world.level.block.Blocks;

public final class BehaviorTests implements ModInitializer {
    private static final String MOD = "bedrock_port_gametest";
    private static final Identifier HINGE = Identifier.parse("behavior_probe:hinge");

    @Override
    public void onInitialize() {
        register("physical", BehaviorTests::physical);
        register("pursuit", BehaviorTests::pursuit);
        register("player_excluded", BehaviorTests::playerExcluded);
        register("wheat", test -> tempt(test, true));
        register("empty_hand", test -> tempt(test, false));
        register("retaliation", BehaviorTests::retaliation);
        register("player_look", BehaviorTests::playerLook);
        register("idle_look", BehaviorTests::idleLook);
    }

    private static void register(String name, Consumer<GameTestHelper> function) {
        Registry.register(BuiltInRegistries.TEST_FUNCTION, Identifier.fromNamespaceAndPath(MOD, name), function);
    }

    private static PathfinderMob hinge(GameTestHelper test) {
        var type = BuiltInRegistries.ENTITY_TYPE.getOptional(HINGE)
            .orElseThrow(() -> test.assertionException("Missing generated mob " + HINGE));
        var entity = test.spawn(type, 2, 1, 6);
        if (!(entity instanceof PathfinderMob mob)) throw test.assertionException("Hinge is not a pathfinding mob");
        return mob;
    }

    private static void near(GameTestHelper test, double actual, double expected, String field) {
        test.assertTrue(Math.abs(actual - expected) <= 0.00001,
            field + ": expected " + expected + ", observed " + actual);
    }

    private static void physical(GameTestHelper test) {
        var mob = hinge(test);
        near(test, mob.getHealth(), 13, "spawn health");
        near(test, mob.getMaxHealth(), 23, "max health");
        near(test, mob.getAttributeValue(Attributes.ATTACK_DAMAGE), 3, "attack damage");
        near(test, mob.getAttributeValue(Attributes.MOVEMENT_SPEED), 0.27, "movement speed");
        near(test, mob.getAttributeValue(Attributes.KNOCKBACK_RESISTANCE), 0.375, "knockback resistance");
        near(test, mob.getBoundingBox().getXsize(), 0.75, "collision width X");
        near(test, mob.getBoundingBox().getZsize(), 0.75, "collision width Z");
        near(test, mob.getBoundingBox().getYsize(), 1.25, "collision height");
        test.assertFalse(mob.isNoGravity(), "Expected gravity enabled");
        test.succeed();
    }

    private static void pursuit(GameTestHelper test) {
        var mob = hinge(test);
        var cow = test.spawnWithNoFreeWill(EntityTypes.COW, 9, 1, 6);
        var control = test.spawnWithNoFreeWill(EntityTypes.COW, 8, 1, 11);
        var distractor = test.spawnWithNoFreeWill(EntityTypes.PIG, 5, 1, 8);
        for (int x = 0; x < 15; x++) {
            for (int y = 1; y <= 3; y++) test.setBlock(x, y, 10, Blocks.STONE);
        }
        var start = mob.position();
        var cowHealth = cow.getHealth();
        var pigHealth = distractor.getHealth();
        near(test, control.getHealth(), cowHealth, "matched cow initial health");
        test.assertTrue(mob.distanceTo(control) < 10 && !mob.hasLineOfSight(control),
            "Shielded cow must be in range but out of sight");
        test.assertTrue(mob.distanceTo(distractor) < mob.distanceTo(cow), "Distractor must be closer");
        // Observe the native navigation and traveled position, never set a target or tell the mob to walk.
        boolean[] traversing = {false};
        test.onEachTick(() -> {
            var path = mob.getNavigation().getPath();
            if (mob.getTarget() == cow && path != null && path.canReach() && !path.isDone()
                    && mob.position().distanceTo(start) > 1 && mob.distanceTo(cow) < 6 && mob.onGround()) {
                traversing[0] = true;
            }
            test.assertTrue(mob.getTarget() == null || mob.getTarget() == cow, "Selected a non-exposed-cow target");
            near(test, control.getHealth(), cowHealth, "shielded cow health");
            near(test, distractor.getHealth(), pigHealth, "distractor health");
        });
        test.succeedWhen(() -> {
            test.assertTrue(traversing[0], "No ground travel with reachable pursuit path");
            test.assertTrue(mob.getTarget() == cow, "Expected vanilla cow as target");
            test.assertTrue(cow.getHealth() < cowHealth, "Cow was not wounded");
            near(test, cow.getHealth(), cowHealth - 3, "first cow hit");
            var damage = cow.getLastDamageSource();
            test.assertTrue(damage != null && damage.getEntity() == mob && damage.getDirectEntity() == mob,
                "Cow damage was not attributed to Hinge");
        });
    }

    private static ServerPlayer player(GameTestHelper test, String name) {
        // Vanilla's in-level helper hardcodes CREATIVE in gameMode(). Use an
        // ordinary ServerPlayer with the same local embedded transport instead.
        var level = test.getLevel();
        var server = level.getServer();
        var profile = new GameProfile(UUID.randomUUID(), name);
        var player = new ServerPlayer(server, level, profile, ClientInformation.createDefault());
        var connection = new Connection(PacketFlow.SERVERBOUND);
        new EmbeddedChannel(connection);
        server.getPlayerList().placeNewPlayer(connection, player, CommonListenerCookie.createInitial(profile, false));
        var stand = test.absolutePos(new BlockPos(7, 1, 6));
        player.snapTo(stand.getX() + 0.5, stand.getY(), stand.getZ() + 0.5, 0, 0);
        player.setGameMode(GameType.SURVIVAL);
        test.assertTrue(test.getLevel().players().contains(player), "Mock player is not in the live level");
        test.assertFalse(player.isCreative() || player.isSpectator(), "Expected survival player");
        return player;
    }

    private static void playerExcluded(GameTestHelper test) {
        var mob = hinge(test);
        var player = player(test, "hinge_excluded");
        var cow = test.spawnWithNoFreeWill(EntityTypes.COW, 10, 1, 6);
        // Move the nearer player off the route so they don't body-block the pursuer.
        player.setPos(player.getX() - 2, player.getY(), player.getZ() + 2);
        test.assertTrue(mob.distanceTo(player) < mob.distanceTo(cow), "Player must be closer than cow");
        var health = player.getHealth();
        test.onEachTick(() -> {
            test.assertTrue(mob.getTarget() == null || mob.getTarget() == cow, "Selected a player over the cow");
            near(test, player.getHealth(), health, "unwounded player");
        });
        test.runAfterDelay(70, () -> {
            test.assertTrue(mob.getTarget() == cow || !cow.isAlive(), "No cow target with survival player present");
            test.assertTrue(cow.getHealth() < cow.getMaxHealth(), "No pursuit damage with survival player present");
            test.getLevel().getServer().getPlayerList().remove(player);
            test.succeed();
        });
    }

    private static void retaliation(GameTestHelper test) {
        var victim = hinge(test);
        var control = hinge(test);
        control.snapTo(test.absolutePos(new BlockPos(2, 1, 9)), 0, 0);
        var cow = test.spawnWithNoFreeWill(EntityTypes.COW, 7, 1, 7);
        var attacker = test.spawnWithNoFreeWill(EntityTypes.PIG, 4, 1, 5);
        test.runAfterDelay(15, () -> {
            test.assertTrue(victim.getTarget() == cow && control.getTarget() == cow,
                "Both mobs must prefer the cow before the hit");
            float health = victim.getHealth();
            test.assertTrue(victim.hurtServer(test.getLevel(), attacker.damageSources().mobAttack(attacker), 1),
                "Positive retaliation control did not take damage");
            near(test, victim.getHealth(), health - 1, "health after attributed hit");
        });
        test.runAfterDelay(35, () -> {
            test.assertTrue(victim.getTarget() == attacker, "Retaliation did not displace the lower-priority cow target");
            test.assertTrue(control.getTarget() == cow, "Unhurt neighbor acquired the attacker");
            near(test, control.getHealth(), 13, "unhurt neighbor health");
            test.succeed();
        });
    }

    private static boolean running(PathfinderMob mob, String goal) {
        return mob.getGoalSelector().getAvailableGoals().stream().anyMatch(wrapped ->
            wrapped.isRunning() && wrapped.getGoal().getClass().getSimpleName().equals(goal));
    }

    private static void playerLook(GameTestHelper test) {
        var mob = hinge(test);
        var observer = player(test, "hinge_observed");
        double startX = observer.getX();
        var near = test.absolutePos(new BlockPos(5, 1, 6));
        var head = mob.getYHeadRot();
        test.onEachTick(() -> test.assertTrue(mob.getTarget() == null, "Looking started combat"));
        test.runAfterDelay(20, () -> {
            test.assertTrue(mob.distanceTo(observer) > 4, "Outside-range control must be beyond four blocks");
            test.assertFalse(running(mob, "BoundedPlayerLookGoal"), "Look goal acquired an out-of-range player");
            observer.setPos(near.getX() + 0.5, near.getY(), near.getZ() + 0.5);
        });
        test.runAfterDelay(35, () -> {
            test.assertTrue(running(mob, "BoundedPlayerLookGoal") && !running(mob, "BoundedRandomLookGoal"),
                "Player look did not win the shared LOOK flag");
            var look = mob.getLookControl();
            near(test, look.getWantedX(), observer.getX(), "player look X");
            near(test, look.getWantedZ(), observer.getZ(), "player look Z");
            test.assertTrue(Math.abs(Mth.wrapDegrees(mob.getYHeadRot() - head)) > 10, "Head did not turn toward player");
            observer.setPos(startX, observer.getY(), observer.getZ());
        });
        test.runAfterDelay(48, () -> {
            test.assertFalse(running(mob, "BoundedPlayerLookGoal"), "Look goal retained an out-of-range player");
            test.getLevel().getServer().getPlayerList().remove(observer);
            test.succeed();
        });
    }

    private static void idleLook(GameTestHelper test) {
        var mob = hinge(test);
        var control = hinge(test);
        control.snapTo(test.absolutePos(new BlockPos(2, 1, 9)), 0, 0);
        var selector = control.getGoalSelector();
        var idleGoal = selector.getAvailableGoals().stream().map(wrapped -> wrapped.getGoal())
            .filter(goal -> goal.getClass().getSimpleName().equals("BoundedRandomLookGoal")).findFirst()
            .orElseThrow(() -> test.assertionException("Control mob must have the same idle goal before removal"));
        // Mob.updateControlFlags periodically re-enables LOOK; remove only the tested goal instead.
        selector.removeGoal(idleGoal);
        mob.getRandom().setSeed(202603L);
        control.getRandom().setSeed(202603L);
        var start = mob.position();
        var head = mob.getYHeadRot();
        var controlHead = control.getYHeadRot();
        test.onEachTick(() -> {
            test.assertTrue(!running(control, "BoundedRandomLookGoal"), "Control without its idle goal ran idle gaze");
            near(test, control.getYHeadRot(), controlHead, "control head yaw");
        });
        test.succeedWhen(() -> {
            test.assertTrue(running(mob, "BoundedRandomLookGoal"), "No autonomous idle glance");
            var look = mob.getLookControl();
            var yaw = Math.toDegrees(Math.atan2(mob.getX() - look.getWantedX(), look.getWantedZ() - mob.getZ()));
            test.assertTrue(Math.abs(Mth.wrapDegrees(yaw - head)) <= 30.01, "Idle gaze exceeded authored default arc");
            near(test, look.getWantedY(), mob.getEyeY(), "idle eye height");
            test.assertTrue(Math.abs(Mth.wrapDegrees(mob.getYHeadRot() - head)) > 1, "Idle head did not turn");
            test.assertTrue(mob.position().distanceTo(start) < 0.25 && mob.getTarget() == null,
                "Idle glance caused walking or combat");
        });
    }

    private static void tempt(GameTestHelper test, boolean wheat) {
        var mob = hinge(test);
        var player = player(test, wheat ? "hinge_wheat" : "hinge_empty");
        player.setItemInHand(InteractionHand.MAIN_HAND, wheat ? new ItemStack(Items.WHEAT, 7) : ItemStack.EMPTY);
        var start = mob.position();
        var health = player.getHealth();
        test.onEachTick(() -> {
            test.assertTrue(mob.getTarget() == null, "Temptation installed an attack target");
            var hand = player.getMainHandItem();
            test.assertTrue(wheat ? hand.is(Items.WHEAT) && hand.getCount() == 7 : hand.isEmpty(),
                "Held item or count changed");
            test.assertTrue(player.getOffhandItem().isEmpty(), "Control offhand changed");
            near(test, player.getHealth(), health, "temptation player health");
        });
        test.runAfterDelay(90, () -> {
            double travel = mob.position().distanceTo(start);
            double distance = mob.distanceTo(player);
            test.assertTrue(wheat ? travel > 2 && distance < 3 : travel < 0.25 && distance > 4.5,
                "Unexpected " + (wheat ? "wheat" : "empty-hand") + " movement: travel=" + travel + ", distance=" + distance);
            test.getLevel().getServer().getPlayerList().remove(player);
            test.succeed();
        });
    }
}
