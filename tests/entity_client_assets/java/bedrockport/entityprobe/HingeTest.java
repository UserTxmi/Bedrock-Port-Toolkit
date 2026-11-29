package bedrockport.entityprobe;

import com.google.gson.Gson;
import java.awt.image.BufferedImage;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.file.Files;
import java.nio.file.Path;
import javax.imageio.ImageIO;
import net.fabricmc.fabric.api.client.gametest.v1.FabricClientGameTest;
import net.fabricmc.fabric.api.client.gametest.v1.context.ClientGameTestContext;
import net.minecraft.client.gui.screens.worldselection.WorldCreationUiState.SelectedGameMode;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.resources.Identifier;
import net.minecraft.world.entity.EntityType;
import net.minecraft.world.level.levelgen.presets.WorldPresets;

public final class HingeTest implements FabricClientGameTest {
    record Sample(float age, float[] root, float[] tip, float[] tip_axis) {}
    private record Frame(int before_red, int before_cyan, int red, int cyan, int red_x, int cyan_x) {}
    private record Report(Sample[] samples, Frame frame) {}
    private record Markers(int red, int cyan, int redX, int cyanX) {}

    private static EntityType<?> target;
    private static final Sample[] samples = new Sample[3];

    public static boolean isTarget(EntityType<?> type) { return type != null && type == target; }
    public static boolean hasSample(int slot) { return samples[slot] != null; }

    public static void observe(int slot, float age, float[] origin, float[] tip, float[] axis) {
        samples[slot] = new Sample(age, origin, tip, axis);
    }

    @Override
    public void runTest(ClientGameTestContext context) {
        String id = System.getProperty("bedrockport.probe.entity");
        Frame frame;
        try (var world = context.worldBuilder().adjustSettings(settings -> {
            settings.setSeed("62231");
            settings.setGameMode(SelectedGameMode.CREATIVE);
            settings.setWorldType(settings.getNormalPresetList().stream()
                .filter(entry -> entry.preset().is(WorldPresets.FLAT)).findFirst().orElseThrow());
        }).create()) {
            var server = world.getServer();
            server.runCommand("time set noon");
            server.runCommand("weather clear");
            server.runCommand("tp @p 0.5 -60 4.5 180 15");
            world.getConnection().waitForChunksRender();
            world.getConnection().waitForClientboundPackets();
            context.waitTicks(5);
            Markers control = markers(context.takeScreenshot("hinge-control"));
            context.runOnClient(client -> {
                target = BuiltInRegistries.ENTITY_TYPE.getValue(Identifier.parse(id));
                if (target == null || !id.equals(BuiltInRegistries.ENTITY_TYPE.getKey(target).toString())) {
                    throw new AssertionError("generated entity is not registered: " + id);
                }
            });
            server.runCommand("summon " + id + " 0.5 -60 0.5 {NoAI:1b,NoGravity:1b,Silent:1b}");
            // Evidence comes only from the native model feature path, not a direct renderer call.
            int ticks = context.waitFor(client -> samples[2] != null, 100);
            if (samples[2] == null) throw new AssertionError("no late model draw sample after " + ticks + " ticks");
            Markers drawn = markers(context.takeScreenshot("hinge-drawn"));
            frame = new Frame(control.red, control.cyan, drawn.red, drawn.cyan, drawn.redX, drawn.cyanX);
        }
        try {
            Files.writeString(Path.of(System.getProperty("bedrockport.probe.report")),
                new Gson().toJson(new Report(samples, frame)));
        } catch (IOException exception) {
            throw new UncheckedIOException(exception);
        }
    }

    private static Markers markers(Path image) {
        try {
            BufferedImage pixels = ImageIO.read(image.toFile());
            int red = 0, cyan = 0, redX = 0, cyanX = 0;
            for (int y = pixels.getHeight() / 4; y < pixels.getHeight() * 3 / 4; y++) {
                for (int x = pixels.getWidth() / 4; x < pixels.getWidth() * 3 / 4; x++) {
                    int rgb = pixels.getRGB(x, y);
                    int r = (rgb >> 16) & 255, g = (rgb >> 8) & 255, b = rgb & 255;
                    if (r > 75 && g * 3 < r && b * 3 < r) { red++; redX += x; }
                    if (g > 75 && b > 75 && r * 3 < g && r * 3 < b) { cyan++; cyanX += x; }
                }
            }
            return new Markers(red, cyan, red == 0 ? 0 : redX / red, cyan == 0 ? 0 : cyanX / cyan);
        } catch (IOException exception) {
            throw new UncheckedIOException(exception);
        }
    }
}
