"""Java 26.3 runtime addition for aggregate early-out modes.

The emitter owns the returned source path (relative to its generated Java root)
exactly once per project. Insert the registration statement once in the Fabric
main initializer, before feature registries load. No auxiliary data files are
required. Java's Feature codec dispatches on the registered MapCodec.
"""
from dataclasses import dataclass


AGGREGATE_TYPE = "bedrock_port_generated:aggregate"
MAX_FEATURES = 256


@dataclass(frozen=True)
class CompositionRuntime:
    java_path: str
    java_source: str
    registration: str


AGGREGATE_RUNTIME = CompositionRuntime(
    java_path="bedrockport/generated/BedrockAggregateFeature.java",
    registration="BedrockAggregateFeature.register();",
    java_source='''\
package bedrockport.generated;

import com.mojang.serialization.Codec;
import com.mojang.serialization.MapCodec;
import com.mojang.serialization.codecs.RecordCodecBuilder;
import java.util.List;
import java.util.stream.Stream;
import net.minecraft.core.BlockPos;
import net.minecraft.core.Holder;
import net.minecraft.core.Registry;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.util.RandomSource;
import net.minecraft.world.level.WorldGenLevel;
import net.minecraft.world.level.chunk.ChunkGenerator;
import net.minecraft.world.level.levelgen.feature.Feature;

public record BedrockAggregateFeature(List<Holder<Feature>> features, boolean stopOnSuccess) implements Feature {
    private static final MapCodec<BedrockAggregateFeature> CODEC = RecordCodecBuilder.mapCodec(instance -> instance.group(
        Feature.CODEC.listOf(1, @MAX_FEATURES@).fieldOf("features").forGetter(BedrockAggregateFeature::features),
        Codec.<Boolean>stringResolver(success -> success ? "first_success" : "first_failure", name -> switch (name) {
            case "first_success" -> true;
            case "first_failure" -> false;
            default -> null;
        }).fieldOf("early_out").forGetter(BedrockAggregateFeature::stopOnSuccess)
    ).apply(instance, BedrockAggregateFeature::new));

    public static void register() {
        Registry.register(BuiltInRegistries.FEATURE_TYPE, "@TYPE@", CODEC);
    }

    @Override
    public MapCodec<BedrockAggregateFeature> codec() {
        return CODEC;
    }

    @Override
    public Stream<Holder<Feature>> getSubFeatures() {
        return features.stream().flatMap(child -> Stream.concat(Stream.of(child), child.value().getSubFeatures()));
    }

    @Override
    public boolean place(WorldGenLevel level, ChunkGenerator generator, RandomSource random, BlockPos origin) {
        boolean anyPlaced = false;
        for (var child : features) {
            boolean placed = child.value().place(level, generator, random, origin);
            anyPlaced |= placed;
            if (placed == stopOnSuccess) {
                break;
            }
        }
        return anyPlaced;
    }
}
'''.replace("@TYPE@", AGGREGATE_TYPE).replace("@MAX_FEATURES@", str(MAX_FEATURES)),
)
