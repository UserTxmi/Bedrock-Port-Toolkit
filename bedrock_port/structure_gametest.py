"""Bounded server placement checks; these are not Bedrock fidelity assertions."""
from .reader import InputError, safe_path
from .structure_codec import JavaState, encode_java_structure
from .structure_plan import structure_identifier


PLACEMENT_SOURCE = "bedrockport/gametest/StructureGameTests.java"
# The leading hyphen is legal in a Java ID but not in this toolkit's structure IDs.
PLACEMENT_ARENA = "-placement_arena"
PLACEMENT_TEST = "-place"
_LIMIT = 16


def structure_id(identifier):
    try:
        namespace, name = identifier.split(":", 1)
        if structure_identifier(f"structures/{namespace}/{name}.mcstructure") == identifier:
            return namespace, name
    except (AttributeError, ValueError, InputError):
        pass
    raise InputError(f"invalid generated structure identifier: {identifier!r}")


def placement_check(entry, root, mod_id):
    namespace, name = structure_id(entry.id)
    size = entry.data.get("size") if isinstance(entry.data, dict) else None
    if (not isinstance(size, list) or len(size) != 3
            or any(type(axis) is not int or axis < 1 for axis in size)):
        raise InputError(f"invalid Java structure size: {entry.id}")
    if max(size) > _LIMIT:
        return {"status": "not_tested", "reason": f"Template exceeds the {_LIMIT}-block-per-axis placement test limit"}
    # Keep a reserved terminal segment so e.g. foo and foo.json/bar both fit.
    test_path = f"structure/{namespace}/{name}/{PLACEMENT_TEST}"
    try:
        safe_path(f"{root}/resources/data/{mod_id}/test_instance/{test_path}.json")
    except InputError:
        return {"status": "not_tested", "reason": "Template path exceeds generated GameTest resource limits"}
    return {"status": "not_run", "game_test": f"{mod_id}:{test_path}"}


def placement_arena_nbt():
    # A nonempty shared arena gives Minecraft real test bounds, without a per-template wrapper.
    return encode_java_structure((_LIMIT,) * 3, [JavaState("minecraft:stone")], [((0, 0, 0), 0)])


PLACEMENT_JAVA = b"""\
package bedrockport.gametest;

import net.minecraft.core.BlockPos;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.resources.Identifier;
import net.minecraft.world.level.block.Block;
import net.minecraft.world.level.levelgen.structure.templatesystem.StructurePlaceSettings;

final class StructureGameTests {
    static void checkPlacement(GameTestHelper test, String id, int width, int height, int depth) {
        var level = test.getLevel();
        var template = level.getStructureTemplateManager().get(Identifier.parse(id))
                .orElseThrow(() -> test.assertionException("Missing structure template " + id));
        var size = template.getSize();
        test.assertValueEqual(size.getX(), width, "Width of " + id);
        test.assertValueEqual(size.getY(), height, "Height of " + id);
        test.assertValueEqual(size.getZ(), depth, "Depth of " + id);
        var origin = test.absolutePos(BlockPos.ZERO);
        var settings = new StructurePlaceSettings();
        settings.setBoundingBox(template.getBoundingBox(settings, origin));
        test.assertTrue(template.placeInWorld(level, origin, origin, settings, level.getRandom(), Block.UPDATE_ALL),
                "Minecraft did not place template " + id);
        test.succeed();
    }
}
"""
