import net.fabricmc.api.ModInitializer;
import net.minecraft.core.Registry;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.core.registries.Registries;
import net.minecraft.resources.Identifier;
import net.minecraft.resources.ResourceKey;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.entity.LivingEntity;
import net.minecraft.world.food.FoodProperties;
import net.minecraft.world.item.Item;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.ItemUseAnimation;
import net.minecraft.world.item.component.Consumable;
import net.minecraft.world.level.Level;

/** TEST ADAPTER: one synthetic food dispatches to the exported bridge; not ported registration. */
public final class TestAdapter implements ModInitializer {
    @Override
    public void onInitialize() {
        var key = ResourceKey.create(Registries.ITEM, Identifier.fromNamespaceAndPath("callback_probe", "only_test_carrier"));
        var properties = new Item.Properties().setId(key)
            .food(new FoodProperties.Builder().nutrition(2).saturationModifier(0).build(),
                Consumable.builder().animation(ItemUseAnimation.EAT).consumeSeconds(1.2f).build());
        Registry.register(BuiltInRegistries.ITEM, key, new Item(properties) {
            @Override
            public ItemStack finishUsingItem(ItemStack stack, Level level, LivingEntity eater) {
                var remaining = super.finishUsingItem(stack, level, eater);
                if (level instanceof ServerLevel && eater instanceof ServerPlayer player) {
                    ConsumptionProbeAdapter.afterCompletedUse(player);
                }
                return remaining;
            }
        });
    }
}
