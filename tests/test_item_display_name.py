"""Strict explicit naming is independent of an item and its linked recipe."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from tests.fixtures import _bytes, _pack
from tests.test_convert import JAVA, RESOURCES, snapshot
from tests import test_convert_consumption as ordinary


NS = "label_probe"
TARGET = NS + ":token"
RECIPE = NS + ":make_token"
NAME = "minecraft:display_name"
CUSTOM = NS + ".labels.token"
CONVENTIONAL = f"item.{TARGET}"
LANG = f"{RESOURCES}/assets/{NS}/lang"
RESULT = f"{RESOURCES}/data/{NS}/recipe/make_token.json"


class ItemDisplayNameTests(unittest.TestCase):
    invoke = ordinary.OrdinaryConsumptionTests.invoke

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.input = self.root / "addon"
        self.out = self.root / "out"
        base, self.resources = _pack(NS, "Authored Label", 672, extra=False)
        self.chip = base["items/minerals/chip.json"]
        self.target = deepcopy(self.chip)
        self.target["minecraft:item"]["description"]["identifier"] = TARGET
        self.behavior = {"manifest.json": base["manifest.json"],
                         "items/chip.json": self.chip, "items/token.json": self.target,
                         "recipes/token.json": {"format_version": "1.26.0", "minecraft:recipe_shaped": {
                             "description": {"identifier": RECIPE}, "tags": ["crafting_table"], "pattern": ["CC"],
                             "key": {"C": {"item": NS + ":chip"}}, "result": {"item": TARGET, "count": 2}}},
                         }
        del self.resources["texts/languages.json"]
        del self.resources["texts/en_US.lang"]

    def write(self, dst=None):
        dst = dst or self.input
        for folder, members in (("BP", self.behavior), ("RP", self.resources)):
            for path, value in members.items():
                out = dst / folder / path
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(_bytes(value))
        return dst

    def report(self):
        return self.invoke("convert", self.write(), self.out)

    def item(self, report):
        return next(row for row in report["inventory"]["entries"] if row["id"] == TARGET)

    def set_name(self, value):
        self.target["minecraft:item"]["components"][NAME] = {"value": value}

    def assert_recipe_and_name(self, report, names):
        self.assertEqual([row["id"] for row in report["emitted"]], [NS + ":chip", TARGET, RECIPE])
        self.assertEqual(self.item(report)["data"]["names"], names)
        self.assertEqual(json.loads((self.out / RESULT).read_bytes())["result"], {"id": TARGET, "count": 2})
        self.assertEqual((self.out / JAVA).read_text().count(f'registerItem("{NS}", "token", 64);'), 1)
        for locale, name in names.items():
            path = self.out / f"{LANG}/{locale.lower()}.json"
            self.assertEqual(json.loads(path.read_bytes())[f"item.{NS}.token"], name)

    def test_literal_and_existing_conventional_lang_emit_identical_projects(self):
        self.set_name("Slate Token")
        self.assert_recipe_and_name(self.report(), {"en_US": "Slate Token"})
        before = snapshot(self.out)
        self.target["minecraft:item"]["components"].pop(NAME)
        self.resources["texts/en_US.lang"] = f"{CONVENTIONAL}=Slate Token\n"
        self.assert_recipe_and_name(self.report(), {"en_US": "Slate Token"})
        self.assertEqual(snapshot(self.out), before)

    def test_owned_key_uses_unique_exact_declared_locales(self):
        names = {"en_US": "Storm Token", "es_ES": "Ficha de tormenta ágil"}
        self.resources["texts/languages.json"] = sorted(names)
        self.resources.update({f"texts/{locale}.lang": f"{CUSTOM}={text}\n" for locale, text in names.items()})
        self.set_name(CUSTOM)
        self.assert_recipe_and_name(self.report(), names)
        updated = snapshot(self.out)
        self.report()
        self.assertEqual(snapshot(self.out), updated)

    def test_ambiguity_keeps_item_and_its_recipe_unemitted(self):
        cases = {
            "undotted": ("secret_weapon", {}, "expected a plain multiword label or an owned locale key"),
            "builtin": ("item.apple.name", {}, "expected a plain multiword label or an owned locale key"),
            "escaped": ("Slate %s", {}, "expected a plain multiword label or an owned locale key"),
            "styled": ("§bSlate Token", {}, "expected a plain multiword label or an owned locale key"),
            "not string": ({"text": "Slate Token"}, {}, "expected an object with one nonempty string value"),
            "missing": (CUSTOM, {}, "locale key is missing in a declared locale"),
            "conventional clash": ("Slate Token", {"texts/en_US.lang": f"{CONVENTIONAL}.name=Other\n"},
                                   "conflicts with a conventional name or key alias"),
            "literal used as key": ("Slate Token", {"texts/en_US.lang": "Slate Token=Other\n"},
                                    "expected a plain multiword label or an owned locale key"),
            "key case": (CUSTOM, {"texts/en_US.lang": f"{CUSTOM.upper()}=Other\n"},
                         "conflicts with a conventional name or key alias"),
            "key spacing": (CUSTOM, {"texts/en_US.lang": f" {CUSTOM}=Other\n"}, "whitespace alias for locale key"),
            "duplicate": (CUSTOM, {"texts/en_US.lang": f"{CUSTOM}=One\n{CUSTOM}=Two\n"},
                          "duplicate display name locale key"),
            "invalid text": (CUSTOM, {"texts/en_US.lang": f"{CUSTOM}=§bStorm Token\n"},
                             "expected unformatted nonempty locale text"),
            "undeclared locale": (CUSTOM, {"texts/en_US.lang": f"{CUSTOM}=One\n", "texts/es_ES.lang": f"{CUSTOM}=Dos\n"},
                                  "locale files must match the catalog exactly"),
            "incomplete locale": (CUSTOM, {"texts/languages.json": ["en_US", "es_ES"],
                                       "texts/en_US.lang": f"{CUSTOM}=One\n", "texts/es_ES.lang": "other=Dos\n"},
                                  "locale key is missing in a declared locale"),
            "duplicate locale": (CUSTOM, {"texts/languages.json": ["en_US", "en_US"],
                                          "texts/en_US.lang": f"{CUSTOM}=One\n"},
                                 "languages.json must declare unique locales including en_US"),
            "alias file": (CUSTOM, {"Texts/Languages.json": ["en_US"], "Texts/en_US.lang": f"{CUSTOM}=One\n"},
                           "case alias for languages.json"),
        }
        res = deepcopy(self.resources)
        for index, (label, (value, extra, reason)) in enumerate(cases.items()):
            with self.subTest(label):
                self.set_name(value)
                self.resources = {**res, **extra}
                inp = self.write(self.root / f"case-{index}")
                report = self.invoke("convert", inp, self.out)
                item = self.item(report)
                self.assertEqual(item["reason"], f"{NAME}: {reason}")
                self.assertEqual((item["compatibility"], item["status"]), ("manual", "unsupported"))
                self.assertEqual([row["id"] for row in report["emitted"]], [NS + ":chip"])
                self.assertFalse((self.out / RESULT).exists())

    def test_multiple_visible_locale_catalogs_never_pick_a_winner(self):
        self.set_name(CUSTOM)
        self.resources["texts/en_US.lang"] = f"{CUSTOM}=First Token\n"
        _, other = _pack("second", "Second Catalog", 702, extra=False)
        peer = other["manifest.json"]["header"]
        self.behavior["manifest.json"]["dependencies"].append({"uuid": peer["uuid"], "version": peer["version"]})
        for path, body in (("manifest.json", other["manifest.json"]), ("texts/en_US.lang", f"{CUSTOM}=Second Token\n")):
            dst = self.input / "RP-SECOND" / path
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(_bytes(body))
        report = self.report()
        self.assertEqual(self.item(report)["reason"], f"{NAME}: multiple resource locale catalogs are ambiguous")
        self.assertFalse((self.out / RESULT).exists())

    def test_scripted_pack_stays_blocked_and_older_format_stays_manual(self):
        self.set_name("Slate Token")
        self.target["format_version"] = "1.19.80"
        self.assertEqual(self.item(self.report())["reason"], f"{NAME}: requires item format_version 1.20.0 or newer")
        self.target["format_version"] = "1.26.0"
        self.behavior["manifest.json"]["modules"].append({
            "type": "script", "uuid": "29f967b1-f881-433b-9fd1-112233445566", "version": [1, 0, 0],
            "language": "javascript", "entry": "scripts/main.js"})
        self.behavior["manifest.json"]["dependencies"].append({"module_name": "@minecraft/server", "version": "2.0.0"})
        self.behavior["scripts/main.js"] = "// deliberately not a trusted schema bypass\n"
        report = self.report()
        self.assertEqual(report["emitted"], [])
        self.assertIn("unsupported manifest module: script", self.item(report)["reason"])
        self.assertFalse((self.out / RESULT).exists())

    def test_new_name_never_overwrites_manual_locale(self):
        self.set_name("Slate Token")
        lang = self.out / f"src/main/resources/assets/{NS}/lang/en_us.json"
        lang.parent.mkdir(parents=True)
        lang.write_text('{"unrelated.author.name":"Keep"}')
        before = snapshot(self.out)
        self.assertIn("conflicting generated resource", self.invoke("convert", self.write(), self.out, ok=False))
        self.assertEqual(snapshot(self.out), before)
