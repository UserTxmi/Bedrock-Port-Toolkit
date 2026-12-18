package bedrockport.combinedfoodprobe;

import com.google.gson.Gson;
import com.mojang.authlib.GameProfile;
import io.netty.channel.embedded.EmbeddedChannel;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.net.URISyntaxException;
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
import net.minecraft.world.item.Item;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.Items;
import net.minecraft.world.level.GameType;

public final class CombinedFoodTests implements ModInitializer {
    private static final String MOD = "bedrock_port_gametest";
    private static final String GENERATED = "bedrock_port_generated";
    private static final Identifier HINGE = Identifier.parse("behavior_probe:hinge");
    private static final int HUNGER = 8;
    private static final Map<LivingEntity, Observation> TRACKED = new IdentityHashMap<>();
    private static Path productionJar;
    private static String jarDigest;
    private record Food(Identifier id, int ticks, int nutrition, String effect, int duration, int amplifier) {}
    private record Installed(String effect, int duration, int amplifier, boolean particles, int use_tick) {}
    private static final Food MOON = new Food(Identifier.parse("callback_probe:moon_biscuit"),
        31, 5, "minecraft:speed", 149, 2);
    private static final Food STAR = new Food(Identifier.parse("mechanic_probe:star_cracker"),
        25, 3, "minecraft:night_vision", 137, 1);
    private static final Food APPLE = new Food(Identifier.parse("minecraft:apple"), 32, 4, "", 0, 0);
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
        try {
            var supplied = System.getProperty("bedrockport.combined.jar");
            if (supplied == null || supplied.isBlank()) throw new IllegalStateException("No exact ordinary jar");
            productionJar = Path.of(supplied).toRealPath();
            if (!Files.isRegularFile(productionJar)) throw new IllegalStateException("Ordinary jar is not a file");
            jarDigest = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256")
                .digest(Files.readAllBytes(productionJar)));
        } catch (IOException | NoSuchAlgorithmException error) {
            throw new IllegalStateException("Cannot identify ordinary jar", error);
        }
        register("moon_complete", test -> exercise(test, "moon_complete", MOON, false, true));
        register("moon_cancel", test -> exercise(test, "moon_cancel", MOON, true, false));
        register("star_complete", test -> exercise(test, "star_complete", STAR, false, true));
        register("star_cancel", test -> exercise(test, "star_cancel", STAR, true, false));
        register("other_food", test -> exercise(test, "other_food", APPLE, false, false));
        register("hinge_registry", CombinedFoodTests::hinge);
    }

    private static void fromJar(Class<?> cls) {
        try {
            var source = cls.getProtectionDomain().getCodeSource();
            var origin = source == null ? null : source.getLocation();
            if (origin == null || !Files.isSameFile(Path.of(origin.toURI()), productionJar))
                throw new AssertionError("Class did not load from the exact ordinary jar: " + cls.getName());
        } catch (IOException | URISyntaxException error) {
            throw new IllegalStateException("Cannot prove exact class origin", error);
        }
    }

    private static Item original(Food food) {
        var item = BuiltInRegistries.ITEM.getOptional(food.id())
            .orElseThrow(() -> new AssertionError("Missing actual registry item " + food.id()));
        if (!food.id().equals(BuiltInRegistries.ITEM.getKey(item)))
            throw new AssertionError("Wrong original item ID " + food.id());
        return item;
    }

    private static void confirmJar(GameTestHelper test) {
        var origin = FabricLoader.getInstance().getModContainer(GENERATED)
            .orElseThrow(() -> new AssertionError("No ordinary mod loaded")).getOrigin();
        try {
            test.assertTrue(origin.getKind() == ModOrigin.Kind.PATH && origin.getPaths().size() == 1
                && Files.isSameFile(origin.getPaths().getFirst(), productionJar),
                "Fabric mod origin must be one exact ordinary jar, not Gradle source directories");
            fromJar(Class.forName("bedrockport.generated.GeneratedMod", false, CombinedFoodTests.class.getClassLoader()));
        } catch (IOException | ClassNotFoundException error) {
            throw new IllegalStateException("Cannot prove exact ordinary Fabric mod origin", error);
        }
        var moon = original(MOON);
        var star = original(STAR);
        test.assertTrue(moon != star && moon.getClass() != star.getClass(), "Aliased product item registrations");
        fromJar(moon.getClass());
        fromJar(star.getClass());
    }

    private static void hinge(GameTestHelper test) {
        confirmJar(test);
        var kind = BuiltInRegistries.ENTITY_TYPE.getOptional(HINGE)
            .orElseThrow(() -> new AssertionError("Missing Hinge in the same loaded jar"));
        var instance = test.spawn(kind, 2, 1, 2);
        test.assertTrue(instance.isAlive() && HINGE.equals(BuiltInRegistries.ENTITY_TYPE.getKey(instance.getType())),
            "No live original Hinge entity");
        fromJar(instance.getClass());
        record("hinge_registry", Map.of("case", "hinge_registry", "jar_sha256", jarDigest,
            "entity", HINGE.toString(), "registered_and_spawned", true));
        test.succeed();
    }

    private static void record(String name, Object row) {
        try {
            var path = Path.of(System.getProperty("bedrockport.combined.evidence")).resolve(name + ".json");
            Files.writeString(path, new Gson().toJson(row), StandardOpenOption.WRITE, StandardOpenOption.CREATE_NEW);
        } catch (IOException error) {
            throw new UncheckedIOException(error);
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

    private static void exercise(GameTestHelper test, String name, Food selected, boolean cancelled, boolean effect) {
        confirmJar(test);
        var eater = player(test, 1);
        var bystander = player(test, 3);
        test.assertTrue(eater != bystander, "Eater and bystander must be distinct");
        var e = new Observation();
        var b = new Observation();
        test.assertTrue(TRACKED.put(eater, e) == null && TRACKED.put(bystander, b) == null, "Reused probe actor");
        test.onEachTick(() -> {
            eater.connection.tick();
            bystander.connection.tick();
        });
        var usedItem = original(selected);
        int ticks = selected.ticks();
        var hand = InteractionHand.MAIN_HAND;
        var food = new ItemStack(usedItem, 2);
        var idle = new ItemStack(original(MOON), 2);
        var idleOffhand = new ItemStack(original(STAR), 2);
        eater.setItemInHand(hand, food);
        bystander.setItemInHand(hand, idle.copy());
        bystander.setItemInHand(InteractionHand.OFF_HAND, idleOffhand.copy());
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
            int foodLevel = HUNGER + (cancelled ? 0 : selected.nutrition());
            test.assertTrue(remaining.is(usedItem) && remaining.getCount() == count
                && eater.getOffhandItem().isEmpty(), "Wrong remaining food stack or offhand change");
            test.assertTrue(eater.getFoodData().getFoodLevel() == foodLevel, "Unexpected survival hunger change");
            var active = eater.getActiveEffects().stream().map(checked -> Objects.requireNonNull(
                BuiltInRegistries.MOB_EFFECT.getKey(checked.getEffect().value())).toString()).sorted().toList();
            if (effect) {
                var expected = new Installed(selected.effect(), selected.duration(), selected.amplifier(), true, ticks);
                test.assertTrue(e.attempts == 1 && e.installed.equals(List.of(expected))
                    && active.equals(List.of(selected.effect())),
                    "Expected only the documented effect at native completion: " + e.installed);
            } else {
                test.assertTrue(e.attempts == 0 && e.installed.isEmpty() && active.isEmpty(),
                    "Cancelled or different food attempted/applied an effect");
            }
            test.assertTrue(b.attempts == 0 && b.installed.isEmpty() && bystander.getActiveEffects().isEmpty()
                && ItemStack.matches(bystander.getMainHandItem(), idle)
                && ItemStack.matches(bystander.getOffhandItem(), idleOffhand)
                && bystander.getFoodData().getFoodLevel() == HUNGER && b.useTicks == 0,
                "Nearby holder was affected without consuming");
            record(name, Map.ofEntries(Map.entry("case", name), Map.entry("eater", eater.getUUID().toString()),
                Map.entry("bystander", bystander.getUUID().toString()), Map.entry("started_using", true),
                Map.entry("use_ticks", e.useTicks), Map.entry("attempts", e.attempts),
                Map.entry("effects", List.copyOf(e.installed)), Map.entry("active_effects", active),
                Map.entry("remaining_count", remaining.getCount()), Map.entry("food_level", eater.getFoodData().getFoodLevel()),
                Map.entry("bystander_use_ticks", b.useTicks), Map.entry("bystander_attempts", b.attempts),
                Map.entry("bystander_effects", List.copyOf(b.installed)),
                Map.entry("bystander_active_count", bystander.getActiveEffects().size()),
                Map.entry("bystander_food_level", bystander.getFoodData().getFoodLevel()),
                Map.entry("bystander_remaining_count", bystander.getMainHandItem().getCount()),
                Map.entry("bystander_offhand_count", bystander.getOffhandItem().getCount()),
                Map.entry("original_item", selected.id().toString()), Map.entry("jar_sha256", jarDigest)));
            TRACKED.remove(eater);
            TRACKED.remove(bystander);
            var players = test.getLevel().getServer().getPlayerList();
            players.remove(eater);
            players.remove(bystander);
            test.succeed();
        });
    }
}
