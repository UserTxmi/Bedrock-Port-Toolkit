"""The public convert route composes one proven mob, without replacing its Fabric host."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from bedrock_port.mob_fragment import MOB_ASSETS, MOB_JAVA
from tests.behavior_probe import build as build_hinge
from tests.fixtures import build as build_plain
from tests.mechanic_probe import build as build_star
from tests.test_convert import snapshot


ENTITY = "behavior_probe:hinge"
JAVA = "java/bedrockport/generated/singlemob/"
ROOT = "src/generated/main/"
ASSETS = "resources/assets/bedrock_port_generated/"
MODEL = ROOT + ASSETS + "entity/preview.json"
TEXTURE = ROOT + ASSETS + "textures/entity/preview.png"
INIT = ROOT + "java/bedrockport/generated/GeneratedMod.java"
MANIFEST = ROOT + "resources/fabric.mod.json"
PREVIEW_MARKER = ".bedrock-port-entity-preview"
BP = "bp/entities/hinge.json"
CLIENT = "rp/entity/hinge.entity.json"
GEOMETRY = "rp/models/entity/hinge.geo.json"
SOURCE_TEXTURE = "rp/textures/entity/hinge.png"
PACK = "bp/manifest.json"
MOB_FILES = {ROOT + p for p in MOB_JAVA} | {ROOT + "resources/" + p for p in MOB_ASSETS}
TEST = "src/generated/gametest/resources/data/bedrock_port_gametest/test_instance/entity/behavior_probe/hinge.json"


def apply_json(path, change):
    data = json.loads(path.read_bytes())
    change(data)
    path.write_text(json.dumps(data), encoding="utf-8")


class ConvertSingleMobTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.addon = self.root / "addon"
        self.output = self.root / "ordinary"
        build_hinge(self.addon)

    def invoke(self, *args, ok=True):
        result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", *map(str, args)],
                                capture_output=True, text=True)
        if ok:
            self.assertEqual((result.returncode, result.stderr), (0, ""))
            return json.loads(result.stdout)
        self.assertNotEqual(result.returncode, 0)
        return result.stderr

    def convert(self, addon=None, output=None, *, ok=True):
        return self.invoke("convert", addon or self.addon, output or self.output, ok=ok)

    def test_normal_route_uses_existing_profile_and_renderer_without_preview_host(self):
        report = self.convert()
        self.assertEqual(report["counts"], {"planned": 1, "emitted": 1, "unsupported": 3})
        row, = (r for r in report["inventory"]["entries"] if r["type"] == "entity")
        self.assertEqual((row["id"], row["compatibility"], row["data"]["animation_policy"]),
                         (ENTITY, "manual", "static"))
        self.assertEqual(row["data"]["runtime_validation"], "not_run")
        self.assertEqual(row["data"]["client_binding"]["animations"], {"slide": "animation.hinge_probe.slide"})
        self.assertEqual(row["data"]["client_binding"]["animate"], [])
        self.assertEqual(row["data"]["geometry"]["source"], "models/entity/hinge.geo.json")
        mod = json.loads((self.output / MANIFEST).read_bytes())
        source = (self.output / INIT).read_text()
        self.assertEqual(mod["id"], "bedrock_port_generated")
        self.assertEqual(mod["entrypoints"], {
            "main": ["bedrockport.generated.GeneratedMod"],
            "client": ["bedrockport.generated.singlemob.PreviewClient"],
        })
        self.assertEqual(mod["depends"]["fabric-api"], "*")
        self.assertEqual(source.count("new bedrockport.generated.singlemob.PreviewMod().onInitialize();"), 1)
        self.assertNotIn("PreviewClient", source)
        self.assertNotIn("enabled = false", (self.output / "build.gradle").read_text())
        self.assertTrue((self.output / TEST).is_file())
        self.assertFalse((self.output / PREVIEW_MARKER).exists())
        self.assertIsNone(json.loads((self.output / MODEL).read_bytes())["clip"])
        self.assertEqual((self.output / TEXTURE).read_bytes(), (self.addon / SOURCE_TEXTURE).read_bytes())
        body = (self.output / (ROOT + JAVA + "PreviewMod.java")).read_text()
        self.assertIn('Identifier.fromNamespaceAndPath("behavior_probe", "hinge")', body)
        self.assertNotIn("net.minecraft.client", body)
        special = self.root / "specialist"
        expected = self.invoke("generate-mob", self.addon, special, "--entity", ENTITY)
        self.assertEqual((expected["animation_policy"], expected["clip"]), ("static", None))
        for new in sorted((self.output / (ROOT + JAVA)).glob("*.java")):
            old, = special.rglob(new.name)
            def normalise(path, package, mod_id):
                return path.read_text().replace(f"package {package};", "package TEST;").replace(
                    f'String MOD = "{mod_id}"', 'String MOD = "TEST"')
            self.assertEqual(normalise(new, "bedrockport.generated.singlemob", "bedrock_port_generated"),
                             normalise(old, f'bedrockport.{expected["mod_id"]}', expected["mod_id"]))
        old_asset, = special.rglob("entity/preview.json")
        self.assertEqual(old_asset.read_bytes(), (self.output / MODEL).read_bytes())
        first = snapshot(self.output)
        self.assertEqual(self.convert(), report)
        self.assertEqual(snapshot(self.output), first)

    def test_partial_entity_composes_with_unrelated_planned_content_or_is_rejected_alone(self):
        combo, _ = build_plain(self.root / "combined")
        meal = combo / "meal"
        build_star(meal)
        baseline = self.convert(combo, self.root / "plain")
        self.assertIn("mechanic_probe:star_cracker", {item["id"] for item in baseline["emitted"]})
        mob_root = combo / "hinge"
        shutil.copytree(self.addon, mob_root)
        merged = self.convert(combo)
        self.assertEqual(merged["counts"]["emitted"], baseline["counts"]["emitted"] + 1)
        init = (self.output / INIT).read_text()
        self.assertIn("claylab", init)
        self.assertIn("MechanicMod", init)
        self.assertIn("singlemob.PreviewMod", init)
        for path in ("build.gradle", "settings.gradle"):
            self.assertEqual((self.output / path).read_bytes(), (self.root / "plain" / path).read_bytes())
        # A mob ID conflict must not remove a separately convertible block.
        apply_json(mob_root / BP, lambda data: data["minecraft:entity"]["description"].update(identifier="claylab:tile"))
        report = self.convert(combo)
        self.assertNotIn("entity", {item["type"] for item in report["emitted"]})
        entity, = (item for item in report["inventory"]["entries"] if item["type"] == "entity")
        self.assertIn("ambiguous generated identifier", entity["reason"])
        self.assertEqual(report["counts"]["emitted"], baseline["counts"]["emitted"])
        self.assertNotIn("singlemob.PreviewMod", (self.output / INIT).read_text())
        self.assertNotIn("client", json.loads((self.output / MANIFEST).read_text())["entrypoints"])
        self.assertTrue(MOB_FILES.isdisjoint(snapshot(self.output)))

    def test_rejects_ambiguous_missing_or_active_requirements_and_cleans_old_owned_files(self):
        invalid = {
            "duplicate_entity": ("additional or uncertain entity", lambda root: shutil.copyfile(
                root / BP, root / "bp/entities/duplicate.json")),
            "case_alias_entity": ("additional or uncertain entity", self.add_case_alias),
            "script_in_closure": ("script files are not converted", lambda root: (
                (root / "bp/scripts").mkdir(), (root / "bp/scripts/main.js").write_text("// unknown\n"))),
            "missing_geometry": ("geometry", lambda root: (root / GEOMETRY).unlink()),
            "unknown_component": ("teleport", lambda root: apply_json(root / BP, lambda d:
                d["minecraft:entity"]["components"].update({"minecraft:teleport": {}}))),
            "missing_texture": ("texture", lambda root: (root / SOURCE_TEXTURE).unlink()),
            "authored_spawn": ("spawn rules are not converted", self.add_spawn_rule),
            "duplicate_client": ("expected one exact client entity", lambda root: shutil.copyfile(
                root / CLIENT, root / "rp/entity/alias.json")),
            "conditional_animation": ("unsupported client animation trigger", lambda root: apply_json(root / CLIENT, lambda d:
                d["minecraft:client_entity"]["description"].update(
                    scripts={"animate": [{"slide": "query.is_moving"}]}))),
            "wrong_companion": ("unresolved pack dependency", lambda root: apply_json(root / PACK, lambda d:
                d["dependencies"][0].update(version=[9, 9, 9]))),
        }
        self.convert()
        for name, (reason, mutate) in invalid.items():
            with self.subTest(name=name):
                addon = self.root / name
                shutil.copytree(self.addon, addon)
                mutate(addon)
                report = self.convert(addon)
                self.assertEqual(report["emitted"], [])
                entity_rows = [r for r in report["inventory"]["entries"] if r["type"] == "entity"]
                self.assertTrue(all(row["status"] == "unsupported" for row in entity_rows))
                original, = (r for r in entity_rows if r["source"] == BP)
                self.assertIn(reason, original["reason"])
                self.assertTrue(MOB_FILES.isdisjoint(snapshot(self.output)))
                self.assertFalse((self.output / TEST).exists())
                self.assertNotIn("client", json.loads((self.output / MANIFEST).read_bytes())["entrypoints"])

    @staticmethod
    def add_case_alias(root):
        path = root / "bp/entities/case_alias.json"
        shutil.copyfile(root / BP, path)
        apply_json(path, lambda d: d["minecraft:entity"]["description"].update(identifier="behavior_probe:Hinge"))

    @staticmethod
    def add_spawn_rule(root):
        path = root / "bp/spawn_rules/hinge.json"
        path.parent.mkdir()
        path.write_text(json.dumps({"format_version": "1.8.0", "minecraft:spawn_rules": {
            "description": {"identifier": ENTITY, "population_control": "monster"},
            "conditions": [{}],
        }}))

    def test_second_distinct_entity_is_not_selected_by_input_order(self):
        bp = self.addon / "bp/entities/other.json"
        rp = self.addon / "rp/entity/other.entity.json"
        shutil.copyfile(self.addon / BP, bp)
        shutil.copyfile(self.addon / CLIENT, rp)
        apply_json(bp, lambda d: d["minecraft:entity"]["description"].update(identifier="example:other"))
        apply_json(rp, lambda d: d["minecraft:client_entity"]["description"].update(identifier="example:other"))
        report = self.convert()
        self.assertEqual(report["emitted"], [])
        self.assertEqual([e["status"] for e in report["inventory"]["entries"] if e["type"] == "entity"],
                         ["unsupported", "unsupported"])

    def test_manual_class_and_all_assets_case_aliases_never_mutate_output(self):
        paths = (
            "main/" + JAVA + "PreviewClient.java",
            "MAIN/JAVA/BEDROCKPORT/GENERATED/SINGLEMOB/exacttargetgoal.JAVA",
            "main/" + ASSETS + "textures/entity/preview.png",
            "main/RESOURCES/Assets/BEDROCK_PORT_GENERATED/Entity/Preview.JSON",
            "GENERATED/MAIN/JAVA/BEDROCKPORT/GENERATED/SINGLEMOB/previewmodel.JAVA",
        )
        for i, suffix in enumerate(paths):
            with self.subTest(path=suffix):
                out = self.root / f"conflict-{i}"
                manual = out / "src" / suffix
                manual.parent.mkdir(parents=True)
                manual.write_bytes(b"authored bytes")
                before = snapshot(out)
                self.assertIn("conflicting generated mob path:", self.convert(output=out, ok=False))
                self.assertEqual(snapshot(out), before)

    def test_edited_owned_assets_abort_even_if_conversion_no_longer_wants_them(self):
        self.convert()
        target = self.output / TEXTURE
        raw = target.read_bytes()
        target.write_bytes(raw + b"an authored edit")
        (self.addon / CLIENT).unlink()
        before = snapshot(self.output)
        self.assertIn("generated file changed", self.convert(ok=False))
        self.assertEqual(snapshot(self.output), before)
        target.write_bytes(raw)
        self.convert()
        self.assertFalse(target.exists())

    def test_dropping_mob_preserves_manual_source_when_no_longer_shadowing(self):
        self.convert()
        manual = self.output / "src/main" / JAVA / "PreviewClient.java"
        manual.parent.mkdir(parents=True)
        manual.write_bytes(b"// independent authored client source")
        (self.addon / CLIENT).unlink()
        self.convert()
        self.assertEqual(manual.read_bytes(), b"// independent authored client source")
        self.assertTrue(MOB_FILES.isdisjoint(snapshot(self.output)))
