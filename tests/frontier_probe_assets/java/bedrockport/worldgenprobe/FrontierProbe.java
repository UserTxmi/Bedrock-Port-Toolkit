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
import java.util.TreeSet;
import net.fabricmc.api.ModInitializer;
import net.fabricmc.fabric.api.event.lifecycle.v1.ServerLifecycleEvents;
import net.minecraft.SharedConstants;
import net.minecraft.core.BlockPos;
import net.minecraft.core.Direction;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.core.registries.Registries;
import net.minecraft.resources.Identifier;
import net.minecraft.resources.ResourceKey;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.world.level.Level;
import net.minecraft.world.level.biome.FixedBiomeSource;
import net.minecraft.world.level.biome.MultiNoiseBiomeSource;
import net.minecraft.world.level.biome.MultiNoiseBiomeSourceParameterLists;
import net.minecraft.world.level.block.Block;
import net.minecraft.world.level.block.Blocks;
import net.minecraft.world.level.block.state.BlockState;
import net.minecraft.world.level.block.state.properties.BlockStateProperties;
import net.minecraft.world.level.chunk.LevelChunk;
import net.minecraft.world.level.chunk.status.ChunkStatus;
import net.minecraft.world.level.levelgen.GenerationStep;
import net.minecraft.world.level.levelgen.NoiseBasedChunkGenerator;
import net.minecraft.world.level.levelgen.NoiseGeneratorSettings;

public final class FrontierProbe implements ModInitializer {
    private static final int MIN_Y = -64, MAX_Y = 319;
    private static final String SALTFLAT = "frontier_survey:saltflat", DRYBANK = "frontier_survey:drybank";
    private static final boolean EXTENDED = !"fixed".equals(System.getenv("WORLDGEN_FRONTIER_VARIANT"));
    private record Sundial(int[] corner, String facing, List<String> cells, List<Boolean> support) {}
    private record Sample(String dimension, String source, int x, int z, boolean full, String terrain,
                          TreeSet<String> biomes, int emerald, int tuff, List<Integer> tuff_heights,
                          List<Sundial> structures, int diamond) {}
    private record Report(String version, String noise, long seed, int min_y, int max_y,
                          Map<String, List<String>> attached, List<Sample> chunks) {}

    @Override
    public void onInitialize() {
        ServerLifecycleEvents.SERVER_STARTED.register(FrontierProbe::sample);
    }

    private static Map<String, List<String>> attachments(MinecraftServer server) {
        var registry = server.registryAccess().lookupOrThrow(Registries.BIOME);
        Map<String, List<String>> result = new LinkedHashMap<>();
        for (var name : List.of(SALTFLAT, DRYBANK)) {
            var biome = registry.getOrThrow(ResourceKey.create(Registries.BIOME, Identifier.parse(name))).value();
            var features = biome.getGenerationSettings().features();
            var attached = new ArrayList<String>();
            for (int step = 0; step < features.size(); step++) {
                for (var placed : features.get(step)) {
                    String id = placed.unwrapKey().orElseThrow().identifier().toString();
                    var expected = EXTENDED && id.equals("frontier_survey:tuff_rule")
                            ? GenerationStep.Decoration.UNDERGROUND_ORES : GenerationStep.Decoration.VEGETAL_DECORATION;
                    if (step != expected.ordinal()) {
                        throw new IllegalStateException("unexpected decoration step for " + name + ": " + id);
                    }
                    attached.add(id);
                }
            }
            attached.sort(String::compareTo);
            result.put(name, attached);
        }
        return result;
    }

    private static void sample(MinecraftServer server) {
        try {
            if (!server.isDedicatedServer()) throw new IllegalStateException("not a dedicated server");
            var attached = attachments(server);
            var results = new ArrayList<Sample>();
            scan(server.overworld(), null, results);
            for (String[] site : List.of(new String[]{"included", SALTFLAT}, new String[]{"excluded", DRYBANK})) {
                var dim = ResourceKey.create(Registries.DIMENSION, Identifier.parse("frontier_test:" + site[0]));
                scan(server.getLevel(dim), site[1], results);
            }
            var report = new Report(SharedConstants.getCurrentVersion().name(),
                    NoiseGeneratorSettings.OVERWORLD.identifier().toString(), server.overworld().getSeed(),
                    MIN_Y, MAX_Y, attached, results);
            Files.writeString(Path.of("sample.json"), new Gson().toJson(report) + "\n", StandardOpenOption.CREATE_NEW);
        } catch (Exception error) {
            throw new IllegalStateException("frontier probe failed", error);
        } finally {
            server.halt(false);
        }
    }

    private static void scan(ServerLevel level, String fixedBiome, List<Sample> results) throws Exception {
        if (level == null || level.getMinY() != MIN_Y || level.getHeight() != MAX_Y - MIN_Y + 1
                || !(level.getChunkSource().getGenerator() instanceof NoiseBasedChunkGenerator noise)
                || !noise.generatorSettings().is(NoiseGeneratorSettings.OVERWORLD)) {
            throw new IllegalStateException("expected an Overworld noise dimension: " + fixedBiome);
        }
        var source = noise.getBiomeSource();
        if (fixedBiome == null ? !(level.dimension().equals(Level.OVERWORLD) && source instanceof MultiNoiseBiomeSource multi
                && multi.stable(MultiNoiseBiomeSourceParameterLists.OVERWORLD))
                : !(source instanceof FixedBiomeSource fixed
                && fixed.getNoiseBiome(0, 0, 0).unwrapKey().orElseThrow().identifier().toString().equals(fixedBiome))) {
            throw new IllegalStateException("unexpected biome source: " + level.dimension());
        }
        var region = new ArrayList<LevelChunk>();
        for (int x = -16; x <= -15; x++) {
            for (int z = 32; z <= 33; z++) {
                var loaded = level.getChunkSource().getChunk(x, z, ChunkStatus.FULL, true);
                if (!(loaded instanceof LevelChunk chunk) || chunk.getPersistedStatus() != ChunkStatus.FULL
                        || chunk.getPos().x() != x || chunk.getPos().z() != z) {
                    throw new IllegalStateException("chunk did not finish: " + x + "," + z);
                }
                region.add(chunk);
            }
        }
        var cursor = new BlockPos.MutableBlockPos();
        for (var chunk : region) {
            int x = chunk.getPos().x(), z = chunk.getPos().z();
            var terrain = MessageDigest.getInstance("SHA-256");
            var biomes = new TreeSet<String>();
            var structures = new ArrayList<Sundial>();
            var tuffHeights = new ArrayList<Integer>();
            int emerald = 0, diamond = 0;
            for (int bx = x * 16; bx < (x + 1) * 16; bx++) {
                for (int bz = z * 16; bz < (z + 1) * 16; bz++) {
                    // Compare unpopulated columns, not vanilla feature RNG after attachment changes.
                    var base = noise.getBaseColumn(bx, bz, level, level.getChunkSource().randomState());
                    for (int y = MIN_Y; y <= MAX_Y; y++) {
                        var state = chunk.getBlockState(cursor.set(bx, y, bz));
                        if (state.is(Blocks.EMERALD_BLOCK)) emerald++;
                        if (state.is(Blocks.DIAMOND_BLOCK)) diamond++;
                        if (state.is(Blocks.CHISELED_TUFF_BRICKS)) tuffHeights.add(y);
                        if (state.is(Blocks.CRYING_OBSIDIAN)) structures.add(sundial(level, bx, y, bz));
                        int id = Block.getId(base.getBlock(y));
                        terrain.update((byte)(id >>> 24));
                        terrain.update((byte)(id >>> 16));
                        terrain.update((byte)(id >>> 8));
                        terrain.update((byte)id);
                        if (((bx | y | bz) & 3) == 0) {
                            biomes.add(chunk.getNoiseBiome(bx >> 2, y >> 2, bz >> 2)
                                    .unwrapKey().orElseThrow().identifier().toString());
                        }
                    }
                }
            }
            results.add(new Sample(level.dimension().identifier().toString(), fixedBiome == null ? "multi_noise" : "fixed",
                    x, z, true, HexFormat.of().formatHex(terrain.digest()), biomes, emerald, tuffHeights.size(),
                    tuffHeights, structures, diamond));
        }
    }

    private static Sundial sundial(ServerLevel level, int bx, int y, int bz) {
        Direction facing = null;
        // The pumpkin is at the opposite footprint corner. Its direction must
        // agree with its offset from the marker in both transformed axes.
        for (Direction direction : List.of(Direction.SOUTH, Direction.WEST, Direction.NORTH, Direction.EAST)) {
            int offsetX = direction.getStepZ() + 2 * direction.getStepX();
            int offsetZ = 2 * direction.getStepZ() - direction.getStepX();
            var pumpkin = level.getBlockState(new BlockPos(bx + offsetX, y, bz + offsetZ));
            if (pumpkin.is(Blocks.CARVED_PUMPKIN)
                    && pumpkin.getValue(BlockStateProperties.HORIZONTAL_FACING) == direction) {
                if (facing != null) throw new IllegalStateException("ambiguous sundial anchor");
                facing = direction;
            }
        }
        if (facing == null) throw new IllegalStateException("missing oriented pumpkin at sundial anchor");
        // The marker is the authored (0, 0, 0) cell, not always the minimum corner.
        int left = bx - (facing == Direction.WEST ? 2 : facing == Direction.NORTH ? 1 : 0);
        int north = bz - (facing == Direction.NORTH ? 2 : facing == Direction.EAST ? 1 : 0);
        boolean swapped = facing == Direction.WEST || facing == Direction.EAST;
        int width = swapped ? 3 : 2, depth = swapped ? 2 : 3;
        var cells = new ArrayList<String>();
        var support = new ArrayList<Boolean>();
        for (int dx = 0; dx < width; dx++) {
            for (int dy = 0; dy < 2; dy++) {
                for (int dz = 0; dz < depth; dz++) {
                    cells.add(describe(level.getBlockState(new BlockPos(left + dx, y + dy, north + dz))));
                }
            }
            for (int dz = 0; dz < depth; dz++) {
                var below = new BlockPos(left + dx, y - 1, north + dz);
                support.add(level.getBlockState(below).isFaceSturdy(level, below, Direction.UP));
            }
        }
        return new Sundial(new int[]{left, y, north}, facing.getSerializedName(), cells, support);
    }

    private static String describe(BlockState state) {
        String id = BuiltInRegistries.BLOCK.getKey(state.getBlock()).toString().replaceFirst("^minecraft:", "");
        if (state.is(Blocks.BONE_BLOCK)) {
            return id + "[axis=" + state.getValue(BlockStateProperties.AXIS).getSerializedName() + "]";
        }
        if (state.is(Blocks.CARVED_PUMPKIN)) {
            return id + "[facing=" + state.getValue(BlockStateProperties.HORIZONTAL_FACING).getSerializedName() + "]";
        }
        return id;
    }
}
