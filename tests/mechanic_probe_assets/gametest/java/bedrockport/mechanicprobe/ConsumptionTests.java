package bedrockport.mechanicprobe;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.mojang.authlib.GameProfile;
import io.netty.channel.embedded.EmbeddedChannel;
import java.io.IOException;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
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
import net.minecraft.server.level.ServerLevel;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.server.network.CommonListenerCookie;
import net.minecraft.world.InteractionHand;
import net.minecraft.world.effect.MobEffectInstance;
import net.minecraft.world.entity.Entity;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.Items;
import net.minecraft.world.level.GameType;

public final class ConsumptionTests implements ModInitializer {
    private static final String MOD = "bedrock_port_gametest";
    private static final int HUNGER = 8;
    private enum Case { COMPLETION, CANCELLED, OTHER_FOOD, UNTAGGED }

    private record Expectation(Identifier item, Identifier effect, int duration, int amplifier,
                               boolean particles, int useTicks, int nutrition, String tag) {
        static Expectation read() {
            try (var stream = ConsumptionTests.class.getResourceAsStream("/mechanic-probe-expectations.json")) {
                if (stream == null) throw new IllegalStateException("Missing independent oracle expectations");
                var data = JsonParser.parseReader(new InputStreamReader(stream, StandardCharsets.UTF_8)).getAsJsonObject();
                return new Expectation(id(data, "item"), id(data, "effect"), data.get("duration").getAsInt(),
                    data.get("amplifier").getAsInt(), data.get("particles").getAsBoolean(),
                    data.get("use_ticks").getAsInt(), data.get("nutrition").getAsInt(),
                    data.has("tag") ? data.get("tag").getAsString() : null);
            } catch (IOException error) {
                throw new IllegalStateException("Cannot read independent oracle expectations", error);
            }
        }

        private static Identifier id(JsonObject data, String key) {
            return Identifier.parse(data.get(key).getAsString());
        }
    }

    @Override
    public void onInitialize() {
        var expected = Expectation.read();
        register("completion", test -> exercise(test, expected, Case.COMPLETION));
        register("cancelled", test -> exercise(test, expected, Case.CANCELLED));
        register("other_food", test -> exercise(test, expected, Case.OTHER_FOOD));
        if (expected.tag() != null) register("untagged", test -> exercise(test, expected, Case.UNTAGGED));
    }

    private static void register(String name, Consumer<GameTestHelper> function) {
        Registry.register(BuiltInRegistries.TEST_FUNCTION, Identifier.fromNamespaceAndPath(MOD, name), function);
    }

    private static final class ObservedPlayer extends ServerPlayer {
        int useTicks;
        int received;
        int addedAtUseTick;
        MobEffectInstance added;

        ObservedPlayer(ServerLevel level, GameProfile profile) {
            super(level.getServer(), level, profile, ClientInformation.createDefault());
        }

        @Override
        protected void updateUsingItem(ItemStack stack) {
            ++useTicks;
            super.updateUsingItem(stack);
        }

        @Override
        public boolean addEffect(MobEffectInstance effect, Entity source) {
            ++received;
            return super.addEffect(effect, source);
        }

        @Override
        protected void onEffectAdded(MobEffectInstance effect, Entity source) {
            // Snapshot at installation, before a world tick can decrement duration.
            added = new MobEffectInstance(effect);
            addedAtUseTick = useTicks;
            super.onEffectAdded(effect, source);
        }
    }

    private static ObservedPlayer player(GameTestHelper test, int z) {
        var uuid = UUID.randomUUID();
        var profile = new GameProfile(uuid, "probe_" + uuid.toString().substring(0, 8));
        var player = new ObservedPlayer(test.getLevel(), profile);
        var connection = new Connection(PacketFlow.SERVERBOUND);
        new EmbeddedChannel(connection);
        var players = test.getLevel().getServer().getPlayerList();
        players.placeNewPlayer(connection, player, CommonListenerCookie.createInitial(profile, false));
        var stand = test.absolutePos(new BlockPos(2, 1, z));
        player.snapTo(stand.getX() + 0.5, stand.getY(), stand.getZ() + 0.5, 0, 0);
        player.setGameMode(GameType.SURVIVAL);
        player.connection.handleAcceptPlayerLoad(new ServerboundPlayerLoadedPacket());
        player.getFoodData().setFoodLevel(HUNGER);
        test.assertTrue(test.getLevel().players().contains(player) && !player.isCreative() && !player.isSpectator(),
            "Expected a live survival player");
        return player;
    }

    private static void exercise(GameTestHelper test, Expectation expected, Case mode) {
        var item = BuiltInRegistries.ITEM.getOptional(expected.item())
            .orElseThrow(() -> test.assertionException("Missing generated item " + expected.item()));
        var effect = BuiltInRegistries.MOB_EFFECT.get(expected.effect())
            .orElseThrow(() -> test.assertionException("Missing effect " + expected.effect()));
        var eater = player(test, 1);
        var bystander = player(test, 3);
        // Embedded transports are not in ServerConnectionListener's ticking list.
        // Drive the two vanilla game listeners once per GameTest tick, as a socket would.
        test.onEachTick(() -> {
            eater.connection.tick();
            bystander.connection.tick();
        });
        if (expected.tag() != null) {
            if (mode != Case.UNTAGGED) test.assertTrue(eater.addTag(expected.tag()), "Expected a freshly seeded eater tag");
            test.assertTrue(bystander.addTag(expected.tag()), "Expected a freshly seeded bystander tag");
        }
        var isOther = mode == Case.OTHER_FOOD;
        var cancelled = mode == Case.CANCELLED;
        var usedItem = isOther ? Items.APPLE : item;
        int ticks = isOther ? 32 : expected.useTicks();
        var hand = InteractionHand.MAIN_HAND;
        var stack = new ItemStack(usedItem, 2);
        eater.setItemInHand(hand, stack);
        // The bystander also holds the generated food; holding it is not consumption.
        var idleStack = new ItemStack(item, 2);
        bystander.setItemInHand(hand, idleStack.copy());
        test.assertTrue(eater.received == 0 && eater.getActiveEffects().isEmpty(), "Eater already affected");
        test.assertTrue(stack.getUseDuration(eater) == ticks, "Unexpected declared use duration");
        // Execute the survival game's regular start-use path. The player's live ticks drive completion.
        test.assertTrue(eater.gameMode.useItem(eater, test.getLevel(), stack, hand).consumesAction()
            && eater.isUsingItem(), "Eating did not start through the native use path");
        test.runAfterDelay(2, () -> {
            test.assertTrue(eater.isUsingItem() && eater.getMainHandItem().is(usedItem)
                && eater.getMainHandItem().getCount() == 2, "Expected untouched stack midway through use");
            test.assertTrue(eater.received == 0 && eater.getActiveEffects().isEmpty()
                && eater.getFoodData().getFoodLevel() == HUNGER, "Eating affected the player before completion");
            if (cancelled) eater.releaseUsingItem();
        });
        test.runAfterDelay(ticks + 4, () -> {
            test.assertTrue(!eater.isUsingItem(), "Eating did not terminate");
            test.assertTrue(cancelled ? eater.useTicks > 0 && eater.useTicks < ticks : eater.useTicks == ticks,
                "Unexpected number of live use ticks: " + eater.useTicks);
            var remaining = eater.getMainHandItem();
            test.assertTrue(remaining.is(usedItem) && remaining.getCount() == (cancelled ? 2 : 1)
                && eater.getOffhandItem().isEmpty(), "Unexpected remaining food stack or offhand change");
            int nutrition = cancelled ? 0 : isOther ? 4 : expected.nutrition();
            test.assertTrue(eater.getFoodData().getFoodLevel() == Math.min(20, HUNGER + nutrition), "Unexpected hunger change");
            if (mode == Case.COMPLETION) {
                var applied = eater.added;
                test.assertTrue(eater.received == 1 && applied != null && eater.hasEffect(effect)
                    && eater.getActiveEffects().size() == 1 && eater.addedAtUseTick == ticks,
                    "Expected exactly one application to the eater, at native completion");
                test.assertTrue(applied.getEffect().equals(effect) && applied.getDuration() == expected.duration()
                    && applied.getAmplifier() == expected.amplifier() && applied.isVisible() == expected.particles(),
                    "Wrong effect, initial duration, amplifier or particle flag: " + applied);
            } else {
                test.assertTrue(eater.received == 0 && eater.getActiveEffects().isEmpty(), "Negative control received an effect");
            }
            test.assertTrue(bystander.received == 0 && bystander.getActiveEffects().isEmpty()
                && ItemStack.matches(bystander.getMainHandItem(), idleStack) && bystander.getOffhandItem().isEmpty()
                && bystander.getFoodData().getFoodLevel() == HUNGER && bystander.useTicks == 0,
                "Non-consuming nearby player was affected");
            var players = test.getLevel().getServer().getPlayerList();
            players.remove(eater);
            players.remove(bystander);
            test.succeed();
        });
    }
}
