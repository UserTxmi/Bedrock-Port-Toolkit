"""One Java 26.3 feature type for bounded structure-template decoration.

Vanilla TemplateFeature centers and places one template (with optional
processors). Its processors cannot reject a complete site before any writes
or retry nearby sites, and the feature does not check the full write zone.

The renderer owns java_path (relative to src/generated/main/java) and inserts
registration once in the Fabric main initializer, before worldgen codecs load.
Emit it only if at least one emitted configured feature uses TEMPLATE_TYPE;
track the path in the normal ownership manifest and prune it on regeneration.
The runtime uses the normal structure manager, with no extra data files,
callbacks, placement commands, or per-feature Java classes.
"""
from .world_composition_native import CompositionRuntime


TEMPLATE_TYPE = "bedrock_port_generated:template_placement"
MAX_RADIUS = 2
MAX_DIMENSION = 16
MAX_VOLUME = 1024
MAX_ALLOWLIST = 64

TEMPLATE_RUNTIME = CompositionRuntime(
    java_path="bedrockport/generated/BedrockTemplateFeature.java",
    registration="BedrockTemplateFeature.register();",
    java_source='''\
package bedrockport.generated;

import com.mojang.datafixers.util.Either;
import com.mojang.serialization.Codec;
import com.mojang.serialization.DataResult;
import com.mojang.serialization.MapCodec;
import com.mojang.serialization.codecs.RecordCodecBuilder;
import java.util.List;
import java.util.Optional;
import net.minecraft.core.BlockPos;
import net.minecraft.core.Direction;
import net.minecraft.core.Registry;
import net.minecraft.core.Vec3i;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.resources.Identifier;
import net.minecraft.server.level.WorldGenRegion;
import net.minecraft.util.RandomSource;
import net.minecraft.world.level.WorldGenLevel;
import net.minecraft.world.level.block.Block;
import net.minecraft.world.level.block.Mirror;
import net.minecraft.world.level.block.Rotation;
import net.minecraft.world.level.chunk.ChunkGenerator;
import net.minecraft.world.level.levelgen.Heightmap;
import net.minecraft.world.level.levelgen.feature.Feature;
import net.minecraft.world.level.levelgen.structure.BoundingBox;
import net.minecraft.world.level.levelgen.structure.templatesystem.LiquidSettings;
import net.minecraft.world.level.levelgen.structure.templatesystem.StructurePlaceSettings;
import net.minecraft.world.level.levelgen.structure.templatesystem.StructureTemplate;

public record BedrockTemplateFeature(Identifier template, Vec3i size, Optional<Rotation> rotation,
        int radius, boolean grounded, boolean unburied, Optional<List<Block>> allowlist) implements Feature {
    private static final Codec<Optional<Rotation>> ROTATION = Codec.either(Rotation.CODEC,
        Codec.STRING.validate(value -> value.equals("random") ? DataResult.success(value)
            : DataResult.error(() -> "Expected a cardinal rotation or random")))
        .xmap(value -> value.left(), value -> value.<Either<Rotation, String>>map(Either::left)
            .orElseGet(() -> Either.right("random")));
    private static final MapCodec<BedrockTemplateFeature> CODEC = RecordCodecBuilder.mapCodec(instance -> instance.group(
        Identifier.CODEC.fieldOf("template").forGetter(BedrockTemplateFeature::template),
        Vec3i.CODEC.fieldOf("size").forGetter(BedrockTemplateFeature::size),
        ROTATION.fieldOf("rotation").forGetter(BedrockTemplateFeature::rotation),
        Codec.intRange(0, @MAX_RADIUS@).optionalFieldOf("adjustment_radius", 0).forGetter(BedrockTemplateFeature::radius),
        Codec.BOOL.optionalFieldOf("grounded", false).forGetter(BedrockTemplateFeature::grounded),
        Codec.BOOL.optionalFieldOf("unburied", false).forGetter(BedrockTemplateFeature::unburied),
        BuiltInRegistries.BLOCK.byNameCodec().listOf(1, @MAX_ALLOWLIST@).optionalFieldOf("block_allowlist")
            .forGetter(BedrockTemplateFeature::allowlist)
    ).apply(instance, BedrockTemplateFeature::new));

    public static void register() {
        Registry.register(BuiltInRegistries.FEATURE_TYPE, "@TYPE@", CODEC);
    }

    @Override
    public MapCodec<BedrockTemplateFeature> codec() {
        return CODEC;
    }

    @Override
    public boolean place(WorldGenLevel level, ChunkGenerator generator, RandomSource random, BlockPos origin) {
        // In particular, don't allow /place feature's ServerLevel path.
        if (!(level instanceof WorldGenRegion region) || !validSize(size)) {
            return false;
        }
        StructureTemplate nbt = level.getLevel().getServer().getStructureTemplateManager().get(template).orElse(null);
        if (nbt == null || !size.equals(nbt.getSize())) {
            return false;
        }
        // Keep the same orientation for centering, every candidate site, and placement.
        Rotation selected = rotation.orElseGet(() -> Rotation.getRandom(random));
        Vec3i rotated = nbt.getSize(selected);
        var settings = new StructurePlaceSettings().setRotation(selected).setIgnoreEntities(true)
            .setKnownShape(true).setLiquidSettings(LiquidSettings.IGNORE_WATERLOGGING);
        // Same Y, closest first, with reproducible x/z order for ties. No scan
        // outside the Euclidean radius (in particular no square corner sites).
        for (int distance = 0; distance <= radius * radius; distance++) {
            for (int x = -radius; x <= radius; x++) {
                for (int z = -radius; z <= radius; z++) {
                    if (x * x + z * z != distance) {
                        continue;
                    }
                    BlockPos corner = origin.offset(x - rotated.getX() / 2, 0, z - rotated.getZ() / 2);
                    BlockPos start = nbt.getZeroPositionWithTransform(corner, Mirror.NONE, selected);
                    BoundingBox box = nbt.getBoundingBox(settings, start);
                    if (fits(region, box)) {
                        return nbt.placeInWorld(region, start, start, settings.setBoundingBox(box), random,
                            Block.UPDATE_CLIENTS);
                    }
                }
            }
        }
        return false;
    }

    private static boolean validSize(Vec3i size) {
        int x = size.getX(), y = size.getY(), z = size.getZ();
        return x > 0 && y > 0 && z > 0 && x <= @MAX_DIMENSION@ && y <= @MAX_DIMENSION@
            && z <= @MAX_DIMENSION@ && x * y * z <= @MAX_VOLUME@;
    }

    private boolean fits(WorldGenRegion level, BoundingBox box) {
        BlockPos low = new BlockPos(box.minX(), box.minY(), box.minZ());
        BlockPos high = new BlockPos(box.maxX(), box.maxY(), box.maxZ());
        // The native write zone is a rectangular chunk interval, so opposite
        // corners certify its entire footprint. Check before reading terrain.
        if (level.isOutsideBuildHeight(grounded ? low.below() : low) || level.isOutsideBuildHeight(high)
                || !level.isWithinWriteZone(low) || !level.isWithinWriteZone(high)
                || !level.ensureCanWrite(low) || !level.ensureCanWrite(high)
                || !level.hasChunksAt(low, high)) {
            return false;
        }
        List<Block> permitted = allowlist.orElse(null);
        var cursor = new BlockPos.MutableBlockPos();
        for (int x = box.minX(); x <= box.maxX(); x++) {
            for (int z = box.minZ(); z <= box.maxZ(); z++) {
                if (grounded) {
                    cursor.set(x, box.minY() - 1, z);
                    if (!level.getBlockState(cursor).isFaceSturdy(level, cursor, Direction.UP)) {
                        return false;
                    }
                }
                if (unburied && level.getHeight(Heightmap.Types.WORLD_SURFACE, x, z) > box.minY()) {
                    return false;
                }
                if (permitted != null) {
                    for (int y = box.minY(); y <= box.maxY(); y++) {
                        if (!permitted.contains(level.getBlockState(cursor.set(x, y, z)).getBlock())) {
                            return false;
                        }
                    }
                }
            }
        }
        return true;
    }
}
'''.replace("@TYPE@", TEMPLATE_TYPE).replace("@MAX_RADIUS@", str(MAX_RADIUS))
       .replace("@MAX_DIMENSION@", str(MAX_DIMENSION)).replace("@MAX_VOLUME@", str(MAX_VOLUME))
       .replace("@MAX_ALLOWLIST@", str(MAX_ALLOWLIST)),
)
