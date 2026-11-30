package bedrockport.behaviorprobe;

import com.google.gson.Gson;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import net.fabricmc.fabric.api.client.gametest.v1.FabricClientGameTest;
import net.fabricmc.fabric.api.client.gametest.v1.context.ClientGameTestContext;
import net.minecraft.client.gui.screens.worldselection.WorldCreationUiState.SelectedGameMode;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.resources.Identifier;
import net.minecraft.world.entity.EntityType;
import net.minecraft.world.level.levelgen.presets.WorldPresets;

public final class HingeMotionTest implements FabricClientGameTest {
    record Draw(float age, float speed, float walk, float x, float y, float z) {}

    private static EntityType<?> target;
    private static volatile Draw idle;
    private static volatile Draw first;
    private static volatile Draw second;

    public static boolean isHinge(EntityType<?> type) { return target != null && type == target; }

    public static void observe(float age, float speed, float walk, float x, float y, float z) {
        var draw = new Draw(age, speed, walk, x, y, z);
        if (idle == null && speed == 0 && age > 4) idle = draw;
        if (idle == null || speed <= 0.05 || walk < 1) return;
        if (first == null) first = draw;
        if (second == null && walk > first.walk + 2 && (walk % 20) > (first.walk % 20) + 2) second = draw;
    }

    @Override
    public void runTest(ClientGameTestContext context) {
        String id = System.getProperty("bedrockport.probe.entity");
        try (var world = context.worldBuilder().adjustSettings(settings -> {
            settings.setSeed("62231");
            settings.setGameMode(SelectedGameMode.CREATIVE);
            settings.setWorldType(settings.getNormalPresetList().stream()
                .filter(entry -> entry.preset().is(WorldPresets.FLAT)).findFirst().orElseThrow());
        }).create()) {
            var server = world.getServer();
            server.runCommand("time set noon");
            server.runCommand("weather clear");
            server.runCommand("tp @p 0.5 -59 6.5 180 15");
            world.getConnection().waitForChunksRender();
            world.getConnection().waitForClientboundPackets();
            context.runOnClient(client -> {
                target = BuiltInRegistries.ENTITY_TYPE.getOptional(Identifier.parse(id)).orElseThrow();
            });
            server.runCommand("summon " + id + " -2.5 -60 0.5 {Silent:1b}");
            context.waitFor(client -> idle != null, 80);
            if (idle == null) throw new AssertionError("No idle Hinge draw");
            context.takeScreenshot("hinge-idle");
            // A vanilla cow provokes real pursuit, not a test-generated animation clock.
            server.runCommand("summon minecraft:cow 4.5 -60 0.5 {NoAI:1b,Silent:1b}");
            context.waitFor(client -> second != null, 100);
            if (second == null) throw new AssertionError("No two moving Hinge draw samples: " + first);
        }
        assertPose(idle, 0);
        assertPose(first, (first.walk % 20) / 20);
        assertPose(second, (second.walk % 20) / 20);
        try {
            Files.writeString(Path.of(System.getProperty("bedrockport.probe.report")),
                new Gson().toJson(List.of(idle, first, second)));
        } catch (IOException exception) {
            throw new UncheckedIOException(exception);
        }
    }

    private static void assertPose(Draw draw, double phase) {
        // Hand-authored stem pivot (1,8,0); authored slide reaches (4,2,3) at one second.
        if (!(Math.abs(draw.x - (-1 - 4 * phase)) < 0.002 && Math.abs(draw.y - (-8 - 2 * phase)) < 0.002
                && Math.abs(draw.z - 3 * phase) < 0.002)) {
            throw new AssertionError("Draw pose does not match authored walk phase " + phase + ": " + draw);
        }
    }
}
