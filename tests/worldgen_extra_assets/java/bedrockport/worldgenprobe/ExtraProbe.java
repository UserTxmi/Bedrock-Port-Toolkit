package bedrockport.worldgenprobe;

import com.google.gson.Gson;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.List;
import net.fabricmc.api.ModInitializer;
import net.fabricmc.fabric.api.event.lifecycle.v1.ServerLifecycleEvents;
import net.minecraft.SharedConstants;
import net.minecraft.core.BlockPos;
import net.minecraft.core.QuartPos;
import net.minecraft.resources.ResourceKey;
import net.minecraft.server.MinecraftServer;
import net.minecraft.world.level.Level;
import net.minecraft.world.level.biome.Biome;
import net.minecraft.world.level.biome.Biomes;
import net.minecraft.world.level.biome.MultiNoiseBiomeSource;
import net.minecraft.world.level.biome.MultiNoiseBiomeSourceParameterLists;
import net.minecraft.world.level.block.Block;
import net.minecraft.world.level.block.Blocks;
import net.minecraft.world.level.chunk.LevelChunk;
import net.minecraft.world.level.chunk.status.ChunkStatus;
import net.minecraft.world.level.levelgen.NoiseBasedChunkGenerator;
import net.minecraft.world.level.levelgen.NoiseGeneratorSettings;
import net.minecraft.world.level.levelgen.RandomState;

public final class ExtraProbe implements ModInitializer {
    private record Site(int x, int z, ResourceKey<Biome> biome) {}
    private record Sample(int x, int z, String biome, boolean full, int decoration,
                          int eligible_columns, int[] ore, String terrain) {}
    private record Report(String version, String dimension, String noise, long seed,
                          int min_y, int max_y, List<Sample> chunks) {}

    @Override
    public void onInitialize() {
        ServerLifecycleEvents.SERVER_STARTED.register(ExtraProbe::sample);
    }

    // Select a 2x2 region using only biome noise (no chunks/blocks read). Check a
    // one-chunk margin and all surface-relevant quart cells at three elevations.
    private static Site locate(MultiNoiseBiomeSource source, RandomState random, ResourceKey<Biome> biome) {
        var resolver = source.createUncachedResolver(random);
        int[] surfaceQuartY = {16, 20, 24};
        for (int radius = 0; radius <= 256; radius += 4) {
            for (int x = -radius; x <= radius; x += 4) {
                for (int z = -radius; z <= radius; z += 4) {
                    if (Math.max(Math.abs(x), Math.abs(z)) != radius) continue;
                    boolean matches = true;
                    region: for (int qx = (x - 1) * 4; qx < (x + 3) * 4; qx++) {
                        for (int qz = (z - 1) * 4; qz < (z + 3) * 4; qz++) {
                            for (int qy : surfaceQuartY) {
                                if (!resolver.getNoiseBiome(qx, qy, qz).is(biome)) {
                                    matches = false;
                                    break region;
                                }
                            }
                        }
                    }
                    if (matches) return new Site(x, z, biome);
                }
            }
        }
        throw new IllegalStateException("no biome region found: " + biome.identifier());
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
                    || level.getMinY() != -64 || level.getHeight() != 384) {
                throw new IllegalStateException("probe requires the normal Overworld generator and height");
            }
            var sites = List.of(locate(biomes, chunks.randomState(), Biomes.DESERT),
                                locate(biomes, chunks.randomState(), Biomes.PLAINS));
            var results = new ArrayList<Sample>();
            var pos = new BlockPos.MutableBlockPos();
            for (var site : sites) {
                for (int x = site.x(); x <= site.x() + 1; x++) {
                    for (int z = site.z(); z <= site.z() + 1; z++) {
                        var loaded = chunks.getChunk(x, z, ChunkStatus.FULL, true);
                        if (!(loaded instanceof LevelChunk chunk) || chunk.getPersistedStatus() != ChunkStatus.FULL
                                || chunk.getPos().x() != x || chunk.getPos().z() != z) {
                            throw new IllegalStateException("chunk did not finish: " + x + "," + z);
                        }
                        var ore = new int[384];
                        var terrain = MessageDigest.getInstance("SHA-256");
                        int decoration = 0, eligible = 0;
                        for (int bx = x * 16; bx < (x + 1) * 16; bx++) {
                            for (int bz = z * 16; bz < (z + 1) * 16; bz++) {
                                // Compare the generator's unpopulated terrain, not vanilla decoration:
                                // a changed feature list can also change vanilla feature RNG indices.
                                var base = noise.getBaseColumn(bx, bz, level, chunks.randomState());
                                int top = 320, beaconY = Integer.MIN_VALUE;
                                for (int y = 319; y >= -64; y--) {
                                    var state = chunk.getBlockState(pos.set(bx, y, bz));
                                    if (state.is(Blocks.EMERALD_BLOCK)) ore[y + 64]++;
                                    if (state.is(Blocks.CRYING_OBSIDIAN)) {
                                        if (beaconY != Integer.MIN_VALUE) {
                                            throw new IllegalStateException("two beacons in a column: " + pos);
                                        }
                                        beaconY = y;
                                        decoration++;
                                        state = Blocks.AIR.defaultBlockState();
                                    }
                                    if (top == 320 && !state.isAir()) top = y;
                                    int id = Block.getId(base.getBlock(y));
                                    terrain.update((byte)(id >>> 24));
                                    terrain.update((byte)(id >>> 16));
                                    terrain.update((byte)(id >>> 8));
                                    terrain.update((byte)id);
                                }
                                if (top < 319 && chunk.getBlockState(pos.set(bx, top, bz)).getFluidState().isEmpty()
                                        && (beaconY == top + 1 || chunk.getBlockState(pos.set(bx, top + 1, bz)).is(Blocks.AIR))
                                        && level.getBiome(pos.set(bx, top + 1, bz)).is(site.biome())
                                        && chunk.getNoiseBiome(QuartPos.fromBlock(bx), QuartPos.fromBlock(top + 1),
                                                               QuartPos.fromBlock(bz)).is(site.biome())) {
                                    eligible++;
                                    if (beaconY == Integer.MIN_VALUE || beaconY == top + 1) continue;
                                } else if (beaconY == Integer.MIN_VALUE) {
                                    continue;
                                }
                                throw new IllegalStateException("beacon not on sampled dry surface: " + pos);
                            }
                        }
                        results.add(new Sample(x, z, site.biome().identifier().toString(), true, decoration,
                                eligible, ore, HexFormat.of().formatHex(terrain.digest())));
                    }
                }
            }
            var report = new Report(SharedConstants.getCurrentVersion().name(), level.dimension().identifier().toString(),
                    NoiseGeneratorSettings.OVERWORLD.identifier().toString(), level.getSeed(), -64, 319, results);
            Files.writeString(Path.of("sample.json"), new Gson().toJson(report) + "\n", StandardOpenOption.CREATE_NEW);
        } catch (Exception error) {
            throw new IllegalStateException("extra probe failed", error);
        } finally {
            server.halt(false);
        }
    }
}
