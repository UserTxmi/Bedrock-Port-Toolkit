import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from bedrock_port.planner import plan_addon
from tests.advanced_fixture import build
from tests.fixtures import _pack


class FamilyPlanTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.source = build(self.root)
        self.logic = self.source / "Logic"

    def write(self, path, document):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(document), encoding="utf-8")

    def change(self, path, edit):
        document = json.loads(path.read_bytes())
        edit(document)
        self.write(path, document)

    def cli(self, command, *args):
        result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", command,
                                 str(self.source), *map(str, args)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        report = json.loads(result.stdout)
        self.assertEqual(result.stdout, json.dumps(report, indent=2, sort_keys=True) + "\n")
        return report

    def entries(self, report):
        return {entry["id"]: entry for entry in report["entries"]}

    def assert_rejected(self, entries, name, compatibility, reason):
        entry = entries[f"enamelworks:{name}"]
        self.assertEqual((entry["status"], entry["compatibility"], entry["reason"]),
                         ("unsupported", compatibility, reason))
        self.assertNotIn("data", entry)

    def test_cli_compatibility_and_internal_emitter_handoff(self):
        report = self.cli("inspect")
        entries = self.entries(report)
        partial_equipment = {
            "stylus": ["Java durability capacity is emitted, but Bedrock wear hooks require manual implementation."],
            "visor": ["Java equipment slot is emitted, but Bedrock worn visuals require manual implementation."],
        }
        for name, limitations in partial_equipment.items():
            with self.subTest(item=name):
                row = entries[f"enamelworks:{name}"]
                self.assertEqual((row["status"], row["compatibility"], row.get("limitations")),
                                 ("planned", "manual", limitations))
        self.assertEqual(len(report["entries"]), 10)
        self.assertEqual(report["compatibility_totals"], {"automatic": 6, "manual": 3, "unsupported": 1})
        automatic = {"chip", "spindle", "tile", "tile_recipe", "press_tile", "fire_tile"}
        self.assertEqual({entry["id"] for entry in entries.values()
                          if (entry["status"], entry["compatibility"]) == ("planned", "automatic")},
                         {f"enamelworks:{name}" for name in automatic})
        self.assert_rejected(entries, "step_sample", "manual",
                             "stair traits do not establish native corner, geometry, collision or waterlogging behavior")
        self.assert_rejected(entries, "display_marker", "unsupported", "unsupported definition type: minecraft:entity")
        self.assertEqual(entries["enamelworks:stylus"]["data"], {
            "menu_category": None, "stack_size": 1, "names": {"en_US": "Enamel Works Stylus"},
            "texture": "textures/art/stylus.png"})
        self.assertEqual(entries["enamelworks:spindle"]["data"], {
            "menu_category": None, "names": {"en_US": "Enamel Works Spindle"}, "texture": "textures/art/tile.png"})
        self.assertEqual(entries["enamelworks:tile_recipe"]["data"], {
            "pattern": ["CC", "CC"], "key": {"C": "enamelworks:chip"}, "result": "enamelworks:tile", "count": 1})
        for entry in entries.values():
            for field in ("equipment", "block_plan", "textures", "recipe_json", "loot_json"):
                self.assertNotIn(field, entry)
                self.assertNotIn(field, entry.get("data", {}))

        plan = {entry.id.split(":")[1]: entry for entry in plan_addon(self.source).planned}
        stylus = plan["stylus"].equipment
        self.assertEqual((stylus.stack_size, stylus.durability, stylus.damage_bonus, stylus.handheld), (1, 83, 5, True))
        self.assertEqual(plan["visor"].equipment.slot, "HEAD")
        self.assertIsNone(plan["chip"].equipment)
        pillar = plan["spindle"]
        self.assertEqual((pillar.block_plan.family, pillar.block_plan.texture_keys),
                         ("pillar", ("tile_surface", "spindle_end")))
        art = self.source / "Art/textures/art"
        self.assertEqual(pillar.textures, {"tile_surface": (art / "tile.png").read_bytes(),
                                           "spindle_end": (art / "spindle_end.png").read_bytes()})
        self.assertEqual(pillar.texture_bytes, pillar.textures["tile_surface"])
        self.assertEqual(plan["press_tile"].recipe_json, {"type": "minecraft:crafting_shapeless",
                         "ingredients": ["enamelworks:chip", "enamelworks:chip"],
                         "result": {"id": "enamelworks:tile", "count": 2}})
        self.assertEqual(plan["fire_tile"].recipe_json, {"type": "minecraft:smelting", "ingredient": "enamelworks:chip",
                         "result": {"id": "enamelworks:tile", "count": 1}, "experience": 0.0, "cookingtime": 200})
        self.assertEqual(plan["tile"].loot_json, {"type": "minecraft:block", "pools": [{"rolls": 1, "entries": [{
            "type": "minecraft:item", "name": "enamelworks:chip",
            "modifier": {"type": "minecraft:set_count", "count": 3}}]}]})

        output = self.root / "fabric"
        conversion = self.cli("convert", output)
        self.assertEqual(conversion["inventory"], report)
        self.assertEqual(conversion["counts"], {"planned": 8, "emitted": 8, "unsupported": 2})
        emitted = {entry["id"]: entry for entry in conversion["emitted"]}
        self.assertEqual(set(emitted), {f"enamelworks:{name}" for name in automatic | partial_equipment.keys()})
        for name, limitations in partial_equipment.items():
            identifier = f"enamelworks:{name}"
            self.assertEqual(emitted[identifier], {"id": identifier, "type": "item", "limitations": limitations})
        java = (output / "src/generated/main/java/bedrockport/generated/GeneratedMod.java").read_text(encoding="utf-8")
        self.assertIn(".setId(key).durability(83)", java)
        self.assertIn("new AttributeModifier(Item.BASE_ATTACK_DAMAGE_ID, 5", java)
        self.assertIn(".setId(key).stacksTo(1).equippable(EquipmentSlot.HEAD)", java)

    def test_table_and_item_references_require_pack_visibility(self):
        other = self.source / "Other"
        pack, _ = _pack("elsewhere", "Other", 500, extra=False)
        manifest = pack["manifest.json"]
        manifest.pop("dependencies")
        self.write(other / "manifest.json", manifest)
        relative = "loot_tables/blocks/tile.json"
        table = self.logic / relative
        table_doc = json.loads(table.read_bytes())
        table_doc["pools"][0]["entries"][0] = {"type": "item", "name": "enamelworks:tile"}
        replacement = other / relative
        replacement.parent.mkdir(parents=True)
        table.rename(replacement)
        self.write(replacement, table_doc)
        self.assert_rejected(self.entries(self.cli("inspect")), "tile", "unsupported", f"unresolved loot table: {relative}")
        self.change(self.logic / "manifest.json", lambda doc: doc["dependencies"].append({
            "uuid": manifest["header"]["uuid"], "version": manifest["header"]["version"]}))
        report = self.cli("inspect")
        self.assertEqual(report["compatibility_totals"], {"automatic": 6, "manual": 3, "unsupported": 1})
        self.assertEqual(self.entries(report)["enamelworks:tile"]["status"], "planned")
        self.assertFalse(any(entry["source"].endswith(relative) for entry in report["entries"]))
        self.write(table, table_doc)
        entries = self.entries(self.cli("inspect"))
        self.assert_rejected(entries, "tile", "unsupported", f"ambiguous loot table: {relative}")
        self.assert_rejected(entries, "fire_tile", "unsupported", "unresolved item: enamelworks:tile")

        manifest["dependencies"] = json.loads((self.logic / "manifest.json").read_bytes())["dependencies"][:1]
        self.write(other / "manifest.json", manifest)
        self.write(other / "items/chip.json", pack["items/minerals/chip.json"])
        self.change(self.logic / "recipes/fire_tile.json", lambda doc: doc["minecraft:recipe_furnace"].update(
            input="elsewhere:chip", output="enamelworks:chip"))
        self.assertEqual(self.entries(self.cli("inspect"))["enamelworks:fire_tile"]["status"], "planned")
        self.change(self.logic / "manifest.json", lambda doc: doc["dependencies"].pop())
        self.assert_rejected(self.entries(self.cli("inspect")), "fire_tile", "unsupported", "unresolved item: elsewhere:chip")

    def test_advanced_assets_and_references_fail_closed(self):
        self.change(self.logic / "items/visor.json", lambda doc: doc["minecraft:item"]["components"].update({
            "minecraft:wearable": {"slot": "slot.armor.head", "protection": 2}}))
        self.change(self.source / "Art/textures/terrain_texture.json", lambda doc: doc["texture_data"].pop("spindle_end"))
        self.change(self.logic / "recipes/press_tile.json", lambda doc: doc["minecraft:recipe_shapeless"].update(
            result={"item": "enamelworks:stylus", "count": 2}))
        self.change(self.logic / "recipes/fire_tile.json", lambda doc: doc["minecraft:recipe_furnace"].update(
            input="minecraft:not_a_real_item"))
        loot = self.logic / "loot_tables/blocks/tile.json"
        self.change(loot, lambda doc: doc["pools"][0]["entries"][0].update(name="enamelworks:spindle"))
        entries = self.entries(self.cli("inspect"))
        self.assert_rejected(entries, "visor", "manual",
                             "minecraft:wearable.protection: Java armor does not use Bedrock's damage reduction formula")
        self.assert_rejected(entries, "spindle", "unsupported", "unresolved texture key: spindle_end")
        self.assert_rejected(entries, "tile", "unsupported", "unresolved item: enamelworks:spindle")
        self.assert_rejected(entries, "tile_recipe", "unsupported", "unresolved recipe item: enamelworks:tile")
        self.assert_rejected(entries, "press_tile", "unsupported",
                             "result count must be an integer from 1 to the target stack limit")
        self.assert_rejected(entries, "fire_tile", "unsupported", "unresolved item: minecraft:not_a_real_item")
        self.assertEqual(entries["enamelworks:chip"]["status"], "planned")
        self.assertEqual(entries["enamelworks:stylus"]["status"], "planned")

    def test_loot_paths_cannot_define_items_and_invalid_drops_propagate(self):
        relative = "loot_tables/blocks/invalid.json"
        chip = json.loads((self.logic / "items/minerals/chip.json").read_bytes())
        self.write(self.logic / relative, chip)
        self.change(self.logic / "blocks/tile.json", lambda doc: doc["minecraft:block"]["components"].update({
            "minecraft:loot": relative}))
        self.change(self.logic / "blocks/spindle.json", lambda doc: doc["minecraft:block"]["components"].update({
            "minecraft:loot": "loot_tables/blocks/tile.json"}))
        self.change(self.logic / "loot_tables/blocks/tile.json", lambda doc: doc["pools"][0]["entries"][0].update(
            name="enamelworks:tile"))
        snapshot = {path: path.read_bytes() for path in self.source.rglob("*") if path.is_file()}
        report = self.cli("inspect")
        self.assertEqual({path: path.read_bytes() for path in self.source.rglob("*") if path.is_file()}, snapshot)
        entries = self.entries(report)
        self.assertEqual(entries["enamelworks:chip"]["status"], "planned")
        self.assert_rejected(entries, "tile", "unsupported", "unsupported loot table fields: format_version, minecraft:item")
        self.assert_rejected(entries, "spindle", "unsupported", "unresolved item: enamelworks:tile")
        self.assert_rejected(entries, "tile_recipe", "unsupported", "unresolved recipe item: enamelworks:tile")
        self.assertEqual(report["compatibility_totals"], {"automatic": 1, "manual": 3, "unsupported": 6})
