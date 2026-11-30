package integrationprobe;

import net.fabricmc.api.ModInitializer;
import net.minecraft.core.Registry;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.core.registries.Registries;
import net.minecraft.resources.Identifier;
import net.minecraft.resources.ResourceKey;
import net.minecraft.world.entity.LivingEntity;
import net.minecraft.world.food.FoodProperties;
import net.minecraft.world.item.Item;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.ItemUseAnimation;
import net.minecraft.world.item.component.Consumable;
import net.minecraft.world.level.Level;

/** Host-owned food registration and completion lifecycle, independent of any export. */
public final class ProbeHost implements ModInitializer {
    private static Item biscuit;
    private static Item carrier;

    @Override
    public void onInitialize() {
        biscuit = registerFood("callback_probe:moon_biscuit", 5, 0.4f, 1.55f);
        carrier = registerFood("integration_probe_host:neutral_carrier", 2, 0, 1.2f);
    }

    private static Item registerFood(String name, int nutrition, float saturation, float seconds) {
        var key = ResourceKey.create(Registries.ITEM, Identifier.parse(name));
        var food = new FoodProperties.Builder().nutrition(nutrition).saturationModifier(saturation).build();
        var consumable = Consumable.builder().animation(ItemUseAnimation.EAT).consumeSeconds(seconds).build();
        return Registry.register(BuiltInRegistries.ITEM, key, new HostFood(new Item.Properties().setId(key).food(food, consumable)));
    }

    private static final class HostFood extends Item {
        HostFood(Properties properties) {
            super(properties);
        }

        @Override
        public ItemStack finishUsingItem(ItemStack stack, Level level, LivingEntity eater) {
            var remaining = super.finishUsingItem(stack, level, eater);
            // Reviewed callback slot (disposable clone only).
            return remaining;
        }
    }
}
