package bedrockport.mechanicprobe;

import com.mojang.authlib.GameProfile;
import io.netty.channel.embedded.EmbeddedChannel;
import java.util.UUID;
import java.util.function.Consumer;
import net.fabricmc.api.ModInitializer;
import net.minecraft.core.BlockPos;
import net.minecraft.core.Registry;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.network.Connection;
import net.minecraft.network.protocol.PacketFlow;
import net.minecraft.network.protocol.game.ServerboundPlayerLoadedPacket;
import net.minecraft.resources.Identifier;
import net.minecraft.server.level.ClientInformation;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.server.network.CommonListenerCookie;
import net.minecraft.world.InteractionHand;
import net.minecraft.world.effect.MobEffects;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.Items;
import net.minecraft.world.level.GameType;

/** Additional GameTests for the authored Moon Biscuit, not a Bedrock runtime oracle. */
public final class OffhandConsumption implements ModInitializer {
    @Override public void onInitialize() {
        register("offhand_completion", t -> exercise(t, false));
        register("offhand_cancelled", t -> exercise(t, true));
    }

    private static void register(String name, Consumer<GameTestHelper> test) {
        Registry.register(BuiltInRegistries.TEST_FUNCTION,
            Identifier.fromNamespaceAndPath("bedrock_port_gametest", name), test);
    }

    private static void exercise(GameTestHelper t, boolean cancel) {
        var level = t.getLevel();
        var players = level.getServer().getPlayerList();
        var uuid = UUID.randomUUID();
        var profile = new GameProfile(uuid, "probe_" + uuid.toString().substring(0, 8));
        var player = new ServerPlayer(level.getServer(), level, profile, ClientInformation.createDefault());
        var connection = new Connection(PacketFlow.SERVERBOUND);
        new EmbeddedChannel(connection);
        players.placeNewPlayer(connection, player, CommonListenerCookie.createInitial(profile, false));
        var stand = t.absolutePos(new BlockPos(2, 1, 2));
        player.snapTo(stand.getX() + .5, stand.getY(), stand.getZ() + .5, 0, 0);
        player.setGameMode(GameType.SURVIVAL);
        player.connection.handleAcceptPlayerLoad(new ServerboundPlayerLoadedPacket());
        player.getFoodData().setFoodLevel(8);
        t.onEachTick(() -> player.connection.tick());

        var item = BuiltInRegistries.ITEM.getOptional(Identifier.parse("callback_probe:moon_biscuit"))
            .orElseThrow(() -> t.assertionException("Generated biscuit is missing"));
        var hand = InteractionHand.OFF_HAND;
        var marker = new ItemStack(Items.STICK, 3);
        player.setItemInHand(InteractionHand.MAIN_HAND, marker.copy());
        player.setItemInHand(hand, new ItemStack(item, 2));
        var biscuit = player.getItemInHand(hand);
        t.assertTrue(player.getActiveEffects().isEmpty() && biscuit.getUseDuration(player) == 31,
            "Unexpected initial effects or Moon Biscuit use duration");
        t.assertTrue(player.gameMode.useItem(player, level, biscuit, hand).consumesAction()
            && player.isUsingItem() && player.getUsedItemHand() == hand, "Offhand use did not start");

        t.runAfterDelay(2, () -> {
            t.assertTrue(player.isUsingItem() && player.getUsedItemHand() == hand
                && player.getItemInHand(hand).getCount() == 2 && player.getActiveEffects().isEmpty(),
                "Expected in-progress offhand use, before completion");
            if (cancel) player.releaseUsingItem();
        });
        t.runAfterDelay(35, () -> {
            try {
                var remaining = player.getItemInHand(hand);
                var effect = player.getEffect(MobEffects.SPEED);
                t.assertTrue(!player.isUsingItem() && ItemStack.matches(player.getMainHandItem(), marker),
                    "Use did not finish or the unrelated main-hand stack changed");
                t.assertTrue(remaining.is(item) && remaining.getCount() == (cancel ? 2 : 1)
                    && player.getFoodData().getFoodLevel() == (cancel ? 8 : 13),
                    "Unexpected offhand item consumption or hunger");
                t.assertTrue(cancel ? player.getActiveEffects().isEmpty() :
                    (effect != null && effect.getAmplifier() == 2 && effect.isVisible()
                     && player.getActiveEffects().size() == 1), "Unexpected offhand effect");
                t.succeed();
            } finally {
                players.remove(player);
            }
        });
    }
}
