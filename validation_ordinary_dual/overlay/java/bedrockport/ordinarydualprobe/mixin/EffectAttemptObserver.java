package bedrockport.ordinarydualprobe.mixin;

import bedrockport.ordinarydualprobe.DoubleEffectTests;
import net.minecraft.world.effect.MobEffectInstance;
import net.minecraft.world.entity.Entity;
import net.minecraft.world.entity.LivingEntity;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Inject;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfoReturnable;

@Mixin(LivingEntity.class)
abstract class EffectAttemptObserver {
    @Inject(method = "addEffect(Lnet/minecraft/world/effect/MobEffectInstance;Lnet/minecraft/world/entity/Entity;)Z",
        at = @At("HEAD"))
    private void observeExistingCall(MobEffectInstance effect, Entity source, CallbackInfoReturnable<Boolean> callback) {
        DoubleEffectTests.sawAttempt((LivingEntity) (Object) this);
    }
}
