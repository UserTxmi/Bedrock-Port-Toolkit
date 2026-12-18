package bedrockport.ageprobe;

import com.google.gson.Gson;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HexFormat;
import java.util.ArrayList;
import java.util.List;
import net.fabricmc.fabric.api.client.gametest.v1.FabricClientGameTest;
import net.fabricmc.fabric.api.client.gametest.v1.context.ClientGameTestContext;
import net.minecraft.client.Minecraft;
import net.minecraft.client.gui.screens.worldselection.WorldCreationUiState.SelectedGameMode;
import net.minecraft.client.renderer.entity.state.LivingEntityRenderState;
import net.minecraft.client.renderer.feature.ModelFeatureRenderer;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.resources.Identifier;
import net.minecraft.world.entity.EntityType;
import net.minecraft.world.level.levelgen.presets.WorldPresets;

public final class HingeAgeTest implements FabricClientGameTest {
    record Draw(float age, float speed, float walk, float x, float y, float z,
                String entity, String texture, String texture_sha256) {}
    private static final Identifier ID = Identifier.parse("behavior_probe:hinge");
    private static final Identifier TEXTURE = Identifier.parse("bedrock_port_generated:textures/entity/preview.png");

    private static final int[][] WINDOWS = {{4, 9}, {12, 18}, {26, 34}};
    private static final List<Draw> draws = new ArrayList<>();
    private static EntityType<?> target;

    public static boolean isHinge(EntityType<?> type) { return target != null && type == target; }

    // The draw and completion callbacks run on the client thread.
    public static void observe(ModelFeatureRenderer.Submit<?> submit, LivingEntityRenderState state) {
        if (draws.size() == WINDOWS.length) return;
        int[] window = WINDOWS[draws.size()];
        float age = state.ageInTicks;
        if (!(age >= window[0] && age < window[1])) return;
        var exactEntity = BuiltInRegistries.ENTITY_TYPE.getKey(state.entityType);
        if (!ID.equals(exactEntity)) throw new AssertionError("Unexpected entity draw: " + exactEntity);
        // For this normal visible mob, EntityModel uses Minecraft's memoized entity cutout.
        // Compare the actual submitted RenderType, not the file name or an assumed renderer class.
        if (submit.renderType() != submit.model().renderType(TEXTURE))
            throw new AssertionError("Hinge draw did not use ordinary converted texture " + TEXTURE);
        var stem = submit.model().root().getChild("ground").getChild("bone0");
        try (var resource = Minecraft.getInstance().getResourceManager().getResource(TEXTURE)
                 .orElseThrow(() -> new AssertionError("Missing loaded texture " + TEXTURE)).open()) {
            String digest = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(resource.readAllBytes()));
            draws.add(new Draw(age, state.walkAnimationSpeed, state.walkAnimationPos, stem.x, stem.y, stem.z,
                exactEntity.toString(), TEXTURE.toString(), digest));
        } catch (IOException exception) {
            throw new UncheckedIOException(exception);
        } catch (NoSuchAlgorithmException exception) {
            throw new IllegalStateException("Missing SHA-256", exception);
        }
    }

    @Override
    public void runTest(ClientGameTestContext context) {
        String id = System.getProperty("bedrockport.probe.entity");
        if (!ID.toString().equals(id)) throw new AssertionError("Expected original Hinge entity registry ID");
        try (var world = context.worldBuilder().adjustSettings(settings -> {
            settings.setSeed("62231");
            settings.setGameMode(SelectedGameMode.CREATIVE);
            settings.setWorldType(settings.getNormalPresetList().stream()
                .filter(entry -> entry.preset().is(WorldPresets.FLAT)).findFirst().orElseThrow());
        }).create()) {
            var server = world.getServer();
            server.runCommand("time set noon");
            server.runCommand("weather clear");
            server.runCommand("gamerule minecraft:spawn_mobs false");
            server.runCommand("tp @p 0.5 -59 6.5 180 15");
            world.getConnection().waitForChunksRender();
            world.getConnection().waitForClientboundPackets();
            context.runOnClient(client -> {
                if (target != null || !draws.isEmpty()) throw new AssertionError("Reused client probe state");
                target = BuiltInRegistries.ENTITY_TYPE.getOptional(ID).orElseThrow();
            });
            context.waitTicks(5);
            context.runOnClient(client -> {
                if (!draws.isEmpty()) throw new AssertionError("Hinge observed before summon");
            });
            // No tempting item or cow: the ordinary mob has no reason to walk.
            server.runCommand("summon " + id + " -2.5 -60 0.5 {Silent:1b}");
            context.waitFor(client -> draws.size() == WINDOWS.length, 80);
            context.runOnClient(client -> {
                if (draws.size() != WINDOWS.length) throw new AssertionError("Missing age samples: " + draws);
                try {
                    Files.writeString(Path.of(System.getProperty("bedrockport.probe.report")), new Gson().toJson(draws),
                        StandardOpenOption.WRITE, StandardOpenOption.CREATE_NEW);
                } catch (IOException exception) {
                    throw new UncheckedIOException(exception);
                }
            });
        }
    }
}
