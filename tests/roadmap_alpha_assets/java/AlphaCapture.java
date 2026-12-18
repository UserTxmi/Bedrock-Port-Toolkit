package bedrockport.alphaprobe;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import javax.imageio.ImageIO;
import net.fabricmc.fabric.api.client.gametest.v1.FabricClientGameTest;
import net.fabricmc.fabric.api.client.gametest.v1.context.ClientGameTestContext;
import net.fabricmc.fabric.api.client.gametest.v1.screenshot.TestScreenshotOptions;
import net.minecraft.client.CameraType;
import net.minecraft.client.gui.screens.worldselection.WorldCreationUiState.SelectedGameMode;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.resources.Identifier;
import net.minecraft.world.level.levelgen.presets.WorldPresets;

public final class AlphaCapture implements FabricClientGameTest {
    private static final String ID = "bedrock_port_generated:preview";
    private static final int SIDE = 64;

    private static void capture(ClientGameTestContext context, Path frames, String label) throws IOException {
        context.runOnClient(client -> {
            if (client.gui.screen() != null || client.gui.overlay() != null || !client.gui.hud.isHidden()) {
                throw new AssertionError("Expected unobstructed native frame: " + label);
            }
        });
        var shot = TestScreenshotOptions.of("alpha-" + label)
            .withSize(854, 480).withDestinationDir(frames);
        var image = ImageIO.read(context.takeScreenshot(shot).toFile());
        if (image == null) throw new IOException("Missing screenshot");
        int span = Math.min(image.getWidth(), image.getHeight()) / 3;
        if (span < SIDE) throw new IOException("Framebuffer too small");
        int x0 = (image.getWidth() - span) / 2, y0 = (image.getHeight() - span) / 2;
        try (var out = Files.newOutputStream(frames.resolve(label + ".ppm"))) {
            out.write(("P6\n" + SIDE + " " + SIDE + "\n255\n").getBytes(StandardCharsets.US_ASCII));
            byte[] row = new byte[SIDE * 3];
            for (int y = 0; y < SIDE; y++) {
                for (int x = 0; x < SIDE; x++) {
                    int rgb = image.getRGB(x0 + (2*x + 1) * span / (2*SIDE),
                                           y0 + (2*y + 1) * span / (2*SIDE));
                    row[3*x] = (byte) (rgb >> 16);
                    row[3*x + 1] = (byte) (rgb >> 8);
                    row[3*x + 2] = (byte) rgb;
                }
                out.write(row);
            }
        }
    }

    @Override public void runTest(ClientGameTestContext context) {
        Path frames = Path.of(System.getProperty("bedrockport.alpha.frames"));
        try (var world = context.worldBuilder().adjustSettings(settings -> {
            settings.setSeed("62231");
            settings.setGameMode(SelectedGameMode.CREATIVE);
            settings.setWorldType(settings.getNormalPresetList().stream()
                .filter(entry -> entry.preset().is(WorldPresets.FLAT)).findFirst().orElseThrow());
        }).create()) {
            Files.createDirectory(frames);
            context.runOnClient(client -> {
                if (!client.gui.hud.isHidden()) client.gui.hud.toggle();
                client.options.setCameraType(CameraType.FIRST_PERSON);
                client.options.bobView().set(false);
                client.options.fov().set(70);
                client.options.fovEffectScale().set(0.0);
                if (!BuiltInRegistries.ENTITY_TYPE.containsKey(Identifier.parse(ID))) {
                    throw new AssertionError("The generated preview was not registered");
                }
            });
            var server = world.getServer();
            server.runCommand("time set noon");
            server.runCommand("weather clear");
            server.runCommand("gamerule minecraft:advance_time false");
            server.runCommand("gamerule minecraft:advance_weather false");
            server.runCommand("gamerule minecraft:spawn_mobs false");
            server.runCommand("fill -2 -60 -1 2 -54 5 minecraft:air");
            server.runCommand("fill -2 -61 -1 2 -61 5 minecraft:stone");
            server.runCommand("tp @p 0.5 -60 4.5 180 0");
            world.getConnection().waitForChunksRender();
            world.getConnection().waitForClientboundPackets();
            context.waitTicks(20);
            for (String scene : new String[]{"dark", "light"}) {
                Path out = Files.createDirectory(frames.resolve(scene));
                String backing = scene.equals("dark") ? "black_concrete" : "white_concrete";
                server.runCommand("fill -7 -64 -2 7 -50 -2 minecraft:" + backing);
                world.getConnection().waitForClientboundPackets();
                world.getConnection().waitForChunksRender();
                context.waitTicks(20);
                capture(context, out, "before");
                // The pane spans +/-0.5 around its origin; aim it at standing eye height.
                server.runCommand("summon " + ID + " 0.5 -58.375 0.5 {NoAI:1b,NoGravity:1b,Silent:1b,Rotation:[0.0f,0.0f]}");
                world.getConnection().waitForClientboundPackets();
                context.waitTicks(20);
                capture(context, out, "drawn");
                // Remove the control outside the sampled area, avoiding death particles there.
                server.runCommand("tp @e[type=" + ID + "] 30 -58 30");
                server.runCommand("kill @e[type=" + ID + "]");
                world.getConnection().waitForClientboundPackets();
                context.waitTicks(35);
                capture(context, out, "after");
            }
        } catch (IOException ex) {
            throw new UncheckedIOException(ex);
        }
    }
}
