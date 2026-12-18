package bedrockport.ordinarydualprobe.mixin;

import bedrockport.ordinarydualprobe.DoubleEffectTests;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.effect.MobEffectInstance;
import net.minecraft.world.entity.Entity;
import net.minecraft.world.item.ItemStack;
import org.spongepowered.asm.mixin.Mixin;
import org.spongepowered.asm.mixin.injection.At;
import org.spongepowered.asm.mixin.injection.Inject;
import org.spongepowered.asm.mixin.injection.callback.CallbackInfo;

@Mixin(ServerPlayer.class)
abstract class PlayerObservation {
    @Inject(method = "updateUsingItem(Lnet/minecraft/world/item/ItemStack;)V", at = @At("HEAD"))
    private void observeLiveUse(ItemStack stack, CallbackInfo callback) {
        DoubleEffectTests.sawUseTick((ServerPlayer) (Object) this);
    }

    @Inject(method = "onEffectAdded(Lnet/minecraft/world/effect/MobEffectInstance;Lnet/minecraft/world/entity/Entity;)V",
        at = @At("HEAD"))
    private void observeNativeInstallation(MobEffectInstance effect, Entity source, CallbackInfo callback) {
        // Minecraft has already inserted the effect into its live active-effects map.
        DoubleEffectTests.sawInstallation((ServerPlayer) (Object) this, effect);
    }
}
