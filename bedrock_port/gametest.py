"""Render server GameTests for a converted Fabric 26.3 project."""
import json
import re

from . import half_piece
from .planner import Plan, _identifier
from .reader import InputError
from .structure_gametest import (PLACEMENT_ARENA, PLACEMENT_JAVA, PLACEMENT_SOURCE,
                                 placement_arena_nbt, placement_check)


GAMETEST_ROOT = "src/generated/gametest"
GAMETEST_MOD_ID = "bedrock_port_gametest"
_ENTRYPOINT = "bedrockport.gametest.GeneratedGameTests"
RECIPE_TYPES = {"recipe_shapeless": "minecraft:crafting_shapeless", "recipe_furnace": "minecraft:smelting"}
_JAVA_ID = re.compile(r"[a-z0-9_.-]+:[a-z0-9_./-]+")
_MOB_SMOKE = """\
    private static void checkSummonableMob(GameTestHelper test, String id) {
        var type = BuiltInRegistries.ENTITY_TYPE.getOptional(Identifier.parse(id))
            .orElseThrow(() -> test.assertionException("Missing generated entity " + id));
        var entity = test.spawn(type, 0, 1, 0);
        test.assertTrue(entity.getType() == type && entity instanceof net.minecraft.world.entity.PathfinderMob,
            "Expected the generated pathfinding mob " + id);
        test.succeed();
    }

"""


def generated_id(identifier):
    if not _identifier(identifier) or identifier.startswith("minecraft:"):
        raise InputError(f"invalid generated identifier: {identifier!r}")
    return identifier.split(":")


def equipment_payload(entry):
    equipment = getattr(entry, "equipment", None)
    if equipment is not None and (equipment.status != "planned" or equipment.identifier != entry.id
                                  or equipment.slot not in (None, "HEAD", "CHEST", "LEGS", "FEET")):
        raise InputError(f"invalid equipment plan: {entry.id}")
    return equipment


def recipe_payload(entry):
    recipe = getattr(entry, "recipe_json", None)
    if not isinstance(recipe, dict) or recipe.get("type") != RECIPE_TYPES[entry.kind]:
        raise InputError(f"missing or invalid recipe payload: {entry.id}")
    return recipe


def _java_item_id(identifier):
    # Only resolved Minecraft resource IDs, never Java syntax or tag references.
    if not isinstance(identifier, str) or not _JAVA_ID.fullmatch(identifier):
        raise InputError(f"invalid resolved item identifier: {identifier!r}")
    return f'"{identifier}"'


def _drop_expectation(loot):
    """Return exact item totals if every pool outcome is fixed, or null for random loot."""
    totals = {}
    for pool in loot["pools"]:
        rolls = pool["rolls"]
        if isinstance(rolls, dict):
            if rolls["min"] != rolls["max"]:
                return "null"
            rolls = rolls["min"]
        if not rolls:
            continue
        outcomes = {(row["name"], row["modifier"]["count"] if "modifier" in row else 1)
                    for row in pool["entries"]}
        if len(outcomes) != 1:
            return "null"
        (identifier, count), = outcomes
        totals[identifier] = totals.get(identifier, 0) + rolls * count
    entries = ", ".join(f"Map.entry({_java_item_id(identifier)}, {count}L)"
                        for identifier, count in sorted(totals.items()))
    return f"Map.ofEntries({entries})"


_JAVA = """\
package bedrockport.gametest;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.Map;
import java.util.function.Consumer;
import net.fabricmc.api.ModInitializer;
import net.minecraft.core.BlockPos;
import net.minecraft.core.Direction;
import net.minecraft.core.Registry;
import net.minecraft.core.component.DataComponents;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.core.registries.Registries;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.resources.Identifier;
import net.minecraft.resources.ResourceKey;
import net.minecraft.world.entity.EquipmentSlot;
import net.minecraft.world.entity.ai.attributes.AttributeModifier;
import net.minecraft.world.entity.ai.attributes.Attributes;
import net.minecraft.world.item.Item;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.Items;
import net.minecraft.world.item.crafting.CraftingInput;
import net.minecraft.world.item.crafting.Recipe;
import net.minecraft.world.item.crafting.RecipeType;
import net.minecraft.world.item.crafting.SingleRecipeInput;
import net.minecraft.world.level.block.Block;
import net.minecraft.world.level.block.Blocks;
import net.minecraft.world.level.block.RotatedPillarBlock;
import net.minecraft.world.level.block.SlabBlock;
import net.minecraft.world.level.block.StairBlock;
import net.minecraft.world.level.block.WallBlock;
import net.minecraft.world.level.block.entity.FurnaceBlockEntity;

public final class GeneratedGameTests implements ModInitializer {
    @Override
    public void onInitialize() {
%s
    }

    private static void register(String path, Consumer<GameTestHelper> check) {
        var function = Identifier.fromNamespaceAndPath("%s", path);
        Registry.register(BuiltInRegistries.TEST_FUNCTION, function, check);
    }

    private static Item item(GameTestHelper test, String id) {
        return BuiltInRegistries.ITEM.getOptional(Identifier.parse(id))
                .orElseThrow(() -> test.assertionException("Missing item " + id));
    }

    private static void checkItem(GameTestHelper test, String id, int stackSize) {
        var stack = new ItemStack(item(test, id));
        test.assertValueEqual(stack.getMaxStackSize(), stackSize, "Stack limit for " + id);
        test.succeed();
    }

%s    private static void checkEquipment(GameTestHelper test, String id, int stackSize, int durability,
                                       Integer damage, EquipmentSlot slot) {
        var stack = new ItemStack(item(test, id));
        test.assertValueEqual(stack.getMaxStackSize(), stackSize, "Stack limit for " + id);
        test.assertValueEqual(stack.getMaxDamage(), durability, "Maximum durability for " + id);
        var equippable = stack.get(DataComponents.EQUIPPABLE);
        if (slot != null) {
            test.assertTrue(equippable != null, "Missing equippable component for " + id);
            test.assertValueEqual(equippable.slot(), slot, "Equipment slot for " + id);
        } else {
            test.assertTrue(equippable == null, "Unexpected equippable component for " + id);
        }
        for (var hand : new EquipmentSlot[] {EquipmentSlot.MAINHAND, EquipmentSlot.OFFHAND}) {
            var modifiers = new ArrayList<AttributeModifier>();
            stack.forEachModifier(hand, (attribute, modifier) -> {
                test.assertTrue(!attribute.equals(Attributes.ATTACK_SPEED), "Unexpected attack speed for " + id);
                if (attribute.equals(Attributes.ATTACK_DAMAGE)) modifiers.add(modifier);
            });
            if (hand == EquipmentSlot.MAINHAND && damage != null) {
                test.assertValueEqual(modifiers.size(), 1, "Main-hand damage modifiers for " + id);
                var modifier = modifiers.getFirst();
                test.assertValueEqual(modifier.id(), Item.BASE_ATTACK_DAMAGE_ID, "Attack modifier ID for " + id);
                test.assertValueEqual(modifier.operation(), AttributeModifier.Operation.ADD_VALUE, "Damage operation for " + id);
                test.assertValueEqual(modifier.amount(), damage.doubleValue(), "Attack damage for " + id);
            } else {
                test.assertTrue(modifiers.isEmpty(), "Unexpected attack damage for " + id + " in " + hand);
            }
        }
        test.succeed();
    }

    private static Block block(GameTestHelper test, String id) {
        return BuiltInRegistries.BLOCK.getOptional(Identifier.parse(id))
                .orElseThrow(() -> test.assertionException("Missing block " + id));
    }

    private static void checkBlock(GameTestHelper test, String id) {
        var block = block(test, id);
        var item = item(test, id);
        var pos = new BlockPos(1, 1, 1);
        test.setBlock(pos, block);
        test.assertBlockPresent(block, pos);
        var level = test.getLevel();
        var absolute = test.absolutePos(pos);
        var drops = Block.getDrops(level.getBlockState(absolute), level, absolute, null, null, ItemStack.EMPTY);
        test.assertValueEqual(drops.size(), 1, "Drop stacks for " + id);
        test.assertTrue(drops.getFirst().is(item), "Wrong dropped item for " + id);
        test.assertValueEqual(drops.getFirst().getCount(), 1, "Drop count for " + id);
        test.succeed();
    }

    private static void checkBlock(GameTestHelper test, String id, Map<String, Long> expected) {
        var block = block(test, id);
        var pos = new BlockPos(1, 1, 1);
        test.setBlock(pos, block);
        test.assertBlockPresent(block, pos);
        checkDrops(test, id, pos, expected);
        test.succeed();
    }

    private static void checkDrops(GameTestHelper test, String id, BlockPos pos, Map<String, Long> expected) {
        var level = test.getLevel();
        var absolute = test.absolutePos(pos);
        var state = level.getBlockState(absolute);
        test.assertTrue(state.getBlock().asItem() == item(test, id), "Missing block item binding for " + id);
        // A random table still has to resolve as a loaded server resource.
        var key = state.getBlock().getLootTable()
                .orElseThrow(() -> test.assertionException("Missing loot table key for " + id));
        test.assertTrue(level.getServer().reloadableRegistries().lookup().lookupOrThrow(Registries.LOOT_TABLE)
                .get(key).isPresent(), "Missing loot table for " + id);
        if (expected != null) {
            var actual = new HashMap<String, Long>();
            for (var drop : Block.getDrops(state, level, absolute, null, null, ItemStack.EMPTY)) {
                var name = BuiltInRegistries.ITEM.getKey(drop.getItem()).toString();
                actual.merge(name, (long) drop.getCount(), Long::sum);
            }
            test.assertValueEqual(actual, expected, "Drop totals for " + id);
        }
    }

    private static void checkPillar(GameTestHelper test, String id, int light, Map<String, Long> drops) {
        var block = block(test, id);
        var pos = new BlockPos(1, 1, 1);
        test.assertTrue(block instanceof RotatedPillarBlock, "Wrong native block for " + id);
        test.assertValueEqual(block.defaultBlockState().getValue(RotatedPillarBlock.AXIS),
                Direction.Axis.Y, "Default pillar axis for " + id);
        for (var axis : Direction.Axis.values()) {
            test.setBlock(pos, block.defaultBlockState().setValue(RotatedPillarBlock.AXIS, axis));
            var state = test.getLevel().getBlockState(test.absolutePos(pos));
            test.assertValueEqual(state.getValue(RotatedPillarBlock.AXIS), axis, "Pillar axis for " + id);
            test.assertValueEqual(state.getLightEmission(), light, "Pillar light emission for " + id);
        }
        checkDrops(test, id, pos, drops);
        test.succeed();
    }

    private static void checkShape(GameTestHelper test, String id, Class<? extends Block> shape,
                                   Map<String, Long> drops) {
        test.assertTrue(shape.isInstance(block(test, id)), "Wrong native block for " + id);
        checkBlock(test, id, drops);
    }

    private static void checkRecipe(GameTestHelper test, String id, int width, int height,
                                    String resultId, int expectedCount, String... ingredients) {
        var stacks = new ArrayList<ItemStack>(ingredients.length);
        for (var ingredient : ingredients) {
            stacks.add(ingredient == null ? ItemStack.EMPTY : new ItemStack(item(test, ingredient)));
        }
        var input = CraftingInput.of(width, height, stacks);
        var level = test.getLevel();
        var key = ResourceKey.<Recipe<?>>create(Registries.RECIPE, Identifier.parse(id));
        var manager = level.getServer().getRecipeManager();
        var match = manager.getRecipeFor(RecipeType.CRAFTING, input, level, key)
                .orElseThrow(() -> test.assertionException("No recipe matched the input for " + id));
        test.assertValueEqual(match.id(), key, "Matched recipe for " + id);
        var result = match.value().assemble(input);
        test.assertTrue(result.is(item(test, resultId)), "Wrong recipe result for " + id);
        test.assertValueEqual(result.getCount(), expectedCount, "Recipe result count for " + id);
%s        test.succeed();
    }

    private static void checkSmelting(GameTestHelper test, String id, String ingredientId, String resultId,
                                      int expectedCount) {
        var input = new ItemStack(item(test, ingredientId));
        var level = test.getLevel();
        var key = ResourceKey.<Recipe<?>>create(Registries.RECIPE, Identifier.parse(id));
        var match = level.getServer().getRecipeManager()
                .getRecipeFor(RecipeType.SMELTING, new SingleRecipeInput(input), level, key)
                .orElseThrow(() -> test.assertionException("No smelting recipe matched the input for " + id));
        test.assertValueEqual(match.id(), key, "Matched smelting recipe for " + id);
        var pos = new BlockPos(1, 1, 1);
        test.setBlock(pos, Blocks.FURNACE);
        var furnace = (FurnaceBlockEntity) level.getBlockEntity(test.absolutePos(pos));
        furnace.setItem(0, input);
        furnace.setItem(1, new ItemStack(Items.COAL));
        var expected = item(test, resultId);
        test.succeedWhen(() -> {
            var result = furnace.getItem(2);
            test.assertTrue(result.is(expected), "Wrong furnace output for " + id);
            test.assertValueEqual(result.getCount(), expectedCount, "Furnace output count for " + id);
            test.assertTrue(furnace.getItem(0).isEmpty(), "Furnace did not consume input for " + id);
        });
    }
}
"""


_GLINT_CHECK = """\
    private static void checkGlintItem(GameTestHelper test, String id, int stackSize, boolean expected) {
        var stack = new ItemStack(item(test, id));
        test.assertValueEqual(stack.getMaxStackSize(), stackSize, "Stack limit for " + id);
        assertGlint(test, id, stack, expected);
        test.succeed();
    }

    private static void assertGlint(GameTestHelper test, String id, ItemStack stack, boolean expected) {
        var override = stack.get(DataComponents.ENCHANTMENT_GLINT_OVERRIDE);
        test.assertTrue(expected ? Boolean.TRUE.equals(override) : override == null, "Glint component for " + id);
        test.assertValueEqual(stack.hasFoil(), expected, "Glint behavior for " + id);
        test.assertTrue(!stack.isEnchanted(), "Glint must not enchant " + id);
    }

"""

_GLINT_RECIPE_CHECK = """\
        if (Boolean.TRUE.equals(new ItemStack(item(test, resultId)).get(DataComponents.ENCHANTMENT_GLINT_OVERRIDE))) {
            assertGlint(test, id, result, true);
        }
"""


def gametest_files(plan: Plan, *, structure_placements=None) -> dict[str, bytes]:
    """Return server GameTest files and optionally collect per-structure placement status."""
    files = {}
    registrations = []
    has_placement_checks = False

    def resource(path, data):
        files[f"{GAMETEST_ROOT}/resources/{path}"] = (
            json.dumps(data, indent=2, sort_keys=True) + "\n").encode()

    resource("fabric.mod.json", {"schemaVersion": 1, "id": GAMETEST_MOD_ID, "version": "1.0.0",
        "name": "Bedrock Port GameTests", "environment": "server", "entrypoints": {"main": [_ENTRYPOINT]},
        "depends": {"bedrock_port_generated": "*", "fabric-gametest-api-v1": "*"}})

    # Registry resources and biome attachment do not prove natural generation.
    planned = plan.planned
    has_glint = any(entry.kind == "item" and entry.data.get("glint") is True for entry in planned)
    entries = (entry for entry in planned if entry.kind not in ("biome", "world_feature", "feature_rule"))
    for entry in sorted(entries, key=lambda entry: (entry.kind, entry.id)):
        kind = entry.kind
        data = entry.data
        max_ticks = 20
        arena = "fabric-gametest-api-v1:empty"
        if kind != "structure":
            namespace, name = generated_id(entry.id)
        if kind == "structure":
            placement = placement_check(entry, GAMETEST_ROOT, GAMETEST_MOD_ID)
            if structure_placements is not None:
                structure_placements[entry.id] = placement
            if placement["status"] == "not_tested":
                continue
            test_path = placement["game_test"].split(":", 1)[1]
            arena = f"{GAMETEST_MOD_ID}:{PLACEMENT_ARENA}"
            size = ", ".join(map(str, data["size"]))
            call = f'StructureGameTests.checkPlacement(test, "{entry.id}", {size})'
            has_placement_checks = True
        elif kind == "item":
            equipment = equipment_payload(entry)
            if equipment is None:
                if has_glint and getattr(entry, "placer_stack_size", None) is None:
                    glint = "true" if data.get("glint") is True else "false"
                    call = f'checkGlintItem(test, "{entry.id}", {data["stack_size"]}, {glint})'
                else:
                    call = f'checkItem(test, "{entry.id}", {data["stack_size"]})'
            else:
                kind = "item_equipment"
                damage = "null" if equipment.damage_bonus is None else equipment.damage_bonus
                slot = "null" if equipment.slot is None else f"EquipmentSlot.{equipment.slot}"
                call = (f'checkEquipment(test, "{entry.id}", {equipment.stack_size}, '
                        f'{equipment.durability or 0}, {damage}, {slot})')
        elif kind == "entity":
            call = f'checkSummonableMob(test, "{entry.id}")'
        elif kind == "block":
            block_plan = getattr(entry, "block_plan", None)
            loot = getattr(entry, "loot_json", None)
            drops = (f'Map.of("{entry.id}", 1L)' if loot is None else _drop_expectation(loot))
            if block_plan is None:
                call = (f'checkBlock(test, "{entry.id}")' if loot is None
                        else f'checkBlock(test, "{entry.id}", {drops})')
            elif block_plan.family == "half_piece":
                kind = "block_half_piece"
                call = f'checkHalfPiece(test, "{entry.id}", {drops})'
            elif block_plan.family == "pillar":
                kind = "block_pillar"
                call = f'checkPillar(test, "{entry.id}", {block_plan.light}, {drops})'
            else:
                kind = f"block_{block_plan.family}"
                shape = {"slab": "SlabBlock", "stairs": "StairBlock", "wall": "WallBlock"}[block_plan.family]
                call = f'checkShape(test, "{entry.id}", {shape}.class, {drops})'
        elif kind == "recipe_shaped":
            rows = data["pattern"]
            ingredients = ", ".join(
                "null" if symbol == " " else _java_item_id(data["key"][symbol])
                for row in rows for symbol in row)
            call = (f'checkRecipe(test, "{entry.id}", {len(rows[0])}, {len(rows)}, '
                    f'{_java_item_id(data["result"])}, {data["count"]}, {ingredients})')
        elif kind in RECIPE_TYPES:
            recipe = recipe_payload(entry)
            result = _java_item_id(recipe["result"]["id"])
            count = recipe["result"]["count"]
            if kind == "recipe_furnace":
                max_ticks = recipe["cookingtime"] + 20
                call = f'checkSmelting(test, "{entry.id}", {_java_item_id(recipe["ingredient"])}, {result}, {count})'
            else:
                # Reverse source order, then pad the last row to a rectangular crafting input.
                ingredients = [_java_item_id(value) for value in reversed(recipe["ingredients"])]
                width = min(len(ingredients), 3)
                height = (len(ingredients) + width - 1) // width
                ingredients.extend(["null"] * (width * height - len(ingredients)))
                call = (f'checkRecipe(test, "{entry.id}", {width}, {height}, '
                        f'{result}, {count}, {", ".join(ingredients)})')
        else:
            raise InputError(f"unsupported planned kind: {kind}")
        if kind != "structure":
            test_path = f"{kind}/{namespace}/{name}"
        registrations.append(f'        register("{test_path}", test -> {call});')
        resource(f"data/{GAMETEST_MOD_ID}/test_instance/{test_path}.json", {
            "type": "minecraft:function", "function": f"{GAMETEST_MOD_ID}:{test_path}",
            "environment": "minecraft:default", "structure": arena, "max_ticks": max_ticks,
        })

    if has_placement_checks:
        files[f"{GAMETEST_ROOT}/java/{PLACEMENT_SOURCE}"] = PLACEMENT_JAVA
        files[f"{GAMETEST_ROOT}/resources/data/{GAMETEST_MOD_ID}/structure/{PLACEMENT_ARENA}.nbt"] = placement_arena_nbt()

    java_path = _ENTRYPOINT.replace(".", "/")
    files[f"{GAMETEST_ROOT}/java/{java_path}.java"] = (
        _JAVA % ("\n".join(registrations), GAMETEST_MOD_ID,
                 (_GLINT_CHECK if has_glint else "") +
                 (_MOB_SMOKE if any(entry.kind == "entity" for entry in planned) else "") +
                 (half_piece.GAME_TEST if any(getattr(e, "block_plan", None) and e.block_plan.family == "half_piece"
                     for e in planned) else ""), _GLINT_RECIPE_CHECK if has_glint else "")).encode()
    return files
