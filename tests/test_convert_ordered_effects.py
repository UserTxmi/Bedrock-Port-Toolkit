"""An ordinary item may reproduce both ordered effects, or neither; not the script."""
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from tests.callback_probe import _ASSETS as MOON
from tests.mechanic_probe import build
from tests import test_convert_consumption as ordinary
from tests.test_convert import snapshot
from tests.test_convert_consumption import CLASS, INIT, ITEM, MANIFEST, MODEL
from tests.test_script_effect_pair import _A, _B, _GATE


class OrderedEffectConsumptionTests(unittest.TestCase):
    invoke = ordinary.OrdinaryConsumptionTests.invoke

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.pack = self.root / "bundle" / "food"
        build(self.pack)
        self.script = self.pack / "scripts/main.js"
        self.base = self.script.read_text()
        self.out = self.root / "project"

    def source(self, *actions, guard=_GATE):
        return self.base.replace("eater?.isValid", guard).replace(_A, "\n".join(actions))

    def convert(self, addon=None):
        return self.invoke("convert", addon or self.pack, self.out)

    def assert_refused(self, addon=None):
        report = self.convert(addon)
        self.assertFalse(any(r["id"] == ITEM for r in report["emitted"]))
        self.assertFalse((self.out / CLASS).exists())
        self.assertFalse((self.out / MODEL).exists())
        self.assertNotIn("MechanicMod", (self.out / INIT).read_text())
        return report

    def test_direct_pair_preserves_both_operands_order_original_id_and_limits(self):
        for calls in ((_A, _B), (_B, _A)):
            with self.subTest(calls=calls):
                self.script.write_text(self.source(*calls))
                report = self.convert()
                self.assertEqual(report["counts"], {"emitted": 1, "planned": 1, "unsupported": 1})
                self.assertEqual([row["id"] for row in report["emitted"]], [ITEM])
                rows = report["inventory"]["entries"]
                item, = (row for row in rows if row["type"] == "item")
                js, = (row for row in rows if row["type"] == "scripts")
                self.assertEqual((item["status"], item["compatibility"], item["data"]["runtime_validation"]),
                                 ("planned", "manual", "not_run"))
                self.assertEqual((js["source"], js["status"]), ("scripts/main.js", "unsupported"))
                self.assertEqual(item["limitations"], [
                    "No original visuals, acquisition, or whole-addon conversion.",
                    "Only server players are supported; effect stacking follows native Java rules.",
                ])
                self.assertEqual(report["inventory"]["packs"][0]["whole_pack"]["status"], "blocked")
                names = ("night_vision", "speed") if calls[0] == _A else ("speed", "night_vision")
                action = item["data"]["action"]
                self.assertEqual(action["op"], "source_add_status_effect_pair")
                self.assertEqual([v["effect"] for v in action["actions"]], ["minecraft:" + n for n in names])
                self.assertEqual(json.loads((self.out / MANIFEST).read_bytes())["entrypoints"],
                                 {"main": ["bedrockport.generated.GeneratedMod"]})
                self.assertEqual((self.out / INIT).read_text().count("MechanicMod().onInitialize()"), 1)
                java = (self.out / CLASS).read_text()
                self.assertEqual(java.count('Identifier.fromNamespaceAndPath("mechanic_probe", "star_cracker")'), 1)
                self.assertEqual(java.count("player.addEffect("), 2)
                operands = {"night_vision": "MobEffects.NIGHT_VISION, 137, 1, false, true, true",
                            "speed": "MobEffects.SPEED, 149, 2, false, true, true"}
                order = [java.index(text) for text in ("super.finishUsingItem(", "instanceof ServerPlayer",
                                                       *(operands[n] for n in names), "return remaining;")]
                self.assertEqual(order, sorted(order))
                self.assertTrue((self.out / MODEL).is_file())
                files = snapshot(self.out)
                self.assertFalse(any(p.endswith(".js") for p in files))
                self.assertEqual(self.convert(), report)
                self.assertEqual(snapshot(self.out), files)

    def test_no_partial_item_when_either_operand_or_dispatch_is_unproven(self):
        cases = {
            "third action": self.source(_A, _B, _A),
            "second duration": self.source(_A, _B.replace("149", "0")),
            "first duration": self.source(_A.replace("137", "0"), _B),
            "unknown": self.source(_A, _B.replace("speed", "custom:future")),
            "other recipient": self.source(_A, _B.replace("eater.", "event.")),
            "no explicit player": self.source(_A, _B, guard="eater?.isValid"),
        }
        self.script.write_text(self.source(_A, _B))
        self.assertEqual(self.convert()["counts"]["emitted"], 1)
        for name, text in cases.items():
            with self.subTest(name=name):
                self.script.write_text(text)
                report = self.assert_refused()
                self.assertEqual(report["counts"]["emitted"], 0)

    def test_queried_pack_set_not_just_the_number_of_script_packs(self):
        self.script.write_text(self.source(_A, _B))
        second = self.pack.parent / "other"
        shutil.copytree(MOON / "fixture", second)
        # Two otherwise independently convertible foods must not compose this
        # new opcode through the existing two-registration Java renderer.
        self.assertEqual(self.assert_refused(self.pack.parent)["emitted"], [])
        # Leave the other data pack and its item in place but remove its
        # script module. Looking only at script-bearing packs would leak.
        manifest = second / "manifest.json"
        data = json.loads(manifest.read_bytes())
        data["modules"] = [m for m in data["modules"] if m["type"] == "data"]
        data["dependencies"] = []
        manifest.write_text(json.dumps(data))
        shutil.rmtree(second / "scripts")
        self.assert_refused(self.pack.parent)
        # Nor can a component binding moved across the pack boundary enable it.
        (self.pack / "items/star_cracker.json").rename(second / "items/imported.json")
        self.assert_refused(self.pack.parent)

    def test_imported_two_effect_leaf_is_not_a_direct_entry(self):
        self.script.write_text('import "./bridge.js";\n')
        self.script.with_name("bridge.js").write_text('import "./both.js";\n')
        self.script.with_name("both.js").write_text(self.source(_A, _B))
        self.assertEqual(self.assert_refused()["emitted"], [])
