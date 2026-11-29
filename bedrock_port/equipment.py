"""Standalone Bedrock equipment rules for the Fabric / Java 26.3 generator.

Call ``plan_equipment(definition.body)`` after the planner validates the
``minecraft:item`` document envelope and description. Keep the existing icon,
texture and locale resolution. A not_applicable result leaves the static item
path alone; manual results belong in the report and must not fall back to plain
items. For planned results, insert the registration block into ``onInitialize``
instead of ``registerItem``. Add imports for ``world.entity.EquipmentSlot``,
``world.entity.EquipmentSlotGroup``, ``world.entity.ai.attributes.{Attributes,
AttributeModifier}``, and ``world.item.component.ItemAttributeModifiers`` (all
under ``net.minecraft``). Use the optional model as a replacement at the returned
resource-relative path; texture and item-definition resources are unchanged.

GameTest wiring should use the generated registry key and a fresh stack. Check
stack limit and maximum damage; equip in the planned slot and verify the stack's
EQUIPPABLE slot and actual placement. On a player with no effects or other
attribute modifiers, compare a fully charged noncritical main-hand hit against
an unarmored target with an empty-hand hit; the difference should be the planned
bonus. Verify offhand grants no attack damage and no attack-speed modifier was
added. Handheld display and any worn visuals need separate client checks: the
item model is not an equipped armor asset. These are property conversions, not
claims of parity in combat timing, mining, durability triggers, or visuals.
"""

from dataclasses import dataclass
import re
from typing import Literal


_ID = re.compile(r"[a-z0-9_][a-z0-9_.-]*:[a-z0-9_][a-z0-9_.-]*")
_SLOTS = {f"slot.armor.{slot.lower()}": slot for slot in ("HEAD", "CHEST", "LEGS", "FEET")}
_MANUAL = {
    "minecraft:digger": "Bedrock block selectors, mining speeds and harvest/drop behavior need a Java tool rule mapping",
    "minecraft:durability_sensor": "Bedrock durability thresholds and their effects need Java event handling",
    "minecraft:enchantable": "Bedrock enchantment slots and eligibility need Java enchantment tags and rules",
    "minecraft:repairable": "Bedrock repair ingredients and repair amounts need Java repair rules",
    "minecraft:shooter": "Bedrock ammunition, charge and projectile behavior need Java item logic",
    "minecraft:throwable": "Bedrock throwing and launch behavior need Java item logic",
    "minecraft:weapon": "legacy Bedrock hit, target and mining events need Java callbacks",
}
_EQUIPMENT = {"minecraft:damage", "minecraft:durability", "minecraft:wearable"} | _MANUAL.keys()
_BASELINE = {"minecraft:icon", "minecraft:max_stack_size", "minecraft:hand_equipped"}


@dataclass(frozen=True)
class EquipmentPlan:
    status: Literal["planned", "manual", "not_applicable"]
    identifier: str | None = None
    stack_size: int | None = None
    durability: int | None = None
    damage_bonus: int | None = None
    slot: str | None = None
    handheld: bool = False
    reasons: tuple[str, ...] = ()


def _integer(value, low, high):
    return type(value) is int and low <= value <= high


def _fields(value, component, allowed, reasons):
    if not isinstance(value, dict):
        reasons.append(f"{component}: expected an object")
        return False
    for key in sorted(value.keys() - allowed):
        reasons.append(f"{component}.{key}: unsupported field")
    return True


def plan_equipment(item: dict) -> EquipmentPlan:
    """Plan properties from the inner ``minecraft:item`` object, without resolving assets."""
    components = item.get("components") if isinstance(item, dict) else None
    if not isinstance(components, dict):
        return EquipmentPlan("manual", reasons=("components: expected an object",))
    hand = components.get("minecraft:hand_equipped", False)
    if not (_EQUIPMENT & components.keys()) and hand is False:
        return EquipmentPlan("not_applicable")

    description = item.get("description")
    identifier = description.get("identifier") if isinstance(description, dict) else None
    if (not isinstance(identifier, str) or len(identifier) > 255 or not _ID.fullmatch(identifier)
            or identifier.startswith("minecraft:")):
        return EquipmentPlan("manual", reasons=("description.identifier: expected a custom namespaced identifier",))

    reasons = []
    _fields(item, "minecraft:item", {"description", "components"}, reasons)
    _fields(description, "description", {"identifier", "menu_category"}, reasons)
    stack = durability = damage = slot = None
    for component, value in sorted(components.items()):
        if component == "minecraft:damage":
            if _integer(value, 0, 2047):  # Java ATTACK_DAMAGE max is 2048; the player base is 1.
                damage = value
            else:
                reasons.append(f"{component}: expected an integer bonus from 0 to 2047 for a player with base damage 1")
        elif component == "minecraft:durability":
            if not _fields(value, component, {"max_durability", "damage_chance"}, reasons):
                continue
            maximum = value.get("max_durability")
            if _integer(maximum, 1, 2147483647):
                durability = maximum
            else:
                reasons.append(f"{component}.max_durability: expected an integer from 1 to 2147483647")
            if "damage_chance" in value:
                chance = value["damage_chance"]
                if (not isinstance(chance, dict) or chance.keys() != {"min", "max"}
                        or not all(_integer(chance[key], 0, 100) for key in ("min", "max"))
                        or chance["min"] > chance["max"]):
                    reasons.append(f"{component}.damage_chance: expected integer min and max percentages in ascending order")
                elif chance["min"] != 100:
                    reasons.append(f"{component}.damage_chance: Java durability has no equivalent Bedrock per-use chance")
        elif component == "minecraft:wearable":
            if not _fields(value, component, {"slot", "protection"}, reasons):
                continue
            source_slot = value.get("slot")
            slot = _SLOTS.get(source_slot) if isinstance(source_slot, str) else None
            if slot is None:
                reasons.append(f"{component}.slot: only the four player armor slots have an automatic mapping")
            protection = value.get("protection", 0)
            if type(protection) is not int or protection < 0:
                reasons.append(f"{component}.protection: expected a nonnegative integer")
            elif protection:
                reasons.append(f"{component}.protection: Java armor does not use Bedrock's damage reduction formula")
        elif component == "minecraft:max_stack_size":
            if _integer(value, 1, 64):
                stack = value
            else:
                reasons.append(f"{component}: expected an integer from 1 to 64")
        elif component == "minecraft:hand_equipped":
            if type(value) is not bool:
                reasons.append(f"{component}: expected a boolean")
        elif component in _MANUAL:
            reasons.append(f"{component}: {_MANUAL[component]}")
        elif component not in _BASELINE:
            reasons.append(f"{component}: no equipment conversion rule for this component")

    if stack is not None and stack != 1:
        if durability is not None:
            reasons.append("minecraft:max_stack_size: Java damageable items cannot stack")
        elif slot is not None:
            reasons.append("minecraft:max_stack_size: Bedrock player armor slots require nonstackable items")
    elif (durability is not None and slot is None
          and "minecraft:max_stack_size" not in components):
        reasons.append("minecraft:max_stack_size: specify 1 for a damageable item outside a player armor slot")
    if reasons:
        return EquipmentPlan("manual", identifier=identifier, reasons=tuple(reasons))
    if stack is None:
        stack = 1 if durability is not None or slot is not None else 64
    return EquipmentPlan("planned", identifier, stack, durability, damage, slot, hand)


def render_equipment_registration(plan: EquipmentPlan) -> str | None:
    """Render a scoped block for GeneratedMod.onInitialize; non-plans never emit."""
    if plan.status != "planned":
        return None
    namespace, name = plan.identifier.split(":")
    properties = "new Item.Properties().setId(key)"
    if plan.durability is not None:
        properties += f".durability({plan.durability})"  # Also sets the maximum stack size to 1.
    else:
        properties += f".stacksTo({plan.stack_size})"
    if plan.slot is not None:
        properties += f".equippable(EquipmentSlot.{plan.slot})"
    if plan.damage_bonus is not None:
        properties += (
            "\n                    .attributes(ItemAttributeModifiers.builder()\n"
            "                            .add(Attributes.ATTACK_DAMAGE, "
            f"new AttributeModifier(Item.BASE_ATTACK_DAMAGE_ID, {plan.damage_bonus}, "
            "AttributeModifier.Operation.ADD_VALUE), EquipmentSlotGroup.MAINHAND)\n"
            "                            .build())"
        )
    return f'''        {{
            var id = Identifier.fromNamespaceAndPath("{namespace}", "{name}");
            var key = ResourceKey.create(Registries.ITEM, id);
            var properties = {properties};
            Registry.register(BuiltInRegistries.ITEM, key, new Item(properties));
        }}'''


def render_equipment_item_model(plan: EquipmentPlan) -> tuple[str, dict] | None:
    """Render only the explicit handheld transform as an item-model resource."""
    if plan.status != "planned" or not plan.handheld:
        return None
    namespace, name = plan.identifier.split(":")
    return (f"assets/{namespace}/models/item/{name}.json",
            {"parent": "minecraft:item/handheld", "textures": {"layer0": f"{namespace}:item/{name}"}})
