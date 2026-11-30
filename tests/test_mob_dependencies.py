"""Public generate-mob resolution against the original Trail Finch fixture."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from tests.test_behavior_native import ENTITY_ID, trail_fixture
from tests.test_entity_native import ANIMATIONS, CLIP_ID, GEOMETRY, GEOMETRY_ID, TEXTURE, _json

CLIENT = "resources/entity/finch.entity.json"
MODEL = "resources/models/entity/finch.geo.json"
ANIMATION = "resources/animations/finch.animation.json"


class MobDependencyTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.source = trail_fixture(self.root / "input")
        self.output = self.root / "project"
        self.client = json.loads((self.source / CLIENT).read_bytes())
        self.description = self.client["minecraft:client_entity"]["description"]

    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-B", "-m", "bedrock_port", *args],
                              capture_output=True, text=True, check=False)

    def generate(self, *args, source=None, output=None):
        return self.run_cli("generate-mob", str(source or self.source), str(output or self.output),
                            "--entity", ENTITY_ID, *args)

    @staticmethod
    def snapshot(root):
        return {p.relative_to(root).as_posix(): p.read_bytes() if p.is_file() else None
                for p in root.rglob("*")}

    def reject(self, reason, *args):
        before = self.snapshot(self.root)
        result = self.generate(*args)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (1, "", f"error: {reason}\n"))
        self.assertEqual(self.snapshot(self.root), before)

    def report(self, *args, source=None, output=None):
        before = self.snapshot(self.source)
        source_bytes = source.read_bytes() if source else None
        result = self.generate(*args, source=source, output=output)
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(result.stdout, json.dumps(report, indent=2, sort_keys=True) + "\n")
        self.assertEqual(self.snapshot(self.source), before)
        if source:
            self.assertEqual(source.read_bytes(), source_bytes)
        self.assertEqual((report["status"], report["entity_id"], report["client_validation"]),
                         ("generated", ENTITY_ID, "not_run"))
        return report

    def write_client(self, **changes):
        self.description.update(changes)
        _json(self.source, CLIENT, self.client)

    def other_pack(self):
        manifest = json.loads((self.source / "resources/manifest.json").read_bytes())
        manifest["header"]["uuid"] = "8eb93973-c138-4ee2-b104-53164c0c6002"
        _json(self.source, "other/manifest.json", manifest)
        return self.source / "other"

    def test_default_binding_resolves_without_options_and_reports_actual_sources(self):
        self.write_client(textures={"default": TEXTURE.removesuffix(".png")})
        report = self.report()
        self.assertEqual((report["animation_policy"], report["clip"]), ("static", None))
        binding = report["binding"]
        self.assertEqual((binding["geometry_id"], binding["texture_path"], binding["animations"], binding["animate"]),
                         (GEOMETRY_ID, TEXTURE, {"walk": CLIP_ID}, []))
        self.assertEqual(report["selection"]["animation"], "no scripts.animate trigger; declared aliases are not played")
        resource_uuid = json.loads((self.source / "resources/manifest.json").read_bytes())["header"]["uuid"]
        for row, path in ((binding, CLIENT), (report["geometry"], MODEL),
                          (report["texture"], f"resources/{TEXTURE}")):
            self.assertEqual((row["pack_uuid"], row["source_sha256"]),
                             (resource_uuid, sha256((self.source / path).read_bytes()).hexdigest()))
        path = "behavior/entities/finch.json"
        self.assertEqual((report["source"], report["source_sha256"]),
                         (path, sha256((self.source / path).read_bytes()).hexdigest()))
        self.assertEqual((binding["source"], report["geometry"]["source"], report["texture"]["source"]),
                         (CLIENT, MODEL.removeprefix("resources/"), TEXTURE))
        self.assertEqual(next(self.output.rglob("preview.png")).read_bytes(), (self.source / "resources" / TEXTURE).read_bytes())

    def test_unconditional_trigger_uses_age_even_with_geometry_override_and_archive(self):
        self.write_client(scripts={"animate": ["walk"]})
        archive = self.root / "input.mcaddon"
        with ZipFile(archive, "w") as addon:
            for path in self.source.rglob("*"):
                if path.is_file():
                    addon.write(path, path.relative_to(self.source).as_posix())
        report = self.report("--geometry", GEOMETRY_ID, source=archive)
        self.assertEqual((report["animation_policy"], report["clip"]["id"], report["binding"]["animate"]),
                         ("entity_age", CLIP_ID, ["walk"]))
        self.assertEqual(report["selection"], {
            "geometry": "explicit match to client default geometry", "texture": "client default texture",
            "animation": "unconditional scripts.animate alias 'walk'; playback follows entity age",
        })
        self.assertEqual(report["clip"]["source_sha256"], sha256((self.source / ANIMATION).read_bytes()).hexdigest())
        model_java = next(self.output.rglob("PreviewModel.java")).read_text(encoding="utf-8")
        self.assertIn("double time = life;", model_java)
        self.assertNotIn("state.walkAnimationSpeed", model_java)
        self.assertIsNotNone(json.loads(next(self.output.rglob("preview.json")).read_bytes())["clip"])

    def test_explicit_locomotion_reports_retiming_instead_of_claiming_source_parity(self):
        self.write_client(scripts={"animate": ["walk"]})
        report = self.report("--geometry", GEOMETRY_ID, "--texture", TEXTURE, "--clip", CLIP_ID)
        self.assertEqual((report["animation_policy"], report["clip"]["id"]), ("locomotion_loop", CLIP_ID))
        self.assertEqual(report["selection"]["animation"],
                         "explicit --clip uses native walk progress instead of the unconditional scripts.animate trigger")
        self.assertIn("state.walkAnimationSpeed", next(self.output.rglob("PreviewModel.java")).read_text(encoding="utf-8"))
        self.reject("entity generation requires a new output directory")

    def test_explicit_binding_precedes_native_validation_but_asset_loading_follows_it(self):
        path = "behavior/entities/finch.json"
        entity = json.loads((self.source / path).read_bytes())
        entity["minecraft:entity"]["components"]["minecraft:health"] = {"value": 16}
        _json(self.source, path, entity)
        self.reject(f"{ENTITY_ID}: geometry and texture must match the linked client entity",
                    "--geometry", GEOMETRY_ID, "--texture", "textures/entity/unbound.png")

        (self.source / MODEL).write_bytes(b"not a valid model")
        self.reject(f"{ENTITY_ID}: minecraft:health requires max and does not support min",
                    "--geometry", GEOMETRY_ID, "--texture", TEXTURE)

    def test_conditional_and_controller_bindings_cannot_be_omitted_or_overridden(self):
        self.write_client(scripts={"animate": [{"walk": "query.is_moving"}]})
        for options in ((), ("--geometry", GEOMETRY_ID, "--texture", TEXTURE, "--clip", CLIP_ID)):
            with self.subTest(options=options):
                self.reject(f"{ENTITY_ID}: unsupported client animation trigger", *options)
        self.write_client(scripts={"animate": ["walk"]}, animations={"walk": "controller.animation.finch"})
        self.reject(f"{ENTITY_ID}: unsupported client animation bindings")
        self.write_client(animations={"walk": CLIP_ID}, render_controllers=["controller.render.finch"])
        self.reject(f"{ENTITY_ID}: unsupported client entity description")

    def test_duplicate_bindings_and_assets_are_not_resolved_by_order(self):
        self.write_client(animations={"walk": CLIP_ID, "WALK": CLIP_ID})
        self.reject(f"{ENTITY_ID}: ambiguous client animation aliases")
        self.write_client(animations={"walk": CLIP_ID}, scripts={"animate": ["walk"]})
        for duplicate, document, error in (
            ("resources/entity/duplicate.json", self.client,
             f"{ENTITY_ID}: expected one exact client entity in the linked resource pack"),
            ("resources/models/duplicate.json", GEOMETRY,
             f"duplicate geometry {GEOMETRY_ID!r}: resources:models/duplicate.json, resources:models/entity/finch.geo.json"),
            ("resources/animations/duplicate.json", {"format_version": "1.8.0", "animations": {
                CLIP_ID.upper(): deepcopy(ANIMATIONS["animations"][CLIP_ID]),
            }}, f"duplicate clip {CLIP_ID!r}: resources:animations/duplicate.json, resources:animations/finch.animation.json"),
        ):
            with self.subTest(duplicate=duplicate):
                _json(self.source, duplicate, document)
                self.reject(error)
                (self.source / duplicate).unlink()

    def test_assets_missing_from_linked_pack_are_not_borrowed(self):
        self.write_client(scripts={"animate": ["walk"]})
        other = self.other_pack()
        for kind, path, key in (("geometry", MODEL, GEOMETRY_ID), ("texture", f"resources/{TEXTURE}", TEXTURE),
                                ("clip", ANIMATION, CLIP_ID)):
            with self.subTest(kind=kind):
                local = self.source / path
                foreign = other / path.removeprefix("resources/")
                foreign.parent.mkdir(parents=True, exist_ok=True)
                local.rename(foreign)
                self.reject(f"{kind} {key!r} not found in resource packs")
                foreign.rename(local)
