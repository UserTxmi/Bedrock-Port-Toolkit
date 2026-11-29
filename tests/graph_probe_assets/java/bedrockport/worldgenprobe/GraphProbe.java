package bedrockport.worldgenprobe;

import com.google.gson.Gson;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import net.fabricmc.api.ModInitializer;
import net.fabricmc.fabric.api.event.lifecycle.v1.ServerLifecycleEvents;
import net.minecraft.SharedConstants;
import net.minecraft.core.BlockPos;
import net.minecraft.server.MinecraftServer;
import net.minecraft.world.level.Level;
import net.minecraft.world.level.biome.MultiNoiseBiomeSource;
import net.minecraft.world.level.biome.MultiNoiseBiomeSourceParameterLists;
import net.minecraft.world.level.block.Block;
import net.minecraft.world.level.block.Blocks;
import net.minecraft.world.level.chunk.LevelChunk;
import net.minecraft.world.level.chunk.status.ChunkStatus;
import net.minecraft.world.level.levelgen.NoiseBasedChunkGenerator;
import net.minecraft.world.level.levelgen.NoiseGeneratorSettings;

public final class GraphProbe implements ModInitializer {
    private static final int MIN_Y = -64, MAX_Y = 319;
    private static final Map<Block, String> MARKERS = Map.of(
            Blocks.BONE_BLOCK, "stem", Blocks.CHISELED_TUFF_BRICKS, "leaf", Blocks.CARVED_PUMPKIN, "anchor",
            Blocks.CRYING_OBSIDIAN, "choice_a", Blocks.EMERALD_BLOCK, "choice_b", Blocks.CHISELED_TUFF, "fallthrough");
    private record Sample(int x, int z, boolean full, String terrain, Map<String, List<int[]>> markers) {}
    private record Report(String version, String dimension, String noise, long seed,
                          int min_y, int max_y, List<Sample> chunks) {}

    @Override
    public void onInitialize() {
        ServerLifecycleEvents.SERVER_STARTED.register(GraphProbe::sample);
    }

    private static void sample(MinecraftServer server) {
        try {
            var level = server.overworld();
            var chunks = level.getChunkSource();
            if (!server.isDedicatedServer() || !level.dimension().equals(Level.OVERWORLD)
                    || !(chunks.getGenerator() instanceof NoiseBasedChunkGenerator noise)
                    || !noise.generatorSettings().is(NoiseGeneratorSettings.OVERWORLD)
                    || !(noise.getBiomeSource() instanceof MultiNoiseBiomeSource biomes)
                    || !biomes.stable(MultiNoiseBiomeSourceParameterLists.OVERWORLD)
                    || level.getMinY() != MIN_Y || level.getHeight() != MAX_Y - MIN_Y + 1) {
                throw new IllegalStateException("probe requires the normal Overworld generator and height");
            }
            var region = new ArrayList<LevelChunk>();
            for (int x = -16; x <= -15; x++) {
                for (int z = 32; z <= 33; z++) {
                    var loaded = chunks.getChunk(x, z, ChunkStatus.FULL, true);
                    if (!(loaded instanceof LevelChunk chunk) || chunk.getPersistedStatus() != ChunkStatus.FULL
                            || chunk.getPos().x() != x || chunk.getPos().z() != z) {
                        throw new IllegalStateException("chunk did not finish: " + x + "," + z);
                    }
                    region.add(chunk);
                }
            }
            var results = new ArrayList<Sample>();
            var pos = new BlockPos.MutableBlockPos();
            for (var chunk : region) {
                int x = chunk.getPos().x(), z = chunk.getPos().z();
                Map<String, List<int[]>> markers = new LinkedHashMap<>();
                MARKERS.values().stream().sorted().forEach(name -> markers.put(name, new ArrayList<>()));
                var terrain = MessageDigest.getInstance("SHA-256");
                for (int bx = x * 16; bx < (x + 1) * 16; bx++) {
                    for (int bz = z * 16; bz < (z + 1) * 16; bz++) {
                        // Feature list changes can alter vanilla decoration RNG. Compare only base terrain.
                        var base = noise.getBaseColumn(bx, bz, level, chunks.randomState());
                        for (int y = MIN_Y; y <= MAX_Y; y++) {
                            var state = chunk.getBlockState(pos.set(bx, y, bz));
                            var marker = MARKERS.get(state.getBlock());
                            if (marker != null) markers.get(marker).add(new int[]{bx, y, bz});
                            int id = Block.getId(base.getBlock(y));
                            terrain.update((byte)(id >>> 24));
                            terrain.update((byte)(id >>> 16));
                            terrain.update((byte)(id >>> 8));
                            terrain.update((byte)id);
                        }
                    }
                }
                results.add(new Sample(x, z, true, HexFormat.of().formatHex(terrain.digest()), markers));
            }
            var report = new Report(SharedConstants.getCurrentVersion().name(), level.dimension().identifier().toString(),
                    NoiseGeneratorSettings.OVERWORLD.identifier().toString(), level.getSeed(), MIN_Y, MAX_Y, results);
            Files.writeString(Path.of("sample.json"), new Gson().toJson(report) + "\n", StandardOpenOption.CREATE_NEW);
        } catch (Exception error) {
            throw new IllegalStateException("graph probe failed", error);
        } finally {
            server.halt(false);
        }
    }
}
