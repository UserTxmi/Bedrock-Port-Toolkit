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
import net.minecraft.resources.Identifier;
import net.minecraft.network.Connection;
import net.minecraft.network.protocol.PacketFlow;
import net.minecraft.server.level.ClientInformation;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.server.network.CommonListenerCookie;
import net.minecraft.world.InteractionHand;
import net.minecraft.world.entity.PathfinderMob;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.Items;
import net.minecraft.world.item.Item;
import net.minecraft.world.level.GameType;

public final class SeedTemptTests implements ModInitializer {
    private static final String MOD = "bedrock_port_gametest";
    private static final Identifier HINGE = Identifier.parse("behavior_probe:hinge");

    @Override
    public void onInitialize() {
        register("seed_wheat", t -> observe(t, "wheat", Items.WHEAT_SEEDS, true));
        register("seed_beet", t -> observe(t, "beet", Items.BEETROOT_SEEDS, true));
        register("seed_melon", t -> observe(t, "melon", Items.MELON_SEEDS, true));
        register("seed_pumpkin", t -> observe(t, "pumpkin", Items.PUMPKIN_SEEDS, true));
        register("seed_pitcher", t -> observe(t, "pitcher", Items.PITCHER_POD, true));
        register("seed_torch", t -> observe(t, "torch", Items.TORCHFLOWER_SEEDS, true));
        register("plain_wheat", t -> observe(t, "plain", Items.WHEAT, false));
        register("empty", t -> observe(t, "empty", null, false));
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

    private static void observe(GameTestHelper test, String name, Item item, boolean shouldFollow) {
        var mob = hinge(test);
        var player = player(test, "seed_" + name);
        player.setItemInHand(InteractionHand.MAIN_HAND, item == null ? ItemStack.EMPTY : new ItemStack(item, 7));
        var start = mob.position();
        var playerStart = player.position();
        var health = player.getHealth();
        test.assertTrue(mob.distanceTo(player) >= 4.5 && mob.distanceTo(player) <= 5.5, "Unexpected initial distance");
        for (int tick = 1; tick <= 90; tick++) {
            final boolean last = tick == 90;
            test.runAtTickTime(tick, () -> {
                test.assertTrue(player.isAlive() && mob.isAlive() && !player.isSpectator(), "Missing live actors");
                test.assertTrue(mob.getTarget() == null && player.getHealth() == health, "Unexpected combat");
                var hand = player.getMainHandItem();
                test.assertTrue(item == null ? hand.isEmpty() : hand.is(item) && hand.getCount() == 7,
                    "Held lure changed");
                test.assertTrue(player.getOffhandItem().isEmpty(), "Offhand changed");
                test.assertTrue(player.position().distanceTo(playerStart) < 0.25, "Player moved");
                if (!last) return;
                double travel = mob.position().distanceTo(start), distance = mob.distanceTo(player);
                test.assertTrue(shouldFollow ? travel > 2 && distance < 3 : travel < 0.25 && distance > 4.5,
                    name + ": travel=" + travel + ", distance=" + distance);
                test.getLevel().getServer().getPlayerList().remove(player);
                test.succeed();
            });
        }
    }
}
