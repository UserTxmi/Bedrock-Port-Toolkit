package bedrockport.ordinarydualprobe;

import com.google.gson.Gson;
import com.mojang.authlib.GameProfile;
import io.netty.channel.embedded.EmbeddedChannel;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.net.URISyntaxException;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HexFormat;
import java.util.ArrayList;
import java.util.IdentityHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.UUID;
import java.util.function.Consumer;
import net.fabricmc.api.ModInitializer;
import net.fabricmc.loader.api.FabricLoader;
import net.fabricmc.loader.api.metadata.ModOrigin;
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
import net.minecraft.world.effect.MobEffectInstance;
import net.minecraft.world.entity.LivingEntity;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.Items;
import net.minecraft.world.level.GameType;

public final class DoubleEffectTests implements ModInitializer {
    private static final String MOD = "bedrock_port_gametest";
    private static final Identifier CRACKER = Identifier.parse("mechanic_probe:star_cracker");
    private static final int HUNGER = 8;
    private static final int CRACKER_TICKS = 25;
    private static final int APPLE_TICKS = 32;
    private static final Map<LivingEntity, Observation> TRACKED = new IdentityHashMap<>();
    private enum Case { COMPLETION, CANCELLED, OTHER_FOOD }

    private record Installed(String effect, int duration, int amplifier, boolean particles, int use_tick) {}
    private static final List<Installed> AB = List.of(
        new Installed("minecraft:night_vision", 137, 1, true, CRACKER_TICKS),

        new Installed("minecraft:speed", 149, 2, true, CRACKER_TICKS));
    private static List<Installed> expected;
    private static String order;
    private static Path productionJar;
    private static String jarDigest;
    private static final class Observation {
        int useTicks;
        int attempts;
        final List<Installed> installed = new ArrayList<>();
    }

    // All calls are from the actual Minecraft server thread. Never mutate players here.
    public static void sawUseTick(LivingEntity actor) {
        var row = TRACKED.get(actor);
        if (row != null) ++row.useTicks;
    }

    public static void sawAttempt(LivingEntity actor) {
        var row = TRACKED.get(actor);
        if (row != null) ++row.attempts;
    }

    public static void sawInstallation(LivingEntity actor, MobEffectInstance instance) {
        var row = TRACKED.get(actor);
        if (row != null) {
            var id = Objects.requireNonNull(BuiltInRegistries.MOB_EFFECT.getKey(instance.getEffect().value()));
            row.installed.add(new Installed(id.toString(), instance.getDuration(), instance.getAmplifier(),
                instance.isVisible(), row.useTicks));
        }
    }

    @Override
    public void onInitialize() {
        order = System.getProperty("bedrockport.dual.order", "");
        expected = switch (order) {
            case "ab" -> AB;
            case "ba" -> List.of(AB.get(1), AB.get(0));
            default -> throw new IllegalStateException("Expected one exact authored source order");
        };
        try {
            var given = System.getProperty("bedrockport.dual.jar");
            if (given == null || given.isBlank()) throw new IllegalStateException("No ordinary product jar");
            productionJar = Path.of(given).toRealPath();
            if (!Files.isRegularFile(productionJar)) throw new IllegalStateException("Ordinary product jar is not a file");
            jarDigest = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256")
                .digest(Files.readAllBytes(productionJar)));
        } catch (IOException | NoSuchAlgorithmException error) {
            throw new IllegalStateException("Unable to identify ordinary product jar", error);
        }
        register("completion", test -> exercise(test, "completion", Case.COMPLETION));
        register("cancelled", test -> exercise(test, "cancelled", Case.CANCELLED));
        register("other_food", test -> exercise(test, "other_food", Case.OTHER_FOOD));
    }

    private static void fromJar(Class<?> cls) {
        try {
            var source = cls.getProtectionDomain().getCodeSource();
            var origin = source == null ? null : source.getLocation();
            if (origin == null || !Files.isSameFile(Path.of(origin.toURI()), productionJar))
                throw new AssertionError("Ordinary product did not load from its exact jar");
        } catch (IOException | URISyntaxException error) {
            throw new IllegalStateException("Unable to verify class origin", error);
        }
    }

    private static void assertOrdinaryJar(GameTestHelper test) {
        var origin = FabricLoader.getInstance().getModContainer("bedrock_port_generated")
            .orElseThrow(() -> new AssertionError("Missing ordinary product mod")).getOrigin();
        try {
            test.assertTrue(origin.getKind() == ModOrigin.Kind.PATH && origin.getPaths().size() == 1
                && Files.isSameFile(origin.getPaths().getFirst(), productionJar),
                "Fabric loaded a class directory or different artifact instead of the ordinary jar");
            fromJar(Class.forName("bedrockport.generated.GeneratedMod", false, DoubleEffectTests.class.getClassLoader()));
        } catch (IOException | ClassNotFoundException error) {
            throw new IllegalStateException("Unable to verify ordinary mod origin", error);
        }
    }

    private static void register(String name, Consumer<GameTestHelper> body) {
        Registry.register(BuiltInRegistries.TEST_FUNCTION, Identifier.fromNamespaceAndPath(MOD, name), body);
    }

    private static ServerPlayer player(GameTestHelper test, int z) {
        var uuid = UUID.randomUUID();
        var profile = new GameProfile(uuid, "pair_" + uuid.toString().substring(0, 8));
        var level = test.getLevel();
        // A normal live survival ServerPlayer, not an observer subclass.
        var player = new ServerPlayer(level.getServer(), level, profile, ClientInformation.createDefault());
        var connection = new Connection(PacketFlow.SERVERBOUND);
        new EmbeddedChannel(connection);
        level.getServer().getPlayerList().placeNewPlayer(connection, player,
            CommonListenerCookie.createInitial(profile, false));
        var stand = test.absolutePos(new BlockPos(2, 1, z));
        player.snapTo(stand.getX() + 0.5, stand.getY(), stand.getZ() + 0.5, 0, 0);
        player.setGameMode(GameType.SURVIVAL);
        player.connection.handleAcceptPlayerLoad(new ServerboundPlayerLoadedPacket());
        player.getFoodData().setFoodLevel(HUNGER);
        test.assertTrue(level.players().contains(player) && player.isAlive() && !player.isCreative()
            && !player.isSpectator(), "Expected a live survival player");
        return player;
    }

    private static void exercise(GameTestHelper test, String name, Case mode) {
        assertOrdinaryJar(test);
        var item = BuiltInRegistries.ITEM.getOptional(CRACKER)
            .orElseThrow(() -> test.assertionException("Missing generated item " + CRACKER));
        test.assertTrue(CRACKER.equals(BuiltInRegistries.ITEM.getKey(item)), "Wrong original item ID");
        fromJar(item.getClass());
        var eater = player(test, 1);
        var bystander = player(test, 3);
        test.assertTrue(eater != bystander, "Eater and bystander must be distinct");
        var e = new Observation();
        var b = new Observation();
        test.assertTrue(TRACKED.put(eater, e) == null && TRACKED.put(bystander, b) == null, "Reused probe actor");
        // Keep both vanilla embedded listeners ticking as a real socket would.
        test.onEachTick(() -> {
            eater.connection.tick();
            bystander.connection.tick();
        });
        boolean other = mode == Case.OTHER_FOOD;
        boolean cancelled = mode == Case.CANCELLED;
        var usedItem = other ? Items.APPLE : item;
        int ticks = other ? APPLE_TICKS : CRACKER_TICKS;
        var hand = InteractionHand.MAIN_HAND;
        var food = new ItemStack(usedItem, 2);
        var idle = new ItemStack(item, 2);
        eater.setItemInHand(hand, food);
        bystander.setItemInHand(hand, idle.copy());
        test.assertTrue(eater.getActiveEffects().isEmpty() && bystander.getActiveEffects().isEmpty(),
            "Fresh actors already affected");
        test.assertTrue(food.getUseDuration(eater) == ticks, "Wrong live food use duration");
        test.assertTrue(eater.gameMode.useItem(eater, test.getLevel(), food, hand).consumesAction()
            && eater.isUsingItem(), "Eating did not start through survival use path");
        test.runAfterDelay(2, () -> {
            test.assertTrue(eater.isUsingItem() && eater.getMainHandItem().is(usedItem)
                && eater.getMainHandItem().getCount() == 2, "Must be in native use with untouched stack");
            test.assertTrue(e.attempts == 0 && e.installed.isEmpty() && eater.getActiveEffects().isEmpty()
                && eater.getFoodData().getFoodLevel() == HUNGER, "Premature food/effect");
            if (cancelled) eater.releaseUsingItem();
        });
        test.runAfterDelay(ticks + 4, () -> {
            test.assertTrue(!eater.isUsingItem(), "Eating did not terminate");
            test.assertTrue(cancelled ? e.useTicks > 0 && e.useTicks < ticks : e.useTicks == ticks,
                "Wrong number of live item-use ticks: " + e.useTicks);
            var remaining = eater.getMainHandItem();
            int count = cancelled ? 2 : 1;
            int foodLevel = HUNGER + (cancelled ? 0 : other ? 4 : 3);
            test.assertTrue(remaining.is(usedItem) && remaining.getCount() == count
                && eater.getOffhandItem().isEmpty(), "Wrong remaining food stack or offhand change");
            test.assertTrue(eater.getFoodData().getFoodLevel() == foodLevel, "Unexpected survival hunger change");
            var active = eater.getActiveEffects().stream().map(checked -> Objects.requireNonNull(
                BuiltInRegistries.MOB_EFFECT.getKey(checked.getEffect().value())).toString()).sorted().toList();
            if (mode == Case.COMPLETION) {
                test.assertTrue(e.attempts == 2 && e.installed.equals(expected)
                    && active.equals(List.of("minecraft:night_vision", "minecraft:speed")),
                    "Expected both exact effects, source order, duration and amplifier at native completion: " + e.installed);
            } else {
                test.assertTrue(e.attempts == 0 && e.installed.isEmpty() && active.isEmpty(),
                    "Cancelled or different food attempted/applied an effect");
            }
            test.assertTrue(b.attempts == 0 && b.installed.isEmpty() && bystander.getActiveEffects().isEmpty()
                && ItemStack.matches(bystander.getMainHandItem(), idle) && bystander.getOffhandItem().isEmpty()
                && bystander.getFoodData().getFoodLevel() == HUNGER && b.useTicks == 0,
                "Nearby holder was affected without consuming");
            var evidence = Map.ofEntries(Map.entry("case", name), Map.entry("order", order),
                Map.entry("jar_sha256", jarDigest), Map.entry("original_item", CRACKER.toString()),
                Map.entry("eater", eater.getUUID().toString()),
                Map.entry("bystander", bystander.getUUID().toString()), Map.entry("started_using", true),
                Map.entry("use_ticks", e.useTicks), Map.entry("attempts", e.attempts),
                Map.entry("effects", List.copyOf(e.installed)), Map.entry("active_effects", active),
                Map.entry("remaining_count", remaining.getCount()), Map.entry("food_level", eater.getFoodData().getFoodLevel()),
                Map.entry("bystander_use_ticks", b.useTicks), Map.entry("bystander_attempts", b.attempts),
                Map.entry("bystander_effects", List.copyOf(b.installed)),
                Map.entry("bystander_active_count", bystander.getActiveEffects().size()),
                Map.entry("bystander_food_level", bystander.getFoodData().getFoodLevel()),
                Map.entry("bystander_remaining_count", bystander.getMainHandItem().getCount()));
            try {
                var path = Path.of(System.getProperty("bedrockport.pair.evidence")).resolve(name + ".json");
                Files.writeString(path, new Gson().toJson(evidence), StandardOpenOption.WRITE, StandardOpenOption.CREATE_NEW);
            } catch (IOException exception) {
                throw new UncheckedIOException(exception);
            }
            TRACKED.remove(eater);
            TRACKED.remove(bystander);
            var players = test.getLevel().getServer().getPlayerList();
            players.remove(eater);
            players.remove(bystander);
            test.succeed();
        });
    }
}
