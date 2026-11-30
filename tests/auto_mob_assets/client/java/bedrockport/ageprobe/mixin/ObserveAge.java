package bedrockport.ageprobe.mixin;

import bedrockport.ageprobe.HingeAgeTest;
import net.minecraft.client.renderer.entity.state.LivingEntityRenderState;
import net.minecraft.client.renderer.feature.ModelFeatureRenderer;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Inject;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfo;

@Mixin(ModelFeatureRenderer.class)
abstract class ObserveAge {
    @Inject(method = "prepareModel", at = @At("RETURN"))
    private void observeHinge(ModelFeatureRenderer.Submit<?> submit, CallbackInfo callback) {
        if (!(submit.state() instanceof LivingEntityRenderState state) || !HingeAgeTest.isHinge(state.entityType)) return;
        var stem = submit.model().root().getChild("ground").getChild("bone0");
        HingeAgeTest.observe(state.ageInTicks, state.walkAnimationSpeed, state.walkAnimationPos, stem.x, stem.y, stem.z);
    }
}
