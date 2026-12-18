"""Render the closed consumption opcode on the native item completion path."""
import json


from .script_patterns import _EFFECTS


# The recognizer's identity allowlist maps to known Mojang field names.
EFFECTS = {f"minecraft:{name}": name.upper() for name in _EFFECTS}


def _float(value):
    return f"{float(value)!r}f"


def _statement(effect, ticks, amplifier, particles):
    visible = str(particles).lower()
    return f"player.addEffect(new MobEffectInstance(MobEffects.{effect}, {ticks}, {amplifier}, false, {visible}, {visible}));"


def _registration(namespace, name, food, tag, effect, ticks, amplifier, particles, second=None):
    # IDs and tags are validated as bounded ASCII before rendering. JSON string
    # quoting then produces a Java-compatible literal without Unicode escapes.
    guard = "" if tag is None else f" && player.entityTags().contains({json.dumps(tag)})"
    always = ".alwaysEdible()" if food["always_edible"] else ""
    effects = [_statement(effect, ticks, amplifier, particles)]
    if second is not None:
        effects.append(_statement(*second))
    statements = "\n                    ".join(effects)
    return f'''\
        var key = ResourceKey.create(Registries.ITEM, Identifier.fromNamespaceAndPath({json.dumps(namespace)}, {json.dumps(name)}));
        var properties = new Item.Properties().setId(key).stacksTo({food['stack_size']})
            .food(new FoodProperties.Builder().nutrition({food['nutrition']})
                    .saturationModifier({_float(food['saturation_modifier'])}){always}.build(),
                Consumable.builder().animation(ItemUseAnimation.EAT).consumeSeconds({_float(food['duration'])}).build())
            .component(DataComponents.USE_EFFECTS, new UseEffects(false, true, {_float(food['movement_modifier'])}));
        Registry.register(BuiltInRegistries.ITEM, key, new Item(properties) {{
            @Override
            public ItemStack finishUsingItem(ItemStack stack, Level level, LivingEntity eater) {{
                ItemStack remaining = super.finishUsingItem(stack, level, eater);
                if (eater instanceof ServerPlayer player && player.isAlive() && !player.isRemoved(){guard}) {{
                    {statements}
                }}
                return remaining;
            }}
        }});
'''


def _module(package, initializer, helpers=""):
    return f'''\
package {package};

import net.fabricmc.api.ModInitializer;
import net.minecraft.core.Registry;
import net.minecraft.core.component.DataComponents;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.core.registries.Registries;
import net.minecraft.resources.Identifier;
import net.minecraft.resources.ResourceKey;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.effect.MobEffectInstance;
import net.minecraft.world.effect.MobEffects;
import net.minecraft.world.entity.LivingEntity;
import net.minecraft.world.food.FoodProperties;
import net.minecraft.world.item.Item;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.ItemUseAnimation;
import net.minecraft.world.item.component.Consumable;
import net.minecraft.world.item.component.UseEffects;
import net.minecraft.world.level.Level;

public final class MechanicMod implements ModInitializer {{
{initializer}{helpers}}}
'''


def source(package, namespace, name, food, tag, effect, ticks, amplifier, particles, second=None):
    initializer = "    @Override\n    public void onInitialize() {\n"
    return _module(package, initializer + _registration(
        namespace, name, food, tag, effect, ticks, amplifier, particles, second) + "    }\n")


def pair_source(package, bindings):
    """Generate one initializer with two isolated registrations in stable ID order."""
    first, second = bindings
    initializer = """    @Override
    public void onInitialize() {
        registerFirst();
        registerSecond();
    }
"""
    helpers = "\n    private static void registerFirst() {\n" + _registration(*first) + "    }\n"
    helpers += "\n    private static void registerSecond() {\n" + _registration(*second) + "    }\n"
    return _module(package, initializer, helpers)
