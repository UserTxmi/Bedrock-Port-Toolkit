"""Literal cube light through ordinary convert and the existing ownership path."""
import json
from pathlib import Path
import tempfile
import unittest

from tests import test_convert as conversion
from tests import test_same_id_placer as placer
from tests.advanced_fixture import build
from tests.cube_light_fixture import LIGHT, TILE, attach_gate, build as light_fixture


class CubeLightEmissionTests(unittest.TestCase):
    cli = conversion.ConvertTests.cli
    convert = conversion.ConvertTests.convert

    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = build(self.directory)
        self.tile = self.source / "Logic/blocks/tile.json"
        self.original = json.loads(self.tile.read_bytes())
        self.out = self.directory / "out"

    def write(self, light, change=None):
        doc = json.loads(json.dumps(self.original))
        doc["minecraft:block"]["components"][LIGHT] = light
        if change:
            change(doc)
        self.tile.write_text(json.dumps(doc), encoding="utf-8")

    def block_report(self, report, id_=TILE):
        return next(e for e in report["inventory"]["entries"] if e["type"] == "block" and e["id"] == id_)

    def cube_line(self, level, *, namespace="enamelworks", name="tile", suffix=""):
        return (f'registerBlock("{namespace}", "{name}", blockKey -> new Block(BlockBehaviour.Properties.of()'
                f'.setId(blockKey).lightLevel(state -> {level})){suffix});')

    def test_positive_versions_and_values_preserve_resources_and_recipes(self):
        baseline = self.convert(self.source, self.out)
        orig = conversion.snapshot(self.out)
        for version, level in (("1.19.40", 1), ("1.21.80", 7), ("1.26.20", 15)):
            with self.subTest(version=version, level=level):
                self.write(level, lambda doc: doc.update(format_version=version))
                out = self.directory / f"out-{level}"
                report = self.convert(self.source, out)
                self.assertEqual(report["counts"], baseline["counts"])
                self.assertEqual(report["emitted"], baseline["emitted"])
                self.assertEqual(self.block_report(report)["data"]["light_emission"], level)
                self.assertIn(self.cube_line(level), (out / conversion.JAVA).read_text(encoding="utf-8"))
                files = conversion.snapshot(out)
                self.assertEqual(set(files), set(orig))
                ignored = {conversion.JAVA, conversion.LEDGER}
                self.assertEqual({k: v for k, v in files.items() if k not in ignored},
                                 {k: v for k, v in orig.items() if k not in ignored})

    def test_explicit_zero_and_absent_have_identical_report_and_project(self):
        baseline = self.convert(self.source, self.out)
        orig = conversion.snapshot(self.out)
        self.write(0)
        self.assertEqual(self.convert(self.source, self.out), baseline)
        self.assertEqual(conversion.snapshot(self.out), orig)
        self.write(7)
        self.assertNotEqual(self.convert(self.source, self.out), baseline)
        self.write(0)
        self.assertEqual(self.convert(self.source, self.out), baseline)
        self.assertEqual(conversion.snapshot(self.out), orig)

    def check_block_omitted(self, name, reason):
        out = self.directory / name
        report = self.convert(self.source, out)
        self.assertEqual(self.block_report(report)["status"], "unsupported")
        self.assertIn(reason, self.block_report(report)["reason"])
        self.assertTrue({TILE, "enamelworks:fire_tile", "enamelworks:press_tile", "enamelworks:tile_recipe"}
                        .isdisjoint(e["id"] for e in report["emitted"]))
        self.assertNotIn('registerBlock("enamelworks", "tile"', (out / conversion.JAVA).read_text(encoding="utf-8"))

    def test_nonliteral_wrong_type_and_boundaries_are_not_coerced(self):
        for index, invalid in enumerate((-1, 16, True, False, "7", 7.0, None, [], {"value": 7}, "q.light_level")):
            with self.subTest(invalid=invalid):
                self.write(invalid)
                self.check_block_omitted(f"invalid-{index}", "must be an integer from 0 to 15")

    def test_unsupported_contexts_remain_unconverted(self):
        def body(doc):
            return doc["minecraft:block"]

        def components(doc):
            return body(doc)["components"]

        for index, (modify, reason) in enumerate((
            (lambda doc: doc.update(format_version="1.19.30"), "requires block format_version 1.19.40"),
            (lambda doc: components(doc).update({"minecraft:block_light_emission": 7}), "unsupported components"),
            (lambda doc: components(doc).update({"minecraft:light_dampening": 0}), "unsupported components"),
            (lambda doc: components(doc).update({"minecraft:geometry": "geometry.some_shape"}),
             "only full-block geometry"),
            (lambda doc: components(doc)["minecraft:material_instances"]["*"].update(render_method="blend"),
             "only opaque block material"),
            (lambda doc: body(doc)["description"].update(states={"enamelworks:active": [False, True]}),
             "no supported native shape traits"),
            (lambda doc: body(doc).update(permutations=[{"condition": "1", "components": {LIGHT: 15}}]),
             "no supported native shape traits"),
        )):
            with self.subTest(index=index):
                self.write(7, modify)
                self.check_block_omitted(f"context-{index}", reason)

    def test_script_files_do_not_inherit_light_support(self):
        self.write(7)
        script = self.source / "Logic/scripts/main.js"
        script.parent.mkdir()
        script.write_bytes(b"// inert fixture; do not execute")
        self.check_block_omitted("script-pack", "constant cube light is not supported in a pack with scripts")

    def test_light_keeps_same_id_block_item_stack_icon_and_explicit_loot(self):
        bp, rp = placer.fixture()
        components = bp[placer.BLOCK_FILE]["minecraft:block"]["components"]
        components[LIGHT] = 7
        components["minecraft:loot"] = "loot_tables/blocks/own.json"
        bp[components["minecraft:loot"]] = {"pools": [{"rolls": 1, "entries": [
            {"type": "item", "name": placer.ITEM, "functions": [{"function": "set_count", "count": 3}]}]}]}
        source = self.directory / "paired"
        placer.write_pack(source / "BP", bp)
        placer.write_pack(source / "RP", rp)
        report = self.convert(source, self.out)
        self.assertEqual(self.block_report(report, placer.ITEM)["data"]["light_emission"], 7)
        java = (self.out / conversion.JAVA).read_text(encoding="utf-8")
        self.assertEqual(java.count(self.cube_line(7, namespace=placer.NS, name="chip", suffix=", 16")), 1)
        self.assertNotIn(f'registerItem("{placer.NS}", "chip"', java)
        model = json.loads((self.out / placer.MODEL).read_bytes())
        self.assertEqual(model["model"]["model"], f"{placer.NS}:item/chip")
        loot = json.loads((self.out / conversion.RESOURCES /
                           f"data/{placer.NS}/loot_table/blocks/chip.json").read_bytes())
        self.assertEqual(loot["pools"][0]["entries"][0]["modifier"]["count"], 3)

    def test_runtime_gate_only_overlays_disposable_converted_test_sources(self):
        source = light_fixture(self.directory / "gate")
        self.convert(source, self.out)
        old = conversion.snapshot(self.out)
        attach_gate(self.out)
        new = conversion.snapshot(self.out)
        self.assertEqual(set(new) - set(old), {
            f"{conversion.GAMETEST}/java/bedrockport/gametest/CubeLightGameTest.java",
            f"{conversion.INSTANCES}/cube_light/emission.json",
            f"{conversion.GAMETEST_RESOURCES}/data/bedrock_port_gametest/structure/cube_light_arena.nbt",
        })
        self.assertEqual([k for k in old if old[k] != new[k]], [conversion.GAMETEST_JAVA])
        with self.assertRaisesRegex(ValueError, "Expected a fresh ordinary conversion"):
            attach_gate(self.out)
        self.assertEqual(conversion.snapshot(self.out), new)
