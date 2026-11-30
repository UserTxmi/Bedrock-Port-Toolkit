"""CLI regressions for bounded menu metadata and crafting version support."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tests.advanced_fixture import build
from tests.fixtures import _bytes
from tests.structure_fixture import encode_structure


DATA = "src/generated/main/resources/data/enamelworks"
MENU_LOSS = "Emission does not preserve description.menu_category (creative menu category, group, or visibility)."


def snapshot(root):
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*") if path.is_file()}


class MenuRecipeCompatTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.source = build(self.root)
        self.output = self.root / "fabric"

    def write(self, relative, document):
        path = self.source / "Logic" / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(_bytes(document))

    def read(self, relative):
        return json.loads((self.source / "Logic" / relative).read_bytes())

    def menu(self, relative, kind, **menu):
        document = self.read(relative)
        document[f"minecraft:{kind}"]["description"]["menu_category"] = menu
        self.write(relative, document)

    def cli(self, command, *args):
        before = snapshot(self.source)
        result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", command,
                                 str(self.source), *map(str, args)],
                                capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(snapshot(self.source), before)
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stdout)
        report = json.loads(result.stdout)
        self.assertEqual(result.stdout, json.dumps(report, indent=2, sort_keys=True) + "\n")
        return report

    def convert(self):
        report = self.cli("convert", self.output)
        self.assertEqual(report["inventory"], self.cli("inspect"))
        return report

    def entries(self, report):
        return {entry["id"]: entry for entry in report["inventory"]["entries"]}

    def test_menu_fields_preserve_emission_but_mark_ui_fidelity_manual(self):
        self.write("structures/enamelworks/tile_sample.mcstructure", encode_structure(
            (1, 1, 1), [("enamelworks:tile", {})], {(0, 0, 0): 0}))
        self.write("features/vein.json", {"format_version": "1.13.0", "minecraft:ore_feature": {
            "description": {"identifier": "enamelworks:vein"}, "count": 8,
            "replace_rules": [{"places_block": "enamelworks:tile", "may_replace": ["minecraft:stone"]}],
        }})
        baseline = self.convert()
        before = snapshot(self.output)
        baseline_entries = self.entries(baseline)
        cases = (
            ("blocks/tile.json", "block", "tile", "construction",
             {"group": "itemGroup.name.decorativeStone", "is_hidden_in_commands": True}),
            ("blocks/spindle.json", "block", "spindle", "construction", {"is_hidden_in_commands": False}),
            ("items/minerals/chip.json", "item", "chip", "items", {"group": "itemGroup.name.misc"}),
            ("items/stylus.json", "item", "stylus", "equipment", {"is_hidden_in_commands": True}),
        )
        for path, kind, _, category, fields in cases:
            self.menu(path, kind, category=category, **fields)

        report = self.convert()
        self.assertEqual(report["counts"], baseline["counts"])
        self.assertEqual(report["emitted"], baseline["emitted"])
        self.assertEqual(snapshot(self.output), before)
        self.assertIn(f"{DATA}/structure/tile_sample.nbt", before)
        self.assertIn(f"{DATA}/worldgen/feature/vein.json", before)
        self.assertEqual(report["inventory"]["compatibility_totals"],
                         {"automatic": 4, "manual": 7, "unsupported": 1})
        entries = self.entries(report)
        for _, _, name, category, fields in cases:
            with self.subTest(name=name):
                identifier = f"enamelworks:{name}"
                old = baseline_entries.pop(identifier)
                current = entries.pop(identifier)
                metadata = {"menu_group": fields["group"]} if "group" in fields else {}
                if "is_hidden_in_commands" in fields:
                    metadata["menu_is_hidden_in_commands"] = fields["is_hidden_in_commands"]
                limitations = [text for text in old.get("limitations", []) if text != MENU_LOSS]
                self.assertEqual(current, {**old, "compatibility": "manual", "status": "planned",
                                           "data": {**old["data"], "menu_category": category, **metadata},
                                           "limitations": [*limitations, MENU_LOSS]})
        self.assertEqual(entries, baseline_entries)

    def test_menu_validation_still_excludes_bad_entities(self):
        baseline = self.convert()
        before = snapshot(self.output)
        cases = (
            ("block", "bad_group", {"category": "construction", "group": False}, "menu category group must be a string"),
            ("item", "bad_visibility", {"category": "items", "is_hidden_in_commands": 1},
             "menu category is_hidden_in_commands must be a boolean"),
            ("item", "unknown_field", {"category": "items", "unknown": True}, "unsupported menu category fields: unknown"),
            ("block", "bad_category", {"category": "invalid", "group": "group"}, "unsupported menu category"),
        )
        for kind, name, menu, _ in cases:
            path = "blocks/tile.json" if kind == "block" else "items/minerals/chip.json"
            document = self.read(path)
            body = document[f"minecraft:{kind}"]
            body["description"] = {"identifier": f"enamelworks:{name}", "menu_category": menu}
            body["components"].pop("minecraft:loot", None)
            self.write(f"{kind}s/{name}.json", document)
        self.assert_rejections(baseline, before, {name: reason for _, name, _, reason in cases})

    def test_short_crafting_version_preserves_both_legacy_recipe_outputs(self):
        baseline = self.convert()
        before = snapshot(self.output)
        self.assertEqual(json.loads(before[f"{DATA}/recipe/tile_recipe.json"]), {
            "type": "minecraft:crafting_shaped", "pattern": ["CC", "CC"],
            "key": {"C": "enamelworks:chip"}, "result": {"id": "enamelworks:tile", "count": 1},
        })
        self.assertEqual(json.loads(before[f"{DATA}/recipe/press_tile.json"]), {
            "type": "minecraft:crafting_shapeless", "ingredients": ["enamelworks:chip"] * 2,
            "result": {"id": "enamelworks:tile", "count": 2},
        })
        for name in ("tile", "press_tile"):
            path = f"recipes/{name}.json"
            self.write(path, {**self.read(path), "format_version": "1.12"})
        self.assertEqual(self.convert(), baseline)
        self.assertEqual(snapshot(self.output), before)

    def test_recipe_version_scope_and_body_validation(self):
        baseline = self.convert()
        before = snapshot(self.output)
        bad_version = "unsupported definition format_version"
        cases = (
            ("recipe_shaped", "recipes/tile.json", "malformed_shaped", "1.12.", {}, bad_version),
            ("recipe_shapeless", "recipes/press_tile.json", "numeric_version", 1.12, {}, bad_version),
            ("recipe_shapeless", "recipes/press_tile.json", "other_short_version", "1.20", {}, bad_version),
            ("recipe_furnace", "recipes/fire_tile.json", "short_furnace", "1.12", {}, bad_version),
            ("block", "blocks/tile.json", "short_block", "1.12", {}, bad_version),
            ("item", "items/minerals/chip.json", "short_item", "1.12", {}, bad_version),
            ("recipe_shaped", "recipes/tile.json", "missing_ingredient", "1.12",
             {"key": {"C": {"item": "enamelworks:missing"}}}, "unresolved recipe item: enamelworks:missing"),
            ("recipe_shapeless", "recipes/press_tile.json", "bad_count", "1.12",
             {"result": {"item": "enamelworks:tile", "count": 65}},
             "result count must be an integer from 1 to the target stack limit"),
        )
        for kind, path, name, version, fields, _ in cases:
            document = self.read(path)
            document["format_version"] = version
            body = document[f"minecraft:{kind}"]
            body["description"]["identifier"] = f"enamelworks:{name}"
            body.update(fields)
            self.write(f"{path.split('/')[0]}/{name}.json", document)
        self.assert_rejections(baseline, before, {name: reason for _, _, name, _, _, reason in cases})

    def assert_rejections(self, baseline, before, reasons):
        report = self.convert()
        self.assertEqual(report["emitted"], baseline["emitted"])
        self.assertEqual(snapshot(self.output), before)
        self.assertEqual(report["counts"], {**baseline["counts"],
                                            "unsupported": baseline["counts"]["unsupported"] + len(reasons)})
        totals = baseline["inventory"]["compatibility_totals"]
        self.assertEqual(report["inventory"]["compatibility_totals"],
                         {**totals, "unsupported": totals["unsupported"] + len(reasons)})
        entries = self.entries(report)
        for name, reason in reasons.items():
            with self.subTest(name=name):
                entry = entries.pop(f"enamelworks:{name}")
                self.assertEqual((entry["status"], entry["compatibility"], entry["reason"]),
                                 ("unsupported", "unsupported", reason))
                self.assertNotIn("data", entry)
        self.assertEqual(entries, self.entries(baseline))

    def test_script_diagnosis_cannot_waive_script_or_dependency_emission_gates(self):
        self.menu("blocks/tile.json", "block", category="construction", is_hidden_in_commands=True)
        self.menu("items/minerals/chip.json", "item", category="items", group="itemGroup.name.misc")
        for name in ("tile", "press_tile"):
            path = f"recipes/{name}.json"
            self.write(path, {**self.read(path), "format_version": "1.12"})
        manifest = self.read("manifest.json")
        manifest["dependencies"].append({"module_name": "@minecraft/server", "version": "2.0.0"})
        self.write("manifest.json", manifest)
        script = "unsupported module dependency: @minecraft/server"
        diagnoses = {
            "tile": ("partial", [MENU_LOSS]), "chip": ("partial", [MENU_LOSS]),
            "tile_recipe": ("eligible", None), "press_tile": ("eligible", None),
        }

        def assert_blocked(report, reason, diagnoses):
            self.assertEqual(report["counts"], {"planned": 0, "emitted": 0, "unsupported": 11})
            self.assertEqual(report["emitted"], [])
            self.assertFalse(any("enamelworks" in path or path.endswith(".js") or b"enamelworks" in data
                                 for path, data in snapshot(self.output).items()))
            entries = self.entries(report)
            for name, diagnosis in diagnoses.items():
                with self.subTest(name=name, reason=reason):
                    entry = entries[f"enamelworks:{name}"]
                    self.assertEqual((entry["status"], entry["compatibility"], entry["reason"]),
                                     ("unsupported", "unsupported", reason))
                    self.assertEqual(entry["individual_eligibility"], {"basis": "declarative_only", **diagnosis})

        assert_blocked(self.convert(), script, {
            name: {"status": status, **({"limitations": losses} if losses else {})}
            for name, (status, losses) in diagnoses.items()
        })
        manifest["dependencies"][0]["version"] = [2, 0, 0]
        self.write("manifest.json", manifest)
        uuid = manifest["dependencies"][0]["uuid"]
        unresolved = f"unresolved pack dependency: {uuid} @ 2.0.0"
        assert_blocked(self.convert(), f"{script}; {unresolved}", {
            name: {"status": "unsupported", "reason": unresolved} for name in diagnoses
        })
