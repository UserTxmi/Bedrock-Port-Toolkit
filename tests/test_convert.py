import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

from tests.fixtures import build


GENERATED = "src/generated/main"
RESOURCES = f"{GENERATED}/resources"
JAVA = f"{GENERATED}/java/bedrockport/generated/GeneratedMod.java"
GAMETEST = "src/generated/gametest"
GAMETEST_JAVA = f"{GAMETEST}/java/bedrockport/gametest/GeneratedGameTests.java"
GAMETEST_RESOURCES = f"{GAMETEST}/resources"
INSTANCES = f"{GAMETEST_RESOURCES}/data/bedrock_port_gametest/test_instance"
LEDGER = ".bedrock-port-generated.json"


class ConvertTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.directory, self.archive = build(self.root)
        self.output = self.root / "fabric"

    def cli(self, *args):
        return subprocess.run([sys.executable, "-B", "-m", "bedrock_port", *map(str, args)],
                              text=True, encoding="utf-8", capture_output=True)

    def convert(self, source, output):
        result = self.cli("convert", source, output)
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stdout)
        report = json.loads(result.stdout)
        self.assertEqual(result.stdout, json.dumps(report, indent=2, sort_keys=True) + "\n")
        return report

    def reject(self, source, output, message):
        result = self.cli("convert", source, output)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (1, "", f"error: {message}\n"))

    def test_both_fixtures_emit_only_the_planned_content(self):
        for source, namespace, title, emitted, unsupported in (
            (self.directory, "claylab", "Clay Lab", 3, 0), (self.archive, "pixelkiln", "Pixel Kiln", 5, 2)
        ):
            with self.subTest(source=source.name):
                out = self.output / namespace
                report = self.convert(source, out)
                inventory = self.cli("inspect", source)
                self.assertEqual((inventory.returncode, inventory.stderr), (0, ""))
                expected = json.loads(inventory.stdout)
                self.assertEqual(report, {"inventory": expected,
                    "counts": {"planned": emitted, "emitted": emitted, "unsupported": unsupported},
                    "emitted": [{"type": e["type"], "id": e["id"]}
                                for e in expected["entries"] if e["status"] == "planned"]})

                def read(relative):
                    return json.loads((out / RESOURCES / relative).read_text(encoding="utf-8"))

                def key(name):
                    return f"{namespace}:{name}"

                assets, data = (f"{part}/{namespace}" for part in ("assets", "data"))
                self.assertEqual(read(f"{data}/recipe/tile_recipe.json"), {
                    "type": "minecraft:crafting_shaped", "pattern": ["CC", "CC"],
                    "key": {"C": key("chip")}, "result": {"id": key("tile"), "count": 1}})
                self.assertEqual(read(f"{data}/loot_table/blocks/tile.json"), {
                    "type": "minecraft:block", "pools": [{"rolls": 1,
                    "entries": [{"type": "minecraft:item", "name": key("tile")}],
                    "conditions": [{"condition": "minecraft:survives_explosion"}]}]})
                self.assertEqual(read(f"{assets}/lang/en_us.json"), {
                    f"item.{namespace}.chip": f"{title} Chip", f"block.{namespace}.tile": f"{title} Tile"})
                self.assertEqual(read(f"{assets}/blockstates/tile.json"),
                                 {"variants": {"": {"model": key("block/tile")}}})
                self.assertEqual(read(f"{assets}/models/block/tile.json"),
                                 {"parent": "minecraft:block/cube_all", "textures": {"all": key("block/tile")}})
                self.assertEqual(read(f"{assets}/models/item/chip.json"),
                                 {"parent": "minecraft:item/generated", "textures": {"layer0": key("item/chip")}})
                for name, kind in (("chip", "item"), ("tile", "block")):
                    self.assertEqual(read(f"{assets}/items/{name}.json"),
                                     {"model": {"type": "minecraft:model", "model": key(f"{kind}/{name}")}})
                    texture = (out / RESOURCES / assets / f"textures/{kind}/{name}.png").read_bytes()
                    if source == self.directory:
                        original = (source / "Art/Nested/textures/art" / f"{name}.png").read_bytes()
                    else:
                        with zipfile.ZipFile(source) as archive, zipfile.ZipFile(io.BytesIO(
                                archive.read("Bundles/Studio.mcpack"))) as pack:
                            original = pack.read(f"textures/art/{name}.png")
                    self.assertEqual(texture, original)
                pixel_paths = {
                    f"{INSTANCES}/item/{namespace}/bright.json",
                    f"{INSTANCES}/recipe_shapeless/{namespace}/bright_recipe.json",
                    f"{RESOURCES}/{data}/recipe/bright_recipe.json",
                    f"{RESOURCES}/{assets}/models/item/bright.json",
                    f"{RESOURCES}/{assets}/items/bright.json",
                    f"{RESOURCES}/{assets}/textures/item/bright.png",
                } if namespace == "pixelkiln" else set()
                self.assertEqual(set(snapshot(out)), {LEDGER, "settings.gradle", "build.gradle", JAVA,
                    GAMETEST_JAVA, f"{GAMETEST_RESOURCES}/fabric.mod.json",
                    f"{INSTANCES}/item/{namespace}/chip.json", f"{INSTANCES}/block/{namespace}/tile.json",
                    f"{INSTANCES}/recipe_shaped/{namespace}/tile_recipe.json",
                    f"{RESOURCES}/fabric.mod.json", *(f"{RESOURCES}/{resource}" for resource in (
                        f"{data}/recipe/tile_recipe.json", f"{data}/loot_table/blocks/tile.json",
                        f"{assets}/lang/en_us.json", f"{assets}/blockstates/tile.json",
                        f"{assets}/models/block/tile.json", f"{assets}/models/item/chip.json",
                        f"{assets}/items/chip.json", f"{assets}/items/tile.json",
                        f"{assets}/textures/item/chip.png", f"{assets}/textures/block/tile.png"))} | pixel_paths)
                java = (out / JAVA).read_text(encoding="utf-8")
                self.assertIn(f'registerItem("{namespace}", "chip", 64);', java)
                self.assertIn(f'registerBlock("{namespace}", "tile");', java)
                self.assertIn("new BlockItem(block,", java)
                self.assertIn("item.registerBlocks(Item.BY_BLOCK, item);", java)
                self.assertEqual(read("fabric.mod.json")["entrypoints"]["main"],
                                 ["bedrockport.generated.GeneratedMod"])

    def test_build_configures_separate_server_gametests(self):
        self.convert(self.directory, self.output)
        gradle = (self.output / "build.gradle").read_text(encoding="utf-8")
        self.assertIn("""fabricApi.configureTests {
    createSourceSet = true
    modId = 'bedrock_port_gametest'
    enableClientGameTests = false
}""", gradle)
        self.assertIn("""sourceSets.main {
    java.srcDir 'src/generated/main/java'
    resources.srcDir 'src/generated/main/resources'
}""", gradle)
        self.assertIn("""    gametest {
        java.setSrcDirs(['src/generated/gametest/java'])
        resources.setSrcDirs(['src/generated/gametest/resources'])
    }""", gradle)
        self.assertIn("bedrock_port_generated { sourceSet sourceSets.main }", gradle)
        self.assertIn("    runs {\n        gameTest {", gradle)
        self.assertIn("systemProperties.put('fabric-api.gametest.filter', 'bedrock_port_gametest:*')", gradle)
        self.assertIn("systemProperties.put('fabric-api.gametest.report-file',\n"
                      "                    layout.buildDirectory.file('test-results/gameTest/results.xml')"
                      ".map { it.asFile.absolutePath })", gradle)
        self.assertIn("exclude group: 'net.fabricmc.fabric-api', module: 'fabric-client-gametest-api-v1'", gradle)
        self.assertIn("exclude group: 'net.fabricmc.fabric-api', module: 'fabric-gametest-api-v1'", gradle)
        self.assertIn("gametestRuntimeOnly fabricApi.module('fabric-gametest-api-v1', fabricApiVersion)", gradle)

    def test_regeneration_is_deterministic_and_removes_only_stale_owned_files(self):
        report = self.convert(self.directory, self.output)
        manual = [self.output / "src/main/java/example/Custom.java",
                  self.output / "src/main/resources/custom.txt", self.output / "notes.txt"]
        for path in manual:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"manual\n")
        original = snapshot(self.output)
        self.assertEqual(self.convert(self.directory, self.output), report)
        self.assertEqual(snapshot(self.output), original)

        (self.directory / "Logic/blocks/tile.json").unlink()
        report = self.convert(self.directory, self.output)
        self.assertEqual(report["counts"], {"planned": 1, "emitted": 1, "unsupported": 1})
        after = snapshot(self.output)
        self.assertNotIn(f"{RESOURCES}/assets/claylab/textures/block/tile.png", after)
        self.assertNotIn(f"{RESOURCES}/data/claylab/recipe/tile_recipe.json", after)
        self.assertNotIn(f"{INSTANCES}/block/claylab/tile.json", after)
        self.assertNotIn(f"{INSTANCES}/recipe_shaped/claylab/tile_recipe.json", after)
        self.assertIn(f"{INSTANCES}/item/claylab/chip.json", after)
        self.assertNotIn(b"claylab:tile", after[GAMETEST_JAVA])
        for path in manual:
            self.assertEqual(path.read_bytes(), b"manual\n")

    def test_rejects_unowned_and_edited_generated_files_without_changes(self):
        self.output.mkdir()
        conflict = self.output / "settings.gradle"
        conflict.write_bytes(b"mine\n")
        original = snapshot(self.output)
        self.reject(self.directory, self.output, "unowned output file: 'settings.gradle'")
        self.assertEqual(snapshot(self.output), original)
        conflict.unlink()
        self.convert(self.directory, self.output)
        conflict.write_bytes(conflict.read_bytes() + b"// edit\n")
        original = snapshot(self.output)
        self.reject(self.directory, self.output, "generated file changed: 'settings.gradle'")
        self.assertEqual(snapshot(self.output), original)

    def test_rejects_unsafe_manifest_and_unowned_generated_resources(self):
        self.convert(self.directory, self.output)
        for root in (RESOURCES, f"{GAMETEST}/java", GAMETEST_RESOURCES):
            with self.subTest(root=root):
                relative = f"{root}/unexpected.txt"
                unowned = self.output / relative
                unowned.parent.mkdir(parents=True, exist_ok=True)
                unowned.write_bytes(b"not managed\n")
                original = snapshot(self.output)
                self.reject(self.directory, self.output, f"unowned output file: '{relative}'")
                self.assertEqual(snapshot(self.output), original)
                unowned.unlink()
        ledger = self.output / LEDGER
        original_manifest = json.loads(ledger.read_bytes())
        manual = self.output / "src/main/resources/custom.txt"
        manual.write_bytes(b"manual\n")
        for path in ("../escape", "src/main/resources/custom.txt"):
            with self.subTest(path=path):
                manifest = {**original_manifest, "files": {**original_manifest["files"], path: "0" * 64}}
                ledger.write_text(json.dumps(manifest), encoding="utf-8")
                original = snapshot(self.output)
                self.reject(self.directory, self.output, "invalid generated ownership manifest")
                self.assertEqual(snapshot(self.output), original)

    def test_rejects_links_at_output_ancestors_and_owned_files(self):
        target = self.root / "target"
        target.mkdir()
        sentinel = target / "keep.txt"
        sentinel.write_bytes(b"untouched\n")
        try:
            self.output.symlink_to(target, target_is_directory=True)
        except (OSError, NotImplementedError) as exc:
            if sys.platform != "win32":
                self.skipTest(f"cannot create symlinks: {exc}")
            import _winapi
            _winapi.CreateJunction(str(target), str(self.output))
            remove_link = self.output.rmdir
        else:
            remove_link = self.output.unlink
        self.reject(self.directory, self.output / "nested", f"unsafe output path: {str(self.output)!r}")
        self.assertEqual(snapshot(target), {"keep.txt": b"untouched\n"})
        remove_link()
        self.convert(self.directory, self.output)
        conflict = self.output / "build.gradle"
        conflict.unlink()
        try:
            conflict.symlink_to(sentinel)
        except (OSError, NotImplementedError):
            conflict.hardlink_to(sentinel)
        linked = conflict.lstat()
        original = snapshot(self.output)
        self.reject(self.directory, self.output, "unsafe output path: 'build.gradle'")
        still_linked = conflict.lstat()
        self.assertEqual((still_linked.st_ino, still_linked.st_mode, still_linked.st_nlink),
                         (linked.st_ino, linked.st_mode, linked.st_nlink))
        self.assertEqual(snapshot(self.output), original)
        self.assertEqual(snapshot(target), {"keep.txt": b"untouched\n"})

    def test_invalid_inputs_and_nested_output_do_not_write(self):
        empty = self.root / "empty"
        empty.mkdir()
        self.reject(empty, self.output, "no manifest.json found")
        self.assertFalse(self.output.exists())
        before = snapshot(self.directory)
        self.reject(self.directory, self.directory / "output", "input and output must not overlap")
        self.assertEqual(snapshot(self.directory), before)


def snapshot(root):
    return {path.relative_to(root).as_posix(): path.read_bytes()
            for path in root.rglob("*") if not path.is_symlink() and path.is_file()}
