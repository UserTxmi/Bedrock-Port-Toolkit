"""Overlay independently authored placement checks onto disposable Structure Lab projects.

From the repository root, with Java 25 and Gradle 9.8.2:

    python -B -m tests.structure_fixture output/structure-input
    python -B -m bedrock_port convert output/structure-input/structure-lab output/structure-0
    python -B -m bedrock_port convert output/structure-input/structure-lab output/structure-90 --rotation 90
    python -B -m tests.structure_oracle output/structure-0 output/oracle-0 0
    python -B -m tests.structure_oracle output/structure-90 output/oracle-90 90
    gradle -p output/structure-0 -I output/oracle-0/overlay.gradle build runGameTest
    gradle -p output/structure-90 -I output/oracle-90/overlay.gradle build runGameTest

Check each project's build/test-results/gameTest/results.xml for four passing
GameTests: two generic placement tests and two oracle tests. Use fresh output
paths; regenerate the overlay after changing the generated GameTests.
"""
import argparse
import json
from pathlib import Path
import shutil


_ENTRYPOINT = "bedrockport.oracle.StructureOracle"
_MOD = "bedrock_port_gametest"
_INIT = """\
gradle.projectsEvaluated {
    def project = gradle.rootProject
    def overlay = new File(java.net.URI.create('%s'))
    project.sourceSets.gametest.java.setSrcDirs([new File(overlay, 'java')])
    project.sourceSets.gametest.resources.setSrcDirs([new File(overlay, 'resources')])
}
"""
_JAVA = """\
package bedrockport.oracle;

import java.util.function.Consumer;
import net.fabricmc.api.ModInitializer;
import net.minecraft.core.BlockPos;
import net.minecraft.core.Direction;
import net.minecraft.core.Registry;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.resources.Identifier;
import net.minecraft.world.level.block.Block;
import net.minecraft.world.level.block.Blocks;
import net.minecraft.world.level.block.RotatedPillarBlock;
import net.minecraft.world.level.levelgen.structure.templatesystem.StructurePlaceSettings;

public final class StructureOracle implements ModInitializer {
    @Override
    public void onInitialize() {
        register("oracle/axis_sample", StructureOracle::axis);
        register("oracle/nested/stone_sample", StructureOracle::nested);
    }

    private static void register(String path, Consumer<GameTestHelper> test) {
        Registry.register(BuiltInRegistries.TEST_FUNCTION,
                Identifier.fromNamespaceAndPath("bedrock_port_gametest", path), test);
    }

    private static void place(GameTestHelper test, String path) {
        var level = test.getLevel();
        var id = Identifier.fromNamespaceAndPath("structure_lab", path);
        var template = level.getStructureTemplateManager().get(id)
                .orElseThrow(() -> test.assertionException("Missing synthetic fixture " + id));
        var origin = test.absolutePos(BlockPos.ZERO);
        // Rotation was baked into the output by the converter; place without rotating in Java.
        test.assertTrue(template.placeInWorld(level, origin, origin, new StructurePlaceSettings(),
                level.getRandom(), Block.UPDATE_ALL), "Could not place synthetic fixture " + id);
    }

    private static void axis(GameTestHelper test) {
        var stoneA = new BlockPos(%s);
        var stoneB = new BlockPos(%s);
        var air = new BlockPos(%s);
        var omitted = new BlockPos(%s);
        var bone = new BlockPos(%s);
        test.setBlock(stoneA, Blocks.GOLD_BLOCK);
        test.setBlock(stoneB, Blocks.GOLD_BLOCK);
        test.setBlock(air, Blocks.GOLD_BLOCK);
        test.setBlock(omitted, Blocks.GOLD_BLOCK);
        place(test, "axis_sample");
        test.assertBlockPresent(Blocks.STONE, stoneA);
        test.assertBlockPresent(Blocks.STONE, stoneB);
        test.assertBlockPresent(Blocks.AIR, air);
        test.assertBlockPresent(Blocks.GOLD_BLOCK, omitted);
        test.assertBlockPresent(Blocks.BONE_BLOCK, bone);
        var state = test.getLevel().getBlockState(test.absolutePos(bone));
        test.assertValueEqual(state.getValue(RotatedPillarBlock.AXIS), Direction.Axis.%s, "Bone axis");
        test.succeed();
    }

    private static void nested(GameTestHelper test) {
        var omitted = new BlockPos(%s);
        var stone = new BlockPos(%s);
        test.setBlock(omitted, Blocks.GOLD_BLOCK);
        test.setBlock(stone, Blocks.GOLD_BLOCK);
        place(test, "nested/stone_sample");
        test.assertBlockPresent(Blocks.GOLD_BLOCK, omitted);
        test.assertBlockPresent(Blocks.STONE, stone);
        test.succeed();
    }
}
"""
# Authored from the source fixture, not from emitted NBT or rotation implementation.
_EXPECTATIONS = {
    0: ("0, 0, 0", "1, 0, 3", "0, 0, 1", "0, 0, 2", "2, 1, 1", "X", "0, 0, 0", "0, 0, 1"),
    90: ("3, 0, 0", "0, 0, 1", "2, 0, 0", "1, 0, 0", "2, 1, 2", "Z", "1, 0, 0", "0, 0, 0"),
}


def overlay(project, destination, rotation):
    project = Path(project).resolve()
    destination = Path(destination).resolve()
    if destination.is_relative_to(project) or project.is_relative_to(destination):
        raise ValueError("oracle overlay must be outside the converted project")
    source = project / "src/generated/gametest"
    test_names = ("axis_sample", "nested/stone_sample")
    instances = f"resources/data/{_MOD}/test_instance"
    placement_tests = [json.loads((source / instances / f"structure/structure_lab/{name}/-place.json").read_bytes())
                       for name in test_names]
    metadata = json.loads((source / "resources/fabric.mod.json").read_bytes())
    destination.mkdir(parents=True)
    for folder in ("java", "resources"):
        shutil.copytree(source / folder, destination / folder)
    metadata["entrypoints"]["main"].append(_ENTRYPOINT)
    (destination / "resources/fabric.mod.json").write_text(json.dumps(metadata), encoding="utf-8")
    java = destination / f"java/{_ENTRYPOINT.replace('.', '/')}.java"
    java.parent.mkdir(parents=True)
    java.write_text(_JAVA % _EXPECTATIONS[rotation], encoding="utf-8")
    for name, placement in zip(test_names, placement_tests):
        path = destination / instances / f"oracle/{name}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(dict(placement, function=f"{_MOD}:oracle/{name}")), encoding="utf-8")
    (destination / "overlay.gradle").write_text(_INIT % destination.as_uri(), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("project", help="converted synthetic Structure Lab fixture")
    parser.add_argument("overlay", help="new overlay directory outside the converted project")
    parser.add_argument("rotation", type=int, choices=(0, 90), help="rotation used during conversion")
    args = parser.parse_args()
    overlay(args.project, args.overlay, args.rotation)
