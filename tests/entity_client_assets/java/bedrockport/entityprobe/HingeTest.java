package bedrockport.entityprobe;

import com.google.gson.Gson;
import java.awt.image.BufferedImage;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import javax.imageio.ImageIO;
import net.fabricmc.fabric.api.client.gametest.v1.FabricClientGameTest;
import net.fabricmc.fabric.api.client.gametest.v1.context.ClientGameTestContext;
import net.minecraft.client.gui.screens.worldselection.WorldCreationUiState.SelectedGameMode;
import net.minecraft.client.model.geom.ModelPart;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.resources.Identifier;
import net.minecraft.world.entity.EntityType;
import net.minecraft.world.level.levelgen.presets.WorldPresets;
import org.joml.Vector3f;

public final class HingeTest implements FabricClientGameTest {
    record Sample(float age, float[] root, float[] tip, float[] tip_axis) {}
    private record Frame(int before_red, int before_cyan, int red, int cyan, int red_x, int cyan_x) {}
    private record PrismFrame(int before_red, int before_cyan, int red, int cyan, int red_x, int cyan_x,
                              int red_y, int cyan_y) {}
    private record Report(Sample[] samples, Object frame) {}
    private record Markers(int red, int cyan, int redX, int cyanX, int redY, int cyanY) {}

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
        boolean prism = Boolean.getBoolean("bedrockport.probe.prism");
        String fixture = prism ? "prism" : "hinge";
        Object frame;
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
            Markers control = markers(context.takeScreenshot(fixture + "-control"));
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
            Markers drawn = markers(context.takeScreenshot(fixture + "-drawn"));
            if (prism) context.runOnClient(client -> checkGeneratedNormals());
            frame = prism
                ? new PrismFrame(control.red, control.cyan, drawn.red, drawn.cyan, drawn.redX, drawn.cyanX,
                    drawn.redY, drawn.cyanY)
                : new Frame(control.red, control.cyan, drawn.red, drawn.cyan, drawn.redX, drawn.cyanX);
        }
        try {
            Files.writeString(Path.of(System.getProperty("bedrockport.probe.report")),
                new Gson().toJson(new Report(samples, frame)));
        } catch (IOException exception) {
            throw new UncheckedIOException(exception);
        }
    }

    private static void checkGeneratedNormals() {
        float[] uv = {0, 0, 1, 1};
        // Keep Prism's visible plane unchanged. Ask the generated baker for a
        // separate, nondegenerate cube so every face can be checked by winding.
        var faces = Map.of("up", uv, "down", uv, "north", uv, "south", uv, "east", uv, "west", uv);
        ModelPart.Cube cube;
        try {
            var bake = Class.forName("bedrockport.entitypreview.PreviewFaces").getDeclaredMethod(
                "bake", float[].class, float[].class, float.class, Map.class, int.class, int.class);
            bake.setAccessible(true);
            cube = (ModelPart.Cube) bake.invoke(null, new float[] {-1, -2, -3}, new float[] {2, 4, 6},
                0f, faces, 16, 16);
        } catch (ReflectiveOperationException exception) {
            throw new AssertionError("could not inspect generated face normals", exception);
        }
        if (cube.polygons.length != 6) throw new AssertionError("expected six generated face polygons");
        List<String> mismatches = new ArrayList<>();
        for (var quad : cube.polygons) {
            var v = quad.vertices();
            var p = new Vector3f(v[0].x(), v[0].y(), v[0].z());
            var winding = new Vector3f(v[1].x(), v[1].y(), v[1].z()).sub(p)
                .cross(new Vector3f(v[2].x(), v[2].y(), v[2].z()).sub(p)).normalize();
            // The center is the origin, so an outward normal has a positive dot
            // product with any vertex on its face. No production corner table.
            float alignment = winding.dot(quad.normal());
            if (!(winding.dot(p) > 0 && Math.abs(alignment - 1) < 1e-6f)) {
                mismatches.add("normal " + quad.normal() + " versus winding " + winding + ": dot=" + alignment);
            }
        }
        if (!mismatches.isEmpty()) throw new AssertionError("generated face normals: " + mismatches);
    }

    private static Markers markers(Path image) {
        try {
            BufferedImage pixels = ImageIO.read(image.toFile());
            int red = 0, cyan = 0, redX = 0, cyanX = 0, redY = 0, cyanY = 0;
            for (int y = pixels.getHeight() / 4; y < pixels.getHeight() * 3 / 4; y++) {
                for (int x = pixels.getWidth() / 4; x < pixels.getWidth() * 3 / 4; x++) {
                    int rgb = pixels.getRGB(x, y);
                    int r = (rgb >> 16) & 255, g = (rgb >> 8) & 255, b = rgb & 255;
                    if (r > 75 && g * 3 < r && b * 3 < r) { red++; redX += x; redY += y; }
                    if (g > 75 && b > 75 && r * 3 < g && r * 3 < b) { cyan++; cyanX += x; cyanY += y; }
                }
            }
            return new Markers(red, cyan, red == 0 ? 0 : redX / red, cyan == 0 ? 0 : cyanX / cyan,
                red == 0 ? 0 : redY / red, cyan == 0 ? 0 : cyanY / cyan);
        } catch (IOException exception) {
            throw new UncheckedIOException(exception);
        }
    }
}
