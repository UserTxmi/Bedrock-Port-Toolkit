package bedrockport.ageprobe;

import com.google.gson.Gson;
import java.awt.image.BufferedImage;
import javax.imageio.ImageIO;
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
import net.minecraft.client.model.geom.ModelPart;
import net.minecraft.client.renderer.entity.state.LivingEntityRenderState;
import net.minecraft.client.renderer.feature.ModelFeatureRenderer;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.resources.Identifier;
import net.minecraft.world.entity.EntityType;
import net.minecraft.world.level.levelgen.presets.WorldPresets;

public final class HingeAgeTest implements FabricClientGameTest {
    record Draw(float age, float speed, float walk, float x, float y, float z,
                String entity, String texture, String texture_sha256,
                double world_x, double world_y, double world_z) {}
    record Markers(int red, int cyan, int red_x, int cyan_x, int width, int height) {}
    record Receipt(List<Draw> draws, Markers baseline, Markers rendered) {}
    private static final Identifier ID = Identifier.parse("behavior_probe:hinge");
    private static final Identifier TEXTURE = Identifier.parse("bedrock_port_generated:textures/entity/preview.png");

    private static final int[][] WINDOWS = {{4, 8}, {9, 13}, {18, 20}, {20, 22}, {24, 28}, {44, 48}};
    private static final List<Draw> draws = new ArrayList<>();
    private static EntityType<?> target;

    public static boolean isHinge(EntityType<?> type) { return target != null && type == target; }

    static boolean hasVisibleAuthoredCube(ModelPart bone, int expectedParts) {
        // The authored fixture has one direct cube0 leaf per bone. PreviewModel
        // puts geometry on those leaves; ModelPart.isEmpty checks only local cubes.
        if (!bone.visible || bone.skipDraw || !bone.hasChild("cube0")
                || bone.getAllParts().size() != expectedParts) return false;
        var cube = bone.getChild("cube0");
        return cube.visible && !cube.skipDraw && !cube.isEmpty() && cube.getAllParts().size() == 1;
    }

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
        var root = submit.model().root();
        var ground = root.getChild("ground");
        var stem = ground.getChild("bone0");
        var tip = stem.getChild("bone1");
        // Stem contains itself, its cube leaf, and the tip with its cube leaf.
        if (state.isInvisible || !root.visible || !ground.visible ||
            !hasVisibleAuthoredCube(stem, 4) || !hasVisibleAuthoredCube(tip, 2))
            throw new AssertionError("Ordinary Hinge produced no visible authored stem/tip cube leaves");
        try (var resource = Minecraft.getInstance().getResourceManager().getResource(TEXTURE)
                 .orElseThrow(() -> new AssertionError("Missing loaded texture " + TEXTURE)).open()) {
            String digest = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(resource.readAllBytes()));
            draws.add(new Draw(age, state.walkAnimationSpeed, state.walkAnimationPos, stem.x, stem.y, stem.z,
                exactEntity.toString(), TEXTURE.toString(), digest, state.x, state.y, state.z));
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
            server.runCommand("tp @p 0.5 -60 4.5 180 15");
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
            Markers baseline = markers(context.takeScreenshot("ordinary-age-before"));
            if (baseline.red != 0 || baseline.cyan != 0) throw new AssertionError("Unclean framebuffer control");
            // No tempting item or cow: the ordinary mob has no reason to walk.
            server.runCommand("summon " + id + " 0.5 -60 0.5 {Silent:1b}");
            context.waitFor(client -> draws.size() == WINDOWS.length, 80);
            Markers rendered = markers(context.takeScreenshot("ordinary-age-drawn"));
            if (Math.min(rendered.red, rendered.cyan) < 24 || rendered.red_x - rendered.cyan_x < 6
                || rendered.width != baseline.width || rendered.height != baseline.height)
                throw new AssertionError("Ordinary Hinge missing expected visible markers");
            context.runOnClient(client -> {
                if (draws.size() != WINDOWS.length) throw new AssertionError("Missing age samples: " + draws);
                try {
                    Files.writeString(Path.of(System.getProperty("bedrockport.probe.report")), new Gson().toJson(new Receipt(List.copyOf(draws), baseline, rendered)),
                        StandardOpenOption.WRITE, StandardOpenOption.CREATE_NEW);
                } catch (IOException exception) {
                    throw new UncheckedIOException(exception);
                }
            });
        }
    }
    private static Markers markers(Path screenshot) {
        try {
            BufferedImage pixels = ImageIO.read(screenshot.toFile());
            if (pixels == null || pixels.getWidth() < 300 || pixels.getHeight() < 200)
                throw new AssertionError("Invalid framebuffer capture");
            int red = 0, cyan = 0, redX = 0, cyanX = 0;
            int width = pixels.getWidth(), height = pixels.getHeight();
            for (int y = height / 4; y < height * 3 / 4; y++) {
                for (int x = width / 4; x < width * 3 / 4; x++) {
                    int rgb = pixels.getRGB(x, y);
                    int r = (rgb >> 16) & 255, g = (rgb >> 8) & 255, b = rgb & 255;
                    if (r > 75 && g * 3 < r && b * 3 < r) { red++; redX += x; }
                    if (g > 75 && b > 75 && r * 3 < g && r * 3 < b) { cyan++; cyanX += x; }
                }
            }
            return new Markers(red, cyan, red == 0 ? 0 : redX / red, cyan == 0 ? 0 : cyanX / cyan, width, height);
        } catch (IOException error) {
            throw new UncheckedIOException(error);
        }
    }
}
