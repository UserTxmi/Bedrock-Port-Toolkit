import json
from pathlib import Path
import tempfile
import unittest

from bedrock_port.planner import plan_addon
from tests.fixtures import build


_ROOT = "src/generated/gametest"
_MOD = "bedrock_port_gametest"
_ENTRYPOINT = "bedrockport.gametest.GeneratedGameTests"
_METADATA = f"{_ROOT}/resources/fabric.mod.json"
_SOURCE = f"{_ROOT}/java/{_ENTRYPOINT.replace('.', '/')}.java"


class GameTestGenerationTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.unpacked, self.archive = build(self.scratch.name)

    def test_both_fixtures_generate_only_planned_runtime_checks(self):
        from bedrock_port.gametest import gametest_files

        for fixture, namespace in ((self.unpacked, "claylab"), (self.archive, "pixelkiln")):
            with self.subTest(fixture=fixture.name):
                files = gametest_files(plan_addon(fixture))
                self.assertEqual(files, gametest_files(plan_addon(fixture)))
                self.assertTrue(all(isinstance(data, bytes) for data in files.values()))
                metadata = json.loads(files[_METADATA])
                self.assertEqual(metadata["id"], _MOD)
                self.assertEqual(metadata["environment"], "server")
                self.assertEqual(metadata["entrypoints"], {"main": [_ENTRYPOINT]})
                self.assertIn("bedrock_port_generated", metadata["depends"])
                source = files[_SOURCE].decode()
                instances = set()
                chip = (f'checkGlintItem(test, "{namespace}:chip", 64, false)' if namespace == "pixelkiln"
                        else f'checkItem(test, "{namespace}:chip", 64)')
                checks = [("item", "chip", chip),
                          ("block", "tile", f'checkBlock(test, "{namespace}:tile")'),
                          ("recipe_shaped", "tile_recipe", f'checkRecipe(test, "{namespace}:tile_recipe", 2, 2,')]
                if namespace == "pixelkiln":
                    checks.extend([
                        ("item", "bright", 'checkGlintItem(test, "pixelkiln:bright", 64, true)'),
                        ("recipe_shapeless", "bright_recipe",
                         'checkRecipe(test, "pixelkiln:bright_recipe", 1, 1, "pixelkiln:bright", 1, "pixelkiln:chip")'),
                    ])
                for kind, name, call in checks:
                    path = f"{kind}/{namespace}/{name}"
                    resource = f"{_ROOT}/resources/data/{_MOD}/test_instance/{path}.json"
                    instances.add(resource)
                    self.assertEqual(json.loads(files[resource]), {
                        "type": "minecraft:function", "function": f"{_MOD}:{path}",
                        "environment": "minecraft:default", "structure": "fabric-gametest-api-v1:empty",
                        "max_ticks": 20,
                    })
                    self.assertIn(f'register("{path}", test -> {call}', source)
                self.assertEqual(set(files), {_METADATA, _SOURCE, *instances})
                for expression in (
                    "BuiltInRegistries.TEST_FUNCTION", "BuiltInRegistries.ITEM.getOptional",
                    "getMaxStackSize()", "BuiltInRegistries.BLOCK.getOptional", "test.setBlock(pos, block)",
                    "test.assertBlockPresent(block, pos)", "Block.getDrops(", "drops.size(), 1",
                    "drops.getFirst().is(item)", "drops.getFirst().getCount(), 1", "CraftingInput.of(",
                    "getRecipeFor(RecipeType.CRAFTING, input, level, key)", "match.id(), key",
                    "match.value().assemble(input)", "result.is(item", "result.getCount(), expectedCount",
                ):
                    self.assertIn(expression, source)

    def test_generation_uses_actual_stack_limit_pattern_and_result(self):
        from bedrock_port.gametest import gametest_files

        def change(relative, change_definition):
            path = Path(self.unpacked, "Logic", relative)
            document = json.loads(path.read_bytes())
            change_definition(document)
            path.write_text(json.dumps(document), encoding="utf-8")

        change("items/minerals/chip.json", lambda doc: doc["minecraft:item"]["components"].update(
            {"minecraft:max_stack_size": 16}))
        change("recipes/tile.json", lambda doc: doc["minecraft:recipe_shaped"].update(
            pattern=["C T", " TC"], key={"C": {"item": "claylab:chip"}, "T": {"item": "claylab:tile"}},
            result={"item": "claylab:chip", "count": 3}))
        files = gametest_files(plan_addon(self.unpacked))
        source = files[_SOURCE].decode()
        self.assertIn('checkItem(test, "claylab:chip", 16)', source)
        self.assertIn('checkRecipe(test, "claylab:tile_recipe", 3, 2,', source)
        self.assertIn('"claylab:chip", null, "claylab:tile", null, "claylab:tile", "claylab:chip"', source)
        self.assertIn('"claylab:chip", 3,', source)
        self.assertIn('ingredient == null ? ItemStack.EMPTY', source)
