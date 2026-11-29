package bedrockport.entityprobe.mixin;

import bedrockport.entityprobe.HingeTest;

import com.mojang.blaze3d.vertex.PoseStack;
import net.minecraft.client.renderer.entity.state.EntityRenderState;
import net.minecraft.client.renderer.feature.ModelFeatureRenderer;
import org.joml.Vector3f;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Inject;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfo;

@Mixin(ModelFeatureRenderer.class)
abstract class ModelDrawObservation {
    @Inject(method = "prepareModel", at = @At("RETURN"))
    private void observeHinge(ModelFeatureRenderer.Submit<?> submit, CallbackInfo callback) {
        if (!(submit.state() instanceof EntityRenderState state) || !HingeTest.isTarget(state.entityType)) return;
        float age = state.ageInTicks;
        int slot = age >= 2 && age < 4 ? 0 : age >= 10 && age < 12 ? 1 : age >= 18 && age < 20 ? 2 : -1;
        if (slot < 0 || HingeTest.hasSample(slot)) return;

        // Observe the posed parts after vanilla builds the submitted model's vertices.
        // The ground part implements the separate renderer-to-floor offset; this is model space.
        var root = submit.model().root().getChild("ground").getChild("bone0");
        var tip = root.getChild("bone1");
        var stack = new PoseStack();
        root.translateAndRotate(stack);
        var origin = stack.last().pose().transformPosition(new Vector3f()).mul(16);
        tip.translateAndRotate(stack);
        var child = stack.last().pose().transformPosition(new Vector3f()).mul(16);
        var axis = stack.last().pose().transformDirection(new Vector3f(1, 0, 0));
        HingeTest.observe(slot, age, vector(origin), vector(child), vector(axis));
    }

    private static float[] vector(Vector3f value) {
        return new float[] { value.x, value.y, value.z };
    }
}
