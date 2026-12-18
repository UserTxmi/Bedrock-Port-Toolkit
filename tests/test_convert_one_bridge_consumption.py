"""Shorter pure imports can reproduce the Moon mechanic, not its JavaScript."""
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from tests.mechanic_probe import build as build_star
from tests import test_convert_consumption as ordinary
from tests.callback_probe import _ASSETS
from tests.test_convert import snapshot
from tests.test_convert_linked_consumption import HELPER, INIT, ITEM, MANIFEST


class OneBridgeConsumptionTests(unittest.TestCase):
    invoke = ordinary.OrdinaryConsumptionTests.invoke

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.pack = root / "bundle" / "food"
        self.pack.parent.mkdir()
        shutil.copytree(_ASSETS / "fixture", self.pack)
        self.out = root / "out"
        self.entry = self.pack / "scripts/main.js"
        self.bridge = self.pack / "scripts/bootstrap.js"
        self.leaf = self.pack / "scripts/consumption.js"

    def shorten(self):
        self.entry.write_bytes(self.bridge.read_bytes())
        self.bridge.unlink()

    def convert(self, addon=None):
        return self.invoke("convert", addon or self.pack, self.out)

    def test_one_pure_import_produces_the_same_mod_and_keeps_js_unsupported(self):
        original = self.convert()
        before = snapshot(self.out)
        self.shorten()
        shortened = self.convert()
        self.assertEqual(shortened["counts"], {"emitted": 1, "planned": 1, "unsupported": 2})
        self.assertEqual(original["counts"]["unsupported"], 3)
        self.assertEqual(shortened["emitted"], original["emitted"])
        self.assertEqual([row["id"] for row in shortened["emitted"]], [ITEM])
        entries = shortened["inventory"]["entries"]
        item, = (row for row in entries if row["type"] == "item")
        self.assertEqual((item["id"], item["compatibility"], item["data"]["runtime_validation"]),
                         (ITEM, "manual", "not_run"))
        self.assertEqual({(row["source"], row["status"]) for row in entries if row["type"] == "scripts"},
                         {("scripts/main.js", "unsupported"), ("scripts/consumption.js", "unsupported")})
        self.assertEqual(shortened["inventory"]["packs"][0]["whole_pack"]["status"], "blocked")
        self.assertEqual(json.loads((self.out / MANIFEST).read_bytes())["entrypoints"],
                         {"main": ["bedrockport.generated.GeneratedMod"]})
        self.assertEqual((self.out / INIT).read_text().count("MechanicMod().onInitialize()"), 1)
        self.assertEqual(snapshot(self.out), before)

        # Selection is derived from the exact import and manifest, not from the
        # public fixture's filename. The emitted mod remains byte-identical.
        self.leaf.rename(self.leaf.with_name("food-effect.js"))
        self.entry.write_text('import "./food-effect.js";\n')
        self.assertEqual(self.convert()["emitted"], original["emitted"])
        self.assertEqual(snapshot(self.out), before)

    def test_no_target_when_the_edge_or_leaf_is_not_proven(self):
        self.shorten()
        pure_import = self.entry.read_text()
        leaf = self.leaf.read_text()
        self.assertEqual([r["id"] for r in self.convert()["emitted"]], [ITEM])
        variants = {
            "conditional": ("if (true) import('./consumption.js');", leaf),
            "not pure": (pure_import + "\nconst unused = 1;", leaf),
            "duplicate": (pure_import + pure_import, leaf),
            "binding": ("import { consume } from './consumption.js';", leaf),
            "wrong case": ("import './Consumption.js';", leaf),
            "outside": ("import '../../consumption.js';", leaf),
            "self cycle": ("import './main.js';", leaf),
            "return cycle": (pure_import, "import './main.js';\n" + leaf),
            "extra platform module": (pure_import, "import '@minecraft/server-ui';\n" + leaf),
            "unknown effect": (pure_import, leaf.replace("minecraft:speed", "example:future_effect")),
        }
        for label, (entry, script) in variants.items():
            with self.subTest(label):
                self.entry.write_text(entry)
                self.leaf.write_text(script)
                self.assertEqual(self.convert()["emitted"], [])
                self.assertFalse((self.out / HELPER).exists())
                self.assertNotIn("MechanicMod", (self.out / INIT).read_text())

    def test_profile_does_not_extend_composition_or_ignore_unreachable_scripts(self):
        self.shorten()
        self.assertEqual([r["id"] for r in self.convert()["emitted"]], [ITEM])
        # A third file outside the closure cannot borrow the existing longer profile.
        self.bridge.write_text("// not reached by the import\n")
        self.assertEqual(self.convert()["emitted"], [])
        self.bridge.unlink()
        # The new profile is deliberately not used for two-food composition.
        build_star(self.pack.parent / "other")
        self.assertEqual(self.convert(self.pack.parent)["emitted"], [])
        self.assertFalse((self.out / HELPER).exists())
