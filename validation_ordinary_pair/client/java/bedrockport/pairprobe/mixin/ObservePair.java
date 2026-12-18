package bedrockport.pairprobe.mixin;

import bedrockport.pairprobe.PairDraws;
import net.minecraft.client.renderer.entity.state.LivingEntityRenderState;
import net.minecraft.client.renderer.feature.ModelFeatureRenderer;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Inject;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfo;

@Mixin(ModelFeatureRenderer.class)
abstract class ObservePair {
    @Inject(method="prepareModel",at=@At("RETURN"))
    private void observeActualPair(ModelFeatureRenderer.Submit<?> submit,CallbackInfo callback){
        if(submit.state() instanceof LivingEntityRenderState state) PairDraws.observe(submit,state);
    }
}
