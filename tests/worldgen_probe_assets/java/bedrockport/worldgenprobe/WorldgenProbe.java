package bedrockport.worldgenprobe;

import com.google.gson.Gson;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.util.ArrayList;
import java.util.List;
import net.fabricmc.api.ModInitializer;
import net.fabricmc.fabric.api.event.lifecycle.v1.ServerLifecycleEvents;
import net.minecraft.SharedConstants;
import net.minecraft.core.BlockPos;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.resources.Identifier;
import net.minecraft.server.MinecraftServer;
import net.minecraft.world.level.Level;
import net.minecraft.world.level.biome.MultiNoiseBiomeSource;
import net.minecraft.world.level.biome.MultiNoiseBiomeSourceParameterLists;
import net.minecraft.world.level.chunk.LevelChunk;
import net.minecraft.world.level.chunk.status.ChunkStatus;
import net.minecraft.world.level.levelgen.NoiseBasedChunkGenerator;
import net.minecraft.world.level.levelgen.NoiseGeneratorSettings;

public final class WorldgenProbe implements ModInitializer {
    private record Sample(int x, int z, boolean full, int count) {}
    private record Report(String version, String dimension, String noise, long seed, String marker,
                          int min_y, int max_y, List<Sample> chunks) {}

    @Override
    public void onInitialize() {
        ServerLifecycleEvents.SERVER_STARTED.register(WorldgenProbe::sample);
    }

    private static void sample(MinecraftServer server) {
        try {
            var level = server.overworld();
            var source = level.getChunkSource();
            if (!server.isDedicatedServer() || !level.dimension().equals(Level.OVERWORLD)
                    || !(source.getGenerator() instanceof NoiseBasedChunkGenerator noise)
                    || !noise.generatorSettings().is(NoiseGeneratorSettings.OVERWORLD)
                    || !(noise.getBiomeSource() instanceof MultiNoiseBiomeSource biomes)
                    || !biomes.stable(MultiNoiseBiomeSourceParameterLists.OVERWORLD)) {
                throw new IllegalStateException("probe requires the normal Overworld generator");
            }
            var markerId = Identifier.parse(System.getProperty("bedrockport.probe.marker"));
            var marker = BuiltInRegistries.BLOCK.getOptional(markerId).orElseThrow();
            int minY = -32, maxY = -16;
            var results = new ArrayList<Sample>();
            var pos = new BlockPos.MutableBlockPos();
            for (int x = 32; x <= 35; x++) {
                for (int z = 32; z <= 35; z++) {
                    var loaded = source.getChunk(x, z, ChunkStatus.FULL, true);
                    if (!(loaded instanceof LevelChunk chunk) || chunk.getPersistedStatus() != ChunkStatus.FULL
                            || chunk.getPos().x() != x || chunk.getPos().z() != z) {
                        throw new IllegalStateException("chunk did not finish: " + x + "," + z);
                    }
                    int count = 0;
                    for (int bx = x * 16; bx < (x + 1) * 16; bx++) {
                        for (int bz = z * 16; bz < (z + 1) * 16; bz++) {
                            for (int y = minY; y <= maxY; y++) {
                                if (chunk.getBlockState(pos.set(bx, y, bz)).is(marker)) count++;
                            }
                        }
                    }
                    results.add(new Sample(x, z, true, count));
                }
            }
            var report = new Report(SharedConstants.getCurrentVersion().name(),
                    level.dimension().identifier().toString(), NoiseGeneratorSettings.OVERWORLD.identifier().toString(),
                    level.getSeed(), markerId.toString(), minY, maxY, results);
            Files.writeString(Path.of("sample.json"), new Gson().toJson(report) + "\n",
                    StandardOpenOption.CREATE_NEW);
        } catch (IOException e) {
            throw new UncheckedIOException(e);
        } finally {
            server.halt(false);
        }
    }
}
