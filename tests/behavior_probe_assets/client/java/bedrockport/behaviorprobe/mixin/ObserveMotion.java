package bedrockport.behaviorprobe.mixin;

import bedrockport.behaviorprobe.HingeMotionTest;
import net.minecraft.client.renderer.entity.state.LivingEntityRenderState;
import net.minecraft.client.renderer.feature.ModelFeatureRenderer;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Inject;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfo;

@Mixin(ModelFeatureRenderer.class)
abstract class ObserveMotion {
    @Inject(method = "prepareModel", at = @At("RETURN"))
    private void observeHinge(ModelFeatureRenderer.Submit<?> submit, CallbackInfo callback) {
        if (!(submit.state() instanceof LivingEntityRenderState state) || !HingeMotionTest.isHinge(state.entityType)) return;
        var root = submit.model().root().getChild("ground").getChild("bone0");
        HingeMotionTest.observe(state.ageInTicks, state.walkAnimationSpeed, state.walkAnimationPos, root.x, root.y, root.z);
    }
}
