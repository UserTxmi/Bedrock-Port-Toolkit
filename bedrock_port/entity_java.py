"""Java templates for the 26.3 native entity renderer and its standalone entity."""

from .entity_java_faces import SOURCE as FACES_SOURCE

SOURCES = {
    "PreviewFaces.java": FACES_SOURCE,
    "PreviewMod.java": """\
package bedrockport.entitypreview;

import net.fabricmc.api.ModInitializer;
import net.fabricmc.fabric.api.object.builder.v1.entity.FabricDefaultAttributeRegistry;
import net.minecraft.core.Registry;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.core.registries.Registries;
import net.minecraft.resources.Identifier;
import net.minecraft.resources.ResourceKey;
import net.minecraft.world.entity.EntityType;
import net.minecraft.world.entity.Mob;
import net.minecraft.world.entity.MobCategory;
import net.minecraft.world.level.Level;

public final class PreviewMod implements ModInitializer {
    static final String MOD = "bedrock_port_generated";
    static EntityType<PreviewEntity> type;

    @Override
    public void onInitialize() {
        var id = Identifier.fromNamespaceAndPath(MOD, "preview");
        var key = ResourceKey.create(Registries.ENTITY_TYPE, id);
        type = Registry.register(BuiltInRegistries.ENTITY_TYPE, id,
            EntityType.Builder.of(PreviewEntity::new, MobCategory.MISC)
                .sized(1.0F, 1.0F).noLootTable().build(key));
        FabricDefaultAttributeRegistry.register(type, Mob.createMobAttributes());
    }

    static final class PreviewEntity extends Mob {
        PreviewEntity(EntityType<? extends Mob> type, Level level) {
            super(type, level);
            setNoAi(true);
        }
    }
}
""",
    "PreviewClient.java": """\
package bedrockport.entitypreview;

import net.fabricmc.api.ClientModInitializer;
import net.fabricmc.fabric.api.client.rendering.v1.EntityRendererRegistry;
import net.minecraft.client.renderer.entity.EntityRendererProvider;
import net.minecraft.client.renderer.entity.MobRenderer;
import net.minecraft.client.renderer.entity.state.LivingEntityRenderState;
import net.minecraft.resources.Identifier;

public final class PreviewClient implements ClientModInitializer {
    @Override
    public void onInitializeClient() {
        EntityRendererRegistry.register(PreviewMod.type, Renderer::new);
    }

    private static final class Renderer
            extends MobRenderer<PreviewMod.PreviewEntity, LivingEntityRenderState, PreviewModel> {
        private static final Identifier TEXTURE = Identifier.fromNamespaceAndPath(
            PreviewMod.MOD, "textures/entity/preview.png");

        Renderer(EntityRendererProvider.Context context) {
            super(context, new PreviewModel(), 0.25F);
        }

        @Override
        public LivingEntityRenderState createRenderState() {
            return new LivingEntityRenderState();
        }

        @Override
        public Identifier getTextureLocation(LivingEntityRenderState state) {
            return TEXTURE;
        }
    }
}
""",
    "PreviewModel.java": """\
package bedrockport.entitypreview;

import com.google.gson.GsonBuilder;
import com.google.gson.JsonDeserializer;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.google.gson.JsonParseException;
import java.io.IOException;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import net.minecraft.client.model.EntityModel;
import net.minecraft.client.model.geom.ModelPart;
import net.minecraft.client.model.geom.PartPose;
import net.minecraft.client.model.geom.builders.CubeDeformation;
import net.minecraft.client.model.geom.builders.CubeListBuilder;
import net.minecraft.client.renderer.entity.state.LivingEntityRenderState;

final class PreviewModel extends EntityModel<LivingEntityRenderState> {
    private record Data(Geometry model, Clip clip) {}
    private record Geometry(int texture_width, int texture_height, List<Bone> bones) {}
    private record Bone(String name, String parent, float[] pivot, float[] rotation, List<Cube> cubes) {}
    private record Cube(float[] origin, float[] size, int[] uv, float[] pivot, float[] rotation,
                        float inflate, boolean mirror, String uv_mode, Map<String, float[]> faces) {}
    private record Clip(double duration_seconds, com.google.gson.JsonPrimitive loop,
                        Map<String, Map<String, Track>> bones) {}
    private record Track(Component[] vector, List<Frame> keyframes) {}
    private record Frame(double time_seconds, Component[] pre, Component[] post) {}

    private interface Component {
        double sample(double time, double life);
    }

    private static double number(JsonElement value, String field) {
        if (value != null && value.isJsonPrimitive() && value.getAsJsonPrimitive().isNumber()) {
            double result = value.getAsDouble();
            if (Math.abs(result) <= Float.MAX_VALUE) return result;
        }
        throw new JsonParseException("Expected a finite float32 number in " + field);
    }

    private static String tag(JsonObject wave, String field) {
        JsonElement value = wave.get(field);
        if (value != null && value.isJsonPrimitive() && value.getAsJsonPrimitive().isString()) {
            return value.getAsString();
        }
        throw new JsonParseException("Expected a sinusoid " + field + " tag");
    }

    private static Component component(JsonElement value) {
        if (!value.isJsonObject()) {
            double constant = number(value, "transform component");
            return (time, life) -> constant;
        }
        var wave = value.getAsJsonObject();
        if (wave.size() != 6) throw new JsonParseException("Expected six sinusoid fields");
        boolean sine = switch (tag(wave, "op")) {
            case "sin" -> true;
            case "cos" -> false;
            default -> throw new JsonParseException("Unsupported sinusoid operation");
        };
        boolean lifetime = switch (tag(wave, "clock")) {
            case "anim_time" -> false;
            case "life_time" -> true;
            default -> throw new JsonParseException("Unsupported sinusoid clock");
        };
        double frequency = number(wave.get("frequency"), "frequency");
        double phase = number(wave.get("phase"), "phase");
        double amplitude = number(wave.get("amplitude"), "amplitude");
        double offset = number(wave.get("offset"), "offset");
        if (Math.abs(offset) + Math.abs(amplitude) > Float.MAX_VALUE) {
            throw new JsonParseException("Sinusoid output exceeds float32 range");
        }
        return (time, life) -> {
            double angle = Math.toRadians(frequency * (lifetime ? life : time) + phase);
            return offset + (sine ? Math.sin(angle) : Math.cos(angle)) * amplitude;
        };
    }

    private static final Data DATA = load();
    private final Map<String, ModelPart> bones = new HashMap<>();

    PreviewModel() {
        super(bake(DATA.model));
        int i = 0;
        for (Bone bone : DATA.model.bones) {
            ModelPart parent = bone.parent == null ? root().getChild("ground") : bones.get(bone.parent);
            bones.put(bone.name, parent.getChild("bone" + i++));
        }
    }

    private static Data load() {
        var resource = "/assets/" + PreviewMod.MOD + "/entity/preview.json";
        try (var reader = new InputStreamReader(Objects.requireNonNull(
                PreviewModel.class.getResourceAsStream(resource), resource), StandardCharsets.UTF_8)) {
            return new GsonBuilder().registerTypeAdapter(Component.class,
                (JsonDeserializer<Component>) (value, type, context) -> component(value))
                .create().fromJson(reader, Data.class);
        } catch (IOException error) {
            throw new IllegalStateException("Cannot read " + resource, error);
        }
    }

    private static float radians(double angle) {
        return (float) Math.toRadians(angle);
    }

    private static PartPose pose(float[] p, float[] r) {
        // Geometry is already normalized to Java axes and parent-local pivots by the parser.
        return PartPose.offsetAndRotation(p[0], p[1], p[2], radians(r[0]), radians(r[1]), radians(r[2]));
    }

    private static ModelPart part(List<ModelPart.Cube> cubes, Map<String, ModelPart> children, PartPose pose) {
        var part = new ModelPart(cubes, children);
        part.setInitialPose(pose);
        part.loadPose(pose);
        return part;
    }

    private static ModelPart bake(Geometry geometry) {
        // The living renderer translates by MODEL_Y_OFFSET blocks; Bedrock y=0 is the ground.
        Map<String, ModelPart> roots = new LinkedHashMap<>();
        var ground = part(List.of(), roots, PartPose.offset(0, -MODEL_Y_OFFSET * 16, 0));
        Map<String, Map<String, ModelPart>> children = new HashMap<>();
        int i = 0;
        int width = geometry.texture_width, height = geometry.texture_height;
        for (Bone bone : geometry.bones) {
            var parent = bone.parent == null ? roots : children.get(bone.parent);
            Map<String, ModelPart> subparts = new LinkedHashMap<>();
            parent.put("bone" + i++, part(List.of(), subparts, pose(bone.pivot, bone.rotation)));
            children.put(bone.name, subparts);
            int j = 0;
            for (Cube cube : bone.cubes) {
                ModelPart.Cube baked;
                if ("faces".equals(cube.uv_mode)) {
                    baked = PreviewFaces.bake(cube.origin, cube.size, cube.inflate, cube.faces, width, height);
                } else {
                    baked = CubeListBuilder.create().texOffs(cube.uv[0], cube.uv[1]).mirror(cube.mirror)
                        .addBox(cube.origin[0], cube.origin[1], cube.origin[2], cube.size[0], cube.size[1],
                            cube.size[2], new CubeDeformation(cube.inflate)).getCubes().getFirst().bake(width, height);
                }
                subparts.put("cube" + j++, part(List.of(baked), Map.of(), pose(cube.pivot, cube.rotation)));
            }
        }
        return part(List.of(), Map.of("ground", ground), PartPose.ZERO);
    }

    @Override
    public void setupAnim(LivingEntityRenderState state) {
        super.setupAnim(state);
        Clip clip = DATA.clip;
        if (clip == null) return;
        // Both begin at spawn in a single-clip preview, but only clip time wraps/clamps.
        double life = Math.max(0, state.ageInTicks / 20.0);
        double time = life;
        double duration = clip.duration_seconds;
        if (duration == 0) {
            time = 0;
        } else if (clip.loop.isBoolean() && clip.loop.getAsBoolean()) {
            time %= duration;
        } else if (time > duration) {
            if (clip.loop.isBoolean()) return;
            time = duration;
        }
        for (var entry : clip.bones.entrySet()) {
            var part = bones.get(entry.getKey());
            var tracks = entry.getValue();
            if (tracks.containsKey("position")) {
                var p = sample(tracks.get("position"), time, life);
                part.x -= (float) p[0];
                part.y -= (float) p[1];
                part.z += (float) p[2];
            }
            if (tracks.containsKey("rotation")) {
                var r = sample(tracks.get("rotation"), time, life);
                part.xRot -= radians(r[0]);
                part.yRot -= radians(r[1]);
                part.zRot += radians(r[2]);
            }
            if (tracks.containsKey("scale")) {
                var s = sample(tracks.get("scale"), time, life);
                part.xScale *= (float) s[0];
                part.yScale *= (float) s[1];
                part.zScale *= (float) s[2];
            }
        }
    }

    private static double[] sampleVector(Component[] vector, double time, double life) {
        return new double[] {vector[0].sample(time, life), vector[1].sample(time, life),
                             vector[2].sample(time, life)};
    }

    private static double[] sample(Track track, double time, double life) {
        if (track.vector != null) return sampleVector(track.vector, time, life);
        var frames = track.keyframes;
        int low = 0, high = frames.size();
        while (low < high) {
            int mid = (low + high) >>> 1;
            if (frames.get(mid).time_seconds <= time) low = mid + 1;
            else high = mid;
        }
        if (low == 0) return sampleVector(frames.getFirst().pre, time, life);
        Frame left = frames.get(low - 1);
        var value = sampleVector(left.post, time, life);
        if (low == frames.size() || time == left.time_seconds) return value;
        Frame right = frames.get(low);
        double weight = (time - left.time_seconds) / (right.time_seconds - left.time_seconds);
        for (int axis = 0; axis < 3; axis++) {
            value[axis] += (right.pre[axis].sample(time, life) - value[axis]) * weight;
        }
        return value;
    }
}
""",
}
