package bedrockport.ageprobe;

import com.google.gson.Gson;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import net.fabricmc.fabric.api.client.gametest.v1.FabricClientGameTest;
import net.fabricmc.fabric.api.client.gametest.v1.context.ClientGameTestContext;
import net.minecraft.client.gui.screens.worldselection.WorldCreationUiState.SelectedGameMode;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.resources.Identifier;
import net.minecraft.world.entity.EntityType;
import net.minecraft.world.level.levelgen.presets.WorldPresets;

public final class HingeAgeTest implements FabricClientGameTest {
    record Draw(float age, float speed, float walk, float x, float y, float z) {}

    private static final int[][] WINDOWS = {{4, 9}, {12, 18}, {26, 34}};
    private static final List<Draw> draws = new ArrayList<>();
    private static EntityType<?> target;

    public static boolean isHinge(EntityType<?> type) { return target != null && type == target; }

    // The draw and completion callbacks run on the client thread.
    public static void observe(float age, float speed, float walk, float x, float y, float z) {
        if (draws.size() == WINDOWS.length) return;
        int[] window = WINDOWS[draws.size()];
        if (age >= window[0] && age < window[1]) draws.add(new Draw(age, speed, walk, x, y, z));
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
            server.runCommand("gamerule minecraft:spawn_mobs false");
            server.runCommand("tp @p 0.5 -59 6.5 180 15");
            world.getConnection().waitForChunksRender();
            world.getConnection().waitForClientboundPackets();
            context.runOnClient(client -> {
                target = BuiltInRegistries.ENTITY_TYPE.getOptional(Identifier.parse(id)).orElseThrow();
            });
            // No tempting item or cow: the ordinary mob has no reason to walk.
            server.runCommand("summon " + id + " -2.5 -60 0.5 {Silent:1b}");
            context.waitFor(client -> draws.size() == WINDOWS.length, 80);
            context.runOnClient(client -> {
                if (draws.size() != WINDOWS.length) throw new AssertionError("Missing age samples: " + draws);
                try {
                    Files.writeString(Path.of(System.getProperty("bedrockport.probe.report")), new Gson().toJson(draws));
                } catch (IOException exception) {
                    throw new UncheckedIOException(exception);
                }
            });
        }
    }
}
