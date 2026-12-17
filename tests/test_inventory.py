import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

from tests.fixtures import build


class InspectTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name)
        self.directory, self.archive = build(self.root)

    def cli(self, *args):
        return subprocess.run([sys.executable, "-B", "-m", "bedrock_port", *map(str, args)],
                              text=True, encoding="utf-8", capture_output=True)

    def inspect(self, path):
        result = self.cli("inspect", path)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        report = json.loads(result.stdout)
        self.assertEqual(result.stdout, json.dumps(report, indent=2, sort_keys=True) + "\n")
        return report

    def change(self, relative, edit):
        path = self.directory / relative
        original = path.read_text(encoding="utf-8")
        value = json.loads(original)
        edit(value)
        path.write_text(json.dumps(value), encoding="utf-8")
        return path, original

    def test_both_manifest_layouts_have_the_same_supported_rules(self):
        second = self.root / "second"
        built = subprocess.run([sys.executable, "-B", "-m", "tests.fixtures", str(second)],
                               text=True, encoding="utf-8", capture_output=True)
        self.assertEqual((built.returncode, built.stdout, built.stderr), (0, "", ""))
        for path in (*self.directory.rglob("*"), self.archive):
            if path.is_file():
                self.assertEqual(path.read_bytes(), (second / path.relative_to(self.root)).read_bytes())
        for path, namespace, label, sources in (
            (self.directory, "claylab", "Clay Lab", ["Logic", "Art/Nested"]),
            (self.archive, "pixelkiln", "Pixel Kiln", ["Bundles/Gameplay.mcpack!", "Bundles/Studio.mcpack!"]),
        ):
            with self.subTest(path=path.name):
                report = self.inspect(path)
                self.assertEqual(report, self.inspect(path))
                pixel = namespace == "pixelkiln"
                self.assertEqual(report["compatibility_totals"], {
                    "automatic": 5 if pixel else 3, "manual": 0, "unsupported": 2 if pixel else 0})
                bp, rp = sorted(report["packs"], key=lambda pack: pack["type"])
                self.assertEqual([bp["source"], rp["source"]], sources)
                self.assertEqual([bp["name"], rp["name"]], [label + " data", label + " resources"])
                self.assertEqual(bp["dependencies"], [rp["uuid"]])
                self.assertEqual(rp["dependencies"], [])
                planned = {entry["id"]: entry for entry in report["entries"] if entry["status"] == "planned"}
                chip, tile, recipe = (f"{namespace}:{name}" for name in ("chip", "tile", "tile_recipe"))
                extra = {"pixelkiln:bright", "pixelkiln:bright_recipe"} if pixel else set()
                self.assertEqual(set(planned), {chip, tile, recipe} | extra)
                if pixel:
                    self.assertEqual(planned["pixelkiln:bright"]["data"], {
                        "glint": True, "names": {}, "stack_size": 64, "menu_category": None,
                        "texture": "textures/art/chip.png"})
                    self.assertEqual(planned["pixelkiln:bright_recipe"]["type"], "recipe_shapeless")
                self.assertEqual(planned[chip]["data"], {"names": {"en_US": label + " Chip"},
                                                         "stack_size": 64, "menu_category": "items",
                                                         "texture": "textures/art/chip.png"})
                self.assertEqual(planned[tile]["data"], {"names": {"en_US": label + " Tile"},
                                                         "menu_category": None,
                                                         "texture": "textures/art/tile.png"})
                self.assertEqual(planned[recipe]["data"], {"count": 1, "key": {"C": chip},
                                                           "pattern": ["CC", "CC"], "result": tile})
                rejected = {entry["id"]: entry["reason"] for entry in report["entries"]
                            if entry["status"] == "unsupported"}
                self.assertEqual(rejected, {} if namespace == "claylab" else {
                    "pixelkiln:marked": "unsupported components: tag:marked",
                    "pixelkiln:marked_recipe": "unresolved recipe item: pixelkiln:marked",
                })

    def test_rejects_unsafe_archive_paths_and_members(self):
        cases = ["../outside.json", "C:/manifest.json", "folder\\manifest.json", "folder/NUL.txt"]
        for member in cases:
            with self.subTest(member=member):
                archive = self.root / "unsafe.mcaddon"
                # zipfile normalizes backslashes when writing on Windows.
                with zipfile.ZipFile(archive, "w") as output:
                    output.writestr(member.replace("\\", "/"), "{}")
                if "\\" in member:
                    archive.write_bytes(archive.read_bytes().replace(member.replace("\\", "/").encode(),
                                                                      member.encode()))
                original = archive.read_bytes()
                result = self.cli("inspect", archive)
                self.assertEqual(archive.read_bytes(), original)
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (1, "", f"error: unsafe path: {member!r}\n"))
                self.assertFalse((self.root / "outside.json").exists())

    def test_rejects_archive_member_over_limit(self):
        archive = self.root / "large.mcaddon"
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as output:
            output.writestr("oversized.json", b"x" * (16 * 1024 * 1024 + 1))
        result = self.cli("inspect", archive)
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (1, "", "error: input member exceeds 16 MiB: 'oversized.json'\n"))

    def test_rejects_total_decoded_bytes_across_nested_packs(self):
        outer = self.root / "large.mcaddon"
        payload = b"x" * (16 * 1024 * 1024)
        with zipfile.ZipFile(outer, "w") as output:
            with zipfile.ZipFile(self.archive) as source:
                for name in source.namelist():
                    inner = self.root / Path(name).name
                    inner.write_bytes(source.read(name))
                    with zipfile.ZipFile(inner, "a", compression=zipfile.ZIP_DEFLATED) as pack:
                        for index in range(4):
                            pack.writestr(f"assets/{index}.bin", payload)
                    output.write(inner, name)
        original = outer.read_bytes()
        result = self.cli("inspect", outer)
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (1, "", "error: input exceeds 128 MiB total\n"))
        self.assertEqual(outer.read_bytes(), original)

    def test_convert_still_uses_small_addon_inspection(self):
        output = self.root / "fabric"
        result = self.cli("convert", self.directory, output)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        report = json.loads(result.stdout)
        self.assertEqual(result.stdout, json.dumps(report, indent=2, sort_keys=True) + "\n")
        self.assertEqual(report["inventory"], self.inspect(self.directory))
        self.assertEqual(report["counts"], {"emitted": 3, "planned": 3, "unsupported": 0})
        self.assertTrue((output / "build.gradle").is_file())

    def test_worldgen_inventory_leaves_existing_registrations_unchanged(self):
        baseline = self.inspect(self.directory)
        path = self.directory / "Logic/features/nested/vein.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"format_version": "1.13.0", "minecraft:ore_feature": {
            # A configured feature is a separate Java registry from blocks and items.
            "description": {"identifier": "claylab:tile"}, "count": 8,
            "replace_rules": [{"places_block": "claylab:tile", "may_replace": ["minecraft:stone"]}],
        }}), encoding="utf-8")
        report = self.inspect(self.directory)
        self.assertEqual(report["packs"], baseline["packs"])
        self.assertEqual([row for row in report["entries"] if row["type"] != "world_feature"], baseline["entries"])
        self.assertEqual(report["compatibility_totals"], {"automatic": 3, "manual": 1, "unsupported": 0})

    def test_pack_dependency_version_is_required(self):
        self.change("Logic/manifest.json", lambda value: value["dependencies"][0].update(version=[2, 0, 0]))
        report = self.inspect(self.directory)
        self.assertEqual({entry["status"] for entry in report["entries"]}, {"unsupported"})
        self.assertEqual({entry["reason"] for entry in report["entries"]}, {
            "unresolved pack dependency: 00000000-0000-4000-8000-000000000102 @ 2.0.0"})
        self.assertFalse(any("data" in entry for entry in report["entries"]))

    def test_invalid_entries_do_not_invalidate_unrelated_plans(self):
        cases = [
            ("Logic/items/minerals/chip.json", lambda value: value["minecraft:item"]["components"].update(
                {"minecraft:max_stack_size": True}), "claylab:chip", "max stack size must be an integer from 1 to 64"),
            ("Logic/blocks/tile.json", lambda value: value["minecraft:block"]["components"].update(
                {"minecraft:geometry": "claylab:custom"}), "claylab:tile", "only full-block geometry is supported"),
            ("Art/Nested/textures/item_texture.json", lambda value: value["texture_data"]["chip_icon"].update(
                textures="textures/../missing"), "claylab:chip", "unsafe path: 'textures/../missing'"),
            ("Art/Nested/textures/terrain_texture.json", lambda value: value["texture_data"]["tile_surface"].update(
                textures="textures/art/missing"), "claylab:tile", "missing texture: textures/art/missing.png"),
            ("Logic/recipes/tile.json", lambda value: value["minecraft:recipe_shaped"].update(pattern=["CCCC"]),
             "claylab:tile_recipe", "recipe pattern must be a nonempty rectangle up to 3x3"),
            ("Logic/recipes/tile.json", lambda value: value["minecraft:recipe_shaped"]["result"].update(count=65),
             "claylab:tile_recipe", "recipe count must be an integer from 1 to the result stack limit"),
        ]
        for relative, edit, target, reason in cases:
            with self.subTest(target=target, reason=reason):
                changed, old = self.change(relative, edit)
                try:
                    entries = {entry["id"]: entry for entry in self.inspect(self.directory)["entries"]}
                    self.assertEqual(set(entries), {"claylab:chip", "claylab:tile", "claylab:tile_recipe"})
                    self.assertEqual(entries[target]["status"], "unsupported")
                    self.assertEqual(entries[target]["reason"], reason)
                    self.assertNotIn("data", entries[target])
                    other = "claylab:tile" if target == "claylab:chip" else "claylab:chip"
                    self.assertEqual(entries[other]["status"], "planned")
                finally:
                    changed.write_text(old, encoding="utf-8")

    def test_inventories_unsupported_resource_definition(self):
        path = self.directory / "Art/Nested/entity/creature.json"
        path.parent.mkdir()
        path.write_text(json.dumps({"format_version": "1.10.0", "minecraft:client_entity": {
            "description": {"identifier": "claylab:creature"}}}), encoding="utf-8")
        entries = {entry["id"]: entry for entry in self.inspect(self.directory)["entries"]}
        self.assertEqual(entries["claylab:creature"], {
            "id": "claylab:creature", "type": "client_entity", "source": "Art/Nested/entity/creature.json",
            "pack_uuid": "00000000-0000-4000-8000-000000000102", "status": "unsupported",
            "compatibility": "unsupported", "reason": "unsupported definition type: minecraft:client_entity",
        })
        self.assertEqual({id_ for id_, entry in entries.items() if entry["status"] == "planned"},
                         {"claylab:chip", "claylab:tile", "claylab:tile_recipe"})

    def test_duplicate_locale_name_fails_closed(self):
        path = self.directory / "Art/Nested/texts/en_US.lang"
        path.write_text(path.read_text(encoding="utf-8") + "item.claylab:chip=Unexpected\n", encoding="utf-8")
        entries = {entry["id"]: entry for entry in self.inspect(self.directory)["entries"]}
        self.assertEqual((entries["claylab:chip"]["status"], entries["claylab:chip"]["reason"]),
                         ("unsupported", "duplicate locale key en_US: item.claylab:chip"))
        self.assertNotIn("data", entries["claylab:chip"])
