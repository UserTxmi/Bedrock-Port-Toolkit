"""One documented non-merging vertical_half pattern. Never infer this from a name."""
import re
import struct
import zlib

from .reader import InputError

TRAIT = {"minecraft:placement_position": {"enabled_states": ["minecraft:vertical_half"]}}
BOX = {"origin": [-8, 0, -8], "size": [16, 8, 16]}
DRY = {"detection_rules": [{"liquid_type": "water", "can_contain_liquid": False,
                            "on_liquid_touches": "blocking"}]}
SOURCE = "bedrockport/generated/NonMergingHalfBlock.java"


def exact(actual, expected):
    # Normal Python container equality treats False as coordinate 0.
    if isinstance(expected, dict):
        return isinstance(actual, dict) and actual.keys() == expected.keys() and all(
            exact(actual[k], v) for k, v in expected.items())
    if isinstance(expected, list):
        return isinstance(actual, list) and len(actual) == len(expected) and all(
            exact(a, b) for a, b in zip(actual, expected))
    if type(expected) in (int, float):
        return type(actual) in (int, float) and actual == expected
    return type(actual) is type(expected) and actual == expected


def require(ok, message):
    if not ok:
        raise InputError("non-merging half block: " + message)


def material(document, packs, resources):
    """Require the authored block, its unique bound mesh, and a single-color opaque texture."""
    block = document["minecraft:block"]
    c = block["components"]
    require(document["format_version"] == "1.21.80" and "use_beta_features" not in document,
            "expected stable format 1.21.80")
    require(block["description"].keys() <= {"identifier", "traits", "menu_category"} and
            block["description"].get("traits") == TRAIT, "only the vertical_half trait is supported")
    require(c.keys() == {"minecraft:geometry", "minecraft:material_instances", "minecraft:selection_box",
                         "minecraft:collision_box", "minecraft:liquid_detection"}, "expected explicit dry liquid rule and no other components")
    require(exact(c["minecraft:selection_box"], BOX) and exact(c["minecraft:collision_box"], BOX),
            "outline and collision must both be lower half boxes")
    require(exact(c["minecraft:liquid_detection"], DRY), "only explicitly dry blocking water behavior is supported")
    require(exact(block.get("permutations"), [{"condition": "query.block_state('minecraft:vertical_half') == 'top'",
        "components": {"minecraft:transformation": {"translation": [0, 0.5, 0]}}}]),
        "expected only an upper-half translation")
    materials = c["minecraft:material_instances"]
    key = materials.get("*", {}).get("texture") if isinstance(materials, dict) and isinstance(materials.get("*"), dict) else None
    require(isinstance(key, str) and key.strip() and materials == {"*": {"texture": key, "render_method": "opaque"}},
            "expected a single opaque material")
    identifier = c["minecraft:geometry"]
    require(isinstance(identifier, str) and re.fullmatch(r"geometry\.[a-z0-9_]+", identifier),
            "expected a custom geometry identifier")
    require(len(packs) == 1 and "blocks.json" not in packs[0].files, "expected one unambiguous resource pack")
    pack = packs[0]
    # A conservative gate, not an attempt to simulate resource pack stacking.
    path = resources.half_model_path(pack)
    require(path, "expected one block model in the resource pack")
    mesh = resources.read(pack, path)
    uv = {f: {"uv": [0, 0], "uv_size": [16, 16 if f in ("up","down") else 8]}
          for f in ("up","down","north","east","south","west")}
    expected = {"format_version":"1.12.0","minecraft:geometry":[{
        "description":{"identifier":identifier,"texture_width":16,"texture_height":16},
        "bones":[{"name":"base","pivot":[0,0,0],"cubes":[{**BOX,"uv":uv}]}]}]}
    require(exact(mesh, expected), "referenced mesh does not match the single lower cuboid")
    path, raw = resources.texture(packs, "block", key)
    # This first profile has no orientation-dependent UV mapping. Do not guess how a
    # patterned, alpha-bearing or palette texture should look on any transformed face.
    require(resources.half_texture_ok(pack, path, raw), "texture must be solid opaque 8-bit RGB or RGBA")
    return key, (path, raw)


def uniform_opaque(raw):
    """Check pixels without guessing UV orientation. Caller validated bounded static PNG in texture()."""
    width, height, depth, color = struct.unpack_from(">IIBB", raw, 16)
    if depth != 8 or color not in (2, 6):
        return False
    pos, chunks = 8, []
    while pos < len(raw):
        size = int.from_bytes(raw[pos:pos + 4], "big")
        kind = raw[pos + 4:pos + 8]
        if kind == b"tRNS":
            return False
        if kind == b"IDAT":
            chunks.append(raw[pos + 8:pos + 8 + size])
        pos += 12 + size
    channels = 3 if color == 2 else 4
    stride = 1 + width * channels
    scan = zlib.decompressobj().decompress(b"".join(chunks), height * stride + 1)
    # The first pixel of the first row has zero left, above and upper-left neighbors.
    pixel = scan[1:1 + channels]
    if color == 6 and pixel[-1] != 255:
        return False
    zero = bytes(channels)
    half = bytes(v - v // 2 for v in pixel)
    # Expected residuals for a uniform image in each legal PNG filter. Only first
    # row and first column differ; no generic pixel decoder or external dependency.
    for y in range(height):
        mode = scan[y * stride]
        leading, remaining = {
            0: (pixel, pixel), 1: (pixel, zero),
            2: (zero, zero) if y else (pixel, pixel),
            3: (half, zero) if y else (pixel, half),
            4: (zero, zero) if y else (pixel, zero),
        }[mode]
        if scan[y * stride + 1:(y + 1) * stride] != leading + remaining * (width - 1):
            return False
    return True


JAVA = b"""package bedrockport.generated;

import net.minecraft.core.BlockPos;
import net.minecraft.core.Direction;
import net.minecraft.world.item.context.BlockPlaceContext;
import net.minecraft.world.level.BlockGetter;
import net.minecraft.world.level.block.Block;
import net.minecraft.world.level.block.state.BlockState;
import net.minecraft.world.level.block.state.StateDefinition;
import net.minecraft.world.level.block.state.properties.BlockStateProperties;
import net.minecraft.world.level.block.state.properties.Half;
import net.minecraft.world.phys.shapes.CollisionContext;
import net.minecraft.world.phys.shapes.VoxelShape;

// Deliberately not a SlabBlock: this shape has two states, never a double or waterlogged state.
public final class NonMergingHalfBlock extends Block {
    private static final VoxelShape BOTTOM = Block.box(0, 0, 0, 16, 8, 16);
    private static final VoxelShape TOP = Block.box(0, 8, 0, 16, 16, 16);
    public NonMergingHalfBlock(Properties props) {
        super(props);
        registerDefaultState(defaultBlockState().setValue(BlockStateProperties.HALF, Half.BOTTOM));
    }
    @Override protected void createBlockStateDefinition(StateDefinition.Builder<Block, BlockState> builder) {
        builder.add(BlockStateProperties.HALF);
    }
    @Override public BlockState getStateForPlacement(BlockPlaceContext context) {
        Direction face = context.getClickedFace();
        double hitY = context.getClickLocation().y() - context.getClickedPos().getY();
        boolean top = face == Direction.DOWN || (face != Direction.UP && hitY > 0.5);
        return defaultBlockState().setValue(BlockStateProperties.HALF, top ? Half.TOP : Half.BOTTOM);
    }
    @Override protected VoxelShape getShape(BlockState state, BlockGetter level, BlockPos pos, CollisionContext ctx) {
        return state.getValue(BlockStateProperties.HALF) == Half.TOP ? TOP : BOTTOM;
    }
}
"""

# Included only in projects containing the recognized shape.
GAME_TEST = """
    private static void checkHalfPiece(GameTestHelper test, String id, Map<String, Long> drops) {
        var b = block(test, id);
        var level = test.getLevel();
        var where = new BlockPos(1, 2, 1);
        var pos = test.absolutePos(where);
        var prop = net.minecraft.world.level.block.state.properties.BlockStateProperties.HALF;
        var player = test.makeMockServerPlayerInLevel();
        try {
            player.setGameMode(net.minecraft.world.level.GameType.SURVIVAL);
            var stand = test.absolutePos(new BlockPos(0, 1, 2));
            player.snapTo(stand.getX() + .5, stand.getY(), stand.getZ() + .5, 0, 0);
            var hand = net.minecraft.world.InteractionHand.MAIN_HAND;
            test.assertTrue(!(b instanceof SlabBlock) && b.getStateDefinition().getPossibleStates().size() == 2,
                    "Expected exactly two non-slab states");
            Direction[] faces = {Direction.UP, Direction.DOWN, Direction.EAST, Direction.EAST, Direction.EAST};
            double[] heights = {1, 0, .25, .5, .75};
            boolean[] upper = {false, true, false, false, true};
            for (int i = 0; i < faces.length; i++) {
                var face = faces[i];
                var against = pos.relative(face.getOpposite());
                level.setBlockAndUpdate(pos, Blocks.AIR.defaultBlockState());
                level.setBlockAndUpdate(against, Blocks.STONE.defaultBlockState());
                var stack = new ItemStack(item(test, id), 4);
                player.setItemInHand(hand, stack);
                var hit = new net.minecraft.world.phys.Vec3(against.getX() + (face == Direction.EAST ? 1.0 : .5),
                        against.getY() + heights[i], against.getZ() + .5);
                var target = new net.minecraft.world.phys.BlockHitResult(hit, face, against, false);
                test.assertTrue(player.gameMode.useItemOn(player, level, stack, hand, target).consumesAction(),
                        "Survival placement failed");
                var state = level.getBlockState(pos);
                test.assertTrue(state.is(b), "Block item failed to place at expected position");
                test.assertValueEqual(stack.getCount(), 3, "Expected exactly one placed item");
                test.assertValueEqual(state.getValue(prop).getSerializedName(), upper[i] ? "top" : "bottom",
                        "Placement face/midpoint decision");
                var bounds = new net.minecraft.world.phys.AABB(0, upper[i] ? .5 : 0, 0, 1, upper[i] ? 1 : .5, 1);
                for (var shape : java.util.List.of(state.getShape(level, pos), state.getCollisionShape(level, pos))) {
                    test.assertValueEqual(shape.toAabbs(), java.util.List.of(bounds), "Outline/collision");
                }
                test.assertTrue(state.getFluidState().isEmpty(), "Half block is dry");
                // Click the exposed plane: ordinary block placement uses the next cell; it must
                // not replace the existing half, turn it double or silently consume extra items.
                var outward = upper[i] ? Direction.DOWN : Direction.UP;
                var adjacent = pos.relative(outward);
                level.setBlockAndUpdate(adjacent, Blocks.AIR.defaultBlockState());
                var surface = new net.minecraft.world.phys.Vec3(pos.getX()+.5, pos.getY()+.5, pos.getZ()+.5);
                var second = new net.minecraft.world.phys.BlockHitResult(surface, outward, pos, false);
                test.assertTrue(player.gameMode.useItemOn(player, level, stack, hand, second).consumesAction(),
                        "Survival neighbor placement failed");
                test.assertTrue(level.getBlockState(pos) == state && level.getBlockState(adjacent).is(b),
                        "Expected separate neighbor, never a merged block");
                test.assertValueEqual(stack.getCount(), 2, "Expected exactly two placed items");
            }
            checkDrops(test, id, where, drops);
        } finally {
            level.getServer().getPlayerList().remove(player);
        }
        test.succeed();
    }
"""
