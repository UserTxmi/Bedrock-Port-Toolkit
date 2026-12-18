"""Ordinary six-face cube preserves both direction and project ownership."""
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest

from tests import test_convert as conversion
from tests.faced_cube_fixture import BLOCK, COLORS, SOURCE_ATLAS, SOURCE_BLOCK, build, edit, sprite


ROOT = conversion.RESOURCES
OUT_MODEL = f"{ROOT}/assets/claylab/models/block/tile.json"
OUT_FACES = f"{ROOT}/assets/claylab/textures/block/bedrock_port_faces/tile"
SOURCE_ART = "Art/Nested/textures/art"
FACE_ID = "claylab:block/bedrock_port_faces/tile/"
WILDCARD = {"*": {"texture": "tile_surface", "render_method": "opaque"}}


def body(doc):
    return doc["minecraft:block"]


def components(doc):
    return body(doc)["components"]


def materials(doc):
    return components(doc)["minecraft:material_instances"]


class FacedCubeTests(unittest.TestCase):
    cli = conversion.ConvertTests.cli
    convert = conversion.ConvertTests.convert

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = build(self.root / "input")
        self.document = self.source / SOURCE_BLOCK
        self.output = self.root / "converted"

    @staticmethod
    def block(report):
        entity, = (r for r in report["inventory"]["entries"] if r["type"] == "block" and r["id"] == BLOCK)
        return entity

    def expected_faces(self):
        return {f"{OUT_FACES}/{side}.png": sprite(rgb) for side, rgb in COLORS.items()}

    def test_scoped_report_original_registration_recipe_and_exact_face_bytes(self):
        report = self.convert(self.source, self.output)
        self.assertEqual(report["counts"], {"emitted": 3, "planned": 3, "unsupported": 0})
        block = self.block(report)
        self.assertEqual((block["status"], block["compatibility"]), ("planned", "manual"))
        self.assertEqual(block["data"]["cube_face_textures"], {
            direction: f"textures/art/wall_tile_{direction}.png" for direction in COLORS})
        self.assertIn("not verified", str(block["limitations"]))
        self.assertEqual(block["data"]["runtime_validation"], "not_run")
        self.assertEqual(json.loads((self.output / OUT_MODEL).read_bytes()), {
            "parent": "minecraft:block/cube",
            "textures": {"particle": "#up", **{name: FACE_ID + name for name in COLORS}},
        })
        self.assertEqual(json.loads((self.output / f"{ROOT}/assets/claylab/blockstates/tile.json").read_bytes()),
                         {"variants": {"": {"model": "claylab:block/tile"}}})
        files = conversion.snapshot(self.output)
        self.assertEqual({p: raw for p, raw in files.items() if p.startswith(OUT_FACES + "/")}, self.expected_faces())
        java = (self.output / conversion.JAVA).read_text()
        self.assertEqual(java.count('registerBlock("claylab", "tile");'), 1)
        self.assertNotIn(f"{ROOT}/assets/claylab/textures/block/tile.png", files)
        self.assertTrue((self.output / f"{ROOT}/data/claylab/recipe/tile_recipe.json").is_file())
        self.assertEqual(self.convert(self.source, self.output), report)
        self.assertEqual(conversion.snapshot(self.output), files)

    def test_regular_block_item_placement_special_icon_and_custom_loot_survive(self):
        pack = build(self.root / "paired", paired=True)
        report = self.convert(pack, self.output)
        self.assertEqual(self.block(report)["status"], "planned")
        java = (self.output / conversion.JAVA).read_text()
        self.assertEqual(java.count('registerBlock("claylab", "tile", 8);'), 1)
        self.assertNotIn('registerItem("claylab", "tile"', java)
        item = json.loads((self.output / f"{ROOT}/assets/claylab/items/tile.json").read_bytes())
        self.assertEqual(item["model"]["model"], "claylab:item/tile")
        loot = json.loads((self.output / f"{ROOT}/data/claylab/loot_table/blocks/tile.json").read_bytes())
        drop = loot["pools"][0]["entries"][0]
        self.assertEqual((drop["name"], drop["modifier"]["count"]), ("claylab:chip", 3))

    def test_malformed_or_out_of_scope_directions_fail_closed(self):
        cases = (
            ("missing", lambda d: materials(d).pop("north")),
            ("wildcard", lambda d: materials(d).update(WILDCARD)),
            ("extra", lambda d: materials(d).update(some_label=materials(d)["up"])),
            ("case", lambda d: materials(d).update(Up=materials(d).pop("up"))),
            ("alias", lambda d: materials(d).update(up="east")),
            ("blend", lambda d: materials(d)["up"].update(render_method="blend")),
            ("extra_material_property", lambda d: materials(d)["up"].update(isotropic=True)),
            ("no_explicit_opaque", lambda d: materials(d)["up"].pop("render_method")),
            ("old_format", lambda d: d.update(format_version="1.21.70")),
            ("unknown_format", lambda d: d.update(format_version="1.26.0-preview")),
            ("beta_flag", lambda d: d.update(use_beta_features=True)),
            ("geometry_object", lambda d: components(d).update(
                {"minecraft:geometry": {"identifier": "minecraft:geometry.full_block"}})),
            ("states", lambda d: body(d)["description"].update(states={"claylab:alternate": [0, 1]})),
            ("other", lambda d: components(d).update({"minecraft:light_emission": 1})),
            ("item_visual", lambda d: components(d).update({"minecraft:item_visual": {"geometry": "geometry.logo"}})),
            ("unknown_texture", lambda d: materials(d)["up"].update(texture="missing")),
        )
        for case, change in cases:
            with self.subTest(case=case):
                pack = build(self.root / case)
                edit(pack / SOURCE_BLOCK, change)
                report = self.convert(pack, self.root / (case + "-out"))
                self.assertEqual(self.block(report)["status"], "unsupported")
                self.assertTrue(self.block(report)["reason"])
                self.assertEqual([x["id"] for x in report["emitted"]], ["claylab:chip"])

    def test_rejects_alpha_pattern_size_missing_animation_and_scripts(self):
        for mode in ("alpha", "pattern", "width", "missing", "flipbook", "script", "array"):
            with self.subTest(mode=mode):
                pack = build(self.root / mode)
                texture = pack / SOURCE_ART / "wall_tile_up.png"
                rgb = COLORS["up"]
                if mode == "alpha":
                    texture.write_bytes(sprite((*rgb, 100)))
                elif mode == "pattern":
                    texture.write_bytes(sprite(rgb, alternate=(3, 5, 7)))
                elif mode == "width":
                    texture.write_bytes(sprite(rgb, width=15))
                elif mode == "missing":
                    texture.unlink()
                elif mode == "flipbook":
                    texture.parent.parent.joinpath("flipbook_textures.json").write_text(
                        '[{"atlas_tile":"wall_tile_up"}]')
                elif mode == "script":
                    script = pack / "Logic/scripts/main.js"
                    script.parent.mkdir()
                    script.write_bytes(b"// inert fixture")
                else:
                    edit(pack / SOURCE_ATLAS, lambda d: d["texture_data"]["wall_tile_up"].update(
                        textures=["textures/art/wall_tile_up", "textures/art/wall_tile_east"]))
                report = self.convert(pack, self.root / (mode + "-out"))
                self.assertEqual(self.block(report)["status"], "unsupported")
                self.assertEqual([x["id"] for x in report["emitted"]], ["claylab:chip"])

    def test_prefix_like_registry_id_has_separate_ordinary_texture(self):
        raw = json.loads(self.document.read_bytes())
        components(raw)["minecraft:material_instances"] = WILDCARD
        body(raw)["description"]["identifier"] = "claylab:bedrock_port_faces"
        self.document.with_name("bedrock_port_faces.json").write_text(json.dumps(raw))
        report = self.convert(self.source, self.output)
        self.assertEqual(report["counts"]["emitted"], 4)
        files = conversion.snapshot(self.output)
        self.assertIn(f"{ROOT}/assets/claylab/textures/block/bedrock_port_faces.png", files)
        self.assertEqual({p: raw for p, raw in files.items() if p.startswith(OUT_FACES + "/")}, self.expected_faces())

    def test_update_retracts_only_owned_faces_and_restores_wildcard(self):
        self.convert(self.source, self.output)
        extra = self.output / "src/main/resources/assets/claylab/textures/block/bedrock_port_faces/tile/memos.txt"
        extra.parent.mkdir(parents=True)
        extra.write_bytes(b"user-owned")
        edit(self.document, lambda d: components(d).update({"minecraft:material_instances": WILDCARD}))
        report = self.convert(self.source, self.output)
        self.assertEqual(self.block(report)["status"], "planned")
        self.assertNotIn("cube_face_textures", self.block(report)["data"])
        files = conversion.snapshot(self.output)
        self.assertFalse(any(p.startswith(OUT_FACES + "/") for p in files))
        self.assertEqual(json.loads(files[OUT_MODEL]), {"parent": "minecraft:block/cube_all",
                                                       "textures": {"all": "claylab:block/tile"}})
        self.assertEqual(extra.read_bytes(), b"user-owned")

    def test_manual_case_alias_fails_before_any_generated_write(self):
        extra = self.output / "src/main/resources/assets/claylab/textures/block/bedrock_port_faces/tile/UP.PNG"
        extra.parent.mkdir(parents=True)
        extra.write_bytes(b"user-owned")
        prior = conversion.snapshot(self.output)
        failed = self.cli("convert", str(self.source), str(self.output))
        self.assertEqual((failed.returncode, failed.stdout), (1, ""))
        self.assertIn("conflicting generated resource", failed.stderr)
        self.assertEqual(conversion.snapshot(self.output), prior)

    def test_unregistered_direction_or_claimed_ledger_does_not_delete_on_update(self):
        self.convert(self.source, self.output)
        alien = f"{OUT_FACES}/southwest.png"
        (self.output / alien).write_bytes(b"not tool-owned")
        edit(self.document, lambda d: components(d).update({"minecraft:material_instances": WILDCARD}))
        files = conversion.snapshot(self.output)
        failed = self.cli("convert", str(self.source), str(self.output))
        self.assertEqual((failed.returncode, failed.stdout), (1, ""))
        self.assertIn("unowned output file", failed.stderr)
        self.assertEqual(conversion.snapshot(self.output), files)
        edit(self.output / conversion.LEDGER, lambda d: d["files"].update(
            {alien: sha256(files[alien]).hexdigest()}))
        files = conversion.snapshot(self.output)
        failed = self.cli("convert", str(self.source), str(self.output))
        self.assertEqual((failed.returncode, failed.stdout), (1, ""))
        self.assertIn("invalid generated ownership manifest", failed.stderr)
        self.assertEqual(conversion.snapshot(self.output), files)

    def test_manifest_visible_behavior_dependency_with_scripts_is_not_closed(self):
        uid = "78cf231d-a619-4a35-aa02-3abe87801101"
        module = "cbbd5e36-0248-4638-a7f1-d64d225bc91d"
        dep = self.source / "Linked/scripts"
        dep.mkdir(parents=True)
        (dep / "inert.js").write_bytes(b"// inert file, never run")
        dep.parent.joinpath("manifest.json").write_text(json.dumps({"format_version": 2,
            "header": {"name": "Linked", "description": "Original guard fixture", "uuid": uid, "version": [1, 0, 0],
                       "min_engine_version": [1, 26, 0]},
            "modules": [{"type": "data", "uuid": module, "version": [1, 0, 0]}]}))
        edit(self.source / "Logic/manifest.json", lambda d: d["dependencies"].append({"uuid": uid, "version": [1, 0, 0]}))
        report = self.convert(self.source, self.output)
        self.assertEqual(self.block(report)["status"], "unsupported")
        self.assertIn("pack closure with scripts", self.block(report)["reason"])
