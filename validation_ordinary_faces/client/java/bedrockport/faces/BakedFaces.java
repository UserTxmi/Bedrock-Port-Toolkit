package bedrockport.faces;

import bedrockport.faces.mixin.AtlasPixels;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.SequencedSet;
import net.fabricmc.fabric.api.client.gametest.v1.FabricClientGameTest;
import net.fabricmc.fabric.api.client.gametest.v1.context.ClientGameTestContext;
import net.minecraft.client.Minecraft;
import net.minecraft.client.renderer.block.dispatch.BlockStateModelPart;
import net.minecraft.client.renderer.chunk.ChunkSectionLayer;
import net.minecraft.client.renderer.texture.TextureAtlas;
import net.minecraft.client.renderer.texture.TextureAtlasSprite;
import net.minecraft.client.resources.model.geometry.BakedQuad;
import net.minecraft.core.Direction;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.data.AtlasIds;
import net.minecraft.resources.Identifier;
import net.minecraft.util.RandomSource;

public final class BakedFaces implements FabricClientGameTest {
    static final Identifier BLOCK = Identifier.parse("claylab:tile");
    private static final String PREFIX = "claylab:block/bedrock_port_faces/tile/";
    private static final Direction[] ORDER = {Direction.DOWN, Direction.UP, Direction.NORTH,
        Direction.SOUTH, Direction.WEST, Direction.EAST};

    private static int authoredRgb(Direction side) {
        return switch (side) {
            case DOWN -> 0x22de51;
            case UP -> 0xec393b;
            case NORTH -> 0x2c47d2;
            case SOUTH -> 0xe1c23a;
            case WEST -> 0x16dadc;
            case EAST -> 0xde36d9;
        };
    }

    private static void require(boolean condition, String invariant) {
        if (!condition) throw new AssertionError("BakedFaces: " + invariant);
    }

    private static int exactUnit(float v) {
        if (v == 0.0f) return 0;
        if (v == 1.0f) return 1;
        throw new AssertionError("BakedFaces: vertex not a unit-cube corner");
    }

    private static void geometry(BakedQuad quad, Direction side) {
        require(quad.direction() == side, "quad normal/cull direction mismatch " + side);
        var corners = new LinkedHashSet<Integer>();
        int axis = side.getAxis().ordinal();
        int fixed = side.getAxisDirection() == Direction.AxisDirection.POSITIVE ? 1 : 0;
        for (int i = 0; i < BakedQuad.VERTEX_COUNT; i++) {
            var v = quad.position(i);
            int[] xyz = {exactUnit(v.x()), exactUnit(v.y()), exactUnit(v.z())};
            require(xyz[axis] == fixed, "quad not on its cube face " + side);
            corners.add(2 * xyz[(axis + 1) % 3] + xyz[(axis + 2) % 3]);
        }
        require(corners.size() == 4, "quad must cover all four corners " + side);
    }

    private static void atlasRgb(TextureAtlas atlas, TextureAtlasSprite sprite, Direction side) {
        String name = side.getSerializedName();
        var exactId = Identifier.parse(PREFIX + name);
        require(sprite != atlas.missingSprite() && sprite == atlas.getSprite(exactId),
            "expected resident block atlas sprite " + name);
        require(sprite.atlasLocation().equals(TextureAtlas.LOCATION_BLOCKS) &&
            sprite.contents().name().equals(exactId), "wrong atlas/sprite ID " + name);
        require(!sprite.isAnimated() && !sprite.contents().isAnimated() &&
            sprite.transparency().isOpaque(), "wrong sprite transparency/animation " + name);
        require(sprite.contents().width() == 16 && sprite.contents().height() == 16,
            "wrong atlas sprite dimensions " + name);
        var image = ((AtlasPixels) (Object) sprite.contents()).faceProbeImage();
        require(!image.isClosed() && image.getWidth() == 16 && image.getHeight() == 16,
            "missing original pixels for atlas sprite " + name);
        int argb = 0xff000000 | authoredRgb(side);
        for (int y = 0; y < 16; y++) for (int x = 0; x < 16; x++) {
            require(image.getPixel(x, y) == argb, "atlas sprite pixel differs " + name);
        }
    }

    @Override public void runTest(ClientGameTestContext context) {
        var output = Path.of(System.getProperty("bedrockport.faces.receipt"));
        // The Fabric runner has initialized a normal client; additionally wait for the
        // real resource-load overlay to finish, not for this model to become correct.
        context.waitFor(minecraft -> minecraft.gui.overlay() == null, 100);
        try {
            String report = context.computeOnClient(BakedFaces::observe);
            Files.writeString(output, report, StandardCharsets.US_ASCII, StandardOpenOption.CREATE_NEW);
        } catch (java.io.IOException ex) {
            throw new java.io.UncheckedIOException(ex);
        }
    }

    private static String observe(Minecraft client) {
        var actual = BuiltInRegistries.BLOCK.getOptional(BLOCK).orElseThrow();
        var state = actual.defaultBlockState();
        require(actual.getStateDefinition().getPossibleStates().size() == 1,
            "ordinary block unexpectedly has extra states");
        var models = client.getModelManager().getBlockStateModelSet();
        var model = models.get(state);
        require(model != models.missingModel(), "ordinary block uses the missing model");
        var atlas = client.getAtlasManager().getAtlasOrThrow(AtlasIds.BLOCKS);
        var samples = new ArrayList<BlockStateModelPart>();
        model.collectParts(RandomSource.create(11), samples);
        require(samples.size() == 1, "ordinary full cube must be one model part");
        var part = samples.getFirst();
        require(part.getQuads(null).isEmpty(), "unexpected uncullable quads");
        SequencedSet<Identifier> used = new LinkedHashSet<>();
        var receipt = new StringBuilder("schema=1\nmode=client-baked-atlas-rgb\nblock=claylab:tile\n");
        for (var side : ORDER) {
            var quads = part.getQuads(side);
            require(quads.size() == 1, "expected exactly one quad on " + side.getSerializedName());
            var quad = quads.getFirst();
            geometry(quad, side);
            var material = quad.materialInfo();
            require(material.layer() == ChunkSectionLayer.SOLID && !material.isTinted() &&
                material.lightEmission() == 0, "not ordinary untinted/opaque/nonemissive material");
            var sprite = material.sprite();
            atlasRgb(atlas, sprite, side);
            require(used.add(sprite.contents().name()), "duplicate sprite");
            receipt.append(side.getSerializedName()).append('=')
                .append(sprite.contents().name()).append(',')
                .append(String.format(java.util.Locale.ROOT, "%06x", authoredRgb(side))).append('\n');
        }
        var particle = model.particleMaterial();
        require(!particle.forceTranslucent() && particle.sprite() == part.particleMaterial().sprite()
            && particle.sprite() == models.getParticleMaterial(state).sprite(), "inconsistent particle sprite");
        atlasRgb(atlas, particle.sprite(), Direction.UP);
        return receipt.append("particle=").append(particle.sprite().contents().name())
            .append(",ec393b\n").toString();
    }
}
