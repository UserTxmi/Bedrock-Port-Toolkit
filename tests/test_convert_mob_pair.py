"""One ordinary project for exactly two complete, independent static mobs."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from zipfile import ZipFile

from bedrock_port.mob_fragment import MobFragment, fragment_files, mob_layout, mob_paths
from bedrock_port.reader import InputError
from tests import test_convert as ordinary
from tests.mob_pair_fixture import IDS, VARIANTS, build
from tests.test_convert_mob import BP, CLIENT, INIT, MANIFEST, MODEL, PREVIEW_MARKER, ROOT, TEXTURE, apply_json

FINCH_BP = "finch/behavior/entities/finch.json"
FINCH_CLIENT = "finch/resources/entity/finch.entity.json"


class MobPairTests(unittest.TestCase):
    cli = ordinary.ConvertTests.cli
    convert = ordinary.ConvertTests.convert

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = build(self.root / "bundle")
        self.output = self.root / "converted"

    def project_pair(self):
        return self.convert(self.source, self.output)

    def failed_pair(self, source, out):
        result = self.convert(source, out)
        self.assertEqual(result["emitted"], [])
        self.assertTrue(all(row.get("reason") for row in result["inventory"]["entries"] if row["type"] == "entity"))
        return result

    @staticmethod
    def paired_paths(identifier):
        paths, _ = mob_paths(identifier, paired=True)
        return {ROOT + p for p in paths}

    def test_two_original_ids_one_manifest_both_models_and_texture_bytes(self):
        report = self.project_pair()
        self.assertEqual(report["counts"], {"planned": 2, "emitted": 2, "unsupported": 6})
        rows = {row["id"]: row for row in report["inventory"]["entries"] if row["type"] == "entity"}
        self.assertEqual(set(rows), set(IDS))
        self.assertEqual({(r["compatibility"], r["data"]["animation_policy"], r["data"]["composition"],
                           r["data"]["runtime_validation"]) for r in rows.values()},
                         {("manual", "static", "two_independent_static_mobs", "not_run")})
        self.assertFalse((self.output / PREVIEW_MARKER).exists())
        packages = [mob_layout(id_, paired=True)[0] for id_ in IDS]
        self.assertEqual(json.loads((self.output / MANIFEST).read_bytes())["entrypoints"],
                         {"main": ["bedrockport.generated.GeneratedMod"],
                          "client": [f"{package}.PreviewClient" for package in packages]})
        all_init = (self.output / INIT).read_text().splitlines()
        self.assertEqual([line for line in all_init if "PreviewMod" in line],
                         [f"        new {package}.PreviewMod().onInitialize();" for package in packages])
        textures, models = set(), set()
        for id_, source_dir in zip(IDS, VARIANTS):
            singleton = self.root / f"single-{source_dir}"
            self.convert(self.source / source_dir, singleton)
            package, namespace = mob_layout(id_, paired=True)
            pair_model = self.output / f"{ROOT}resources/assets/{namespace}/entity/preview.json"
            pair_texture = self.output / f"{ROOT}resources/assets/{namespace}/textures/entity/preview.png"
            models.add(pair_model.read_bytes())
            textures.add(pair_texture.read_bytes())
            self.assertEqual(pair_model.read_bytes(), (singleton / MODEL).read_bytes())
            self.assertEqual(pair_texture.read_bytes(), (singleton / TEXTURE).read_bytes())
            java = self.output / ROOT / f"java/{package.replace('.', '/')}/PreviewMod.java"
            self.assertIn('Identifier.fromNamespaceAndPath("' + '", "'.join(id_.split(":")) + '")', java.read_text())
            ns, name = id_.split(":")
            self.assertTrue((self.output / f"{ordinary.INSTANCES}/entity/{ns}/{name}.json").is_file())
            self.assertTrue(all((self.output / p).is_file() for p in self.paired_paths(id_)))
        self.assertEqual((len(models), len(textures)), (2, 2))

    def test_archive_order_and_reconversion_are_invariant(self):
        paths = sorted(path for path in self.source.rglob("*") if path.is_file())
        snapshots = []
        for reverse in (False, True):
            archive = self.root / f"pair-{reverse}.mcaddon"
            with ZipFile(archive, "w") as z:
                for p in reversed(paths) if reverse else paths:
                    z.write(p, p.relative_to(self.source))
            report = self.convert(archive, self.output)
            snapshots.append((report, ordinary.snapshot(self.output)))
        self.assertEqual(snapshots[0], snapshots[1])

    def test_incomplete_or_unsupported_companion_does_not_leave_a_singleton(self):
        cases = (
            ("active", lambda root: apply_json(root / "hinge" / CLIENT, lambda d:
                d["minecraft:client_entity"]["description"].update(scripts={"animate": ["slide"]}))),
            ("unknown_component", lambda root: apply_json(root / FINCH_BP, lambda d:
                d["minecraft:entity"]["components"].update({"minecraft:teleport": {}}))),
            ("mismatch", lambda root: apply_json(root / FINCH_CLIENT, lambda d:
                d["minecraft:client_entity"]["description"].update(identifier="trail_lab:wrong"))),
            ("no_texture", lambda root: (root / "finch/resources/textures/entity/atlas_finch.png").unlink()),
            ("ascii_alias", lambda root: apply_json(root / FINCH_BP, lambda d:
                d["minecraft:entity"]["description"].update(identifier="behavior_probe:Hinge"))),
            ("third_broken", lambda root: (root / "hinge/bp/entities/unknown.json").write_text("{")),
            ("unsafe_family", lambda root: apply_json(root / FINCH_BP, lambda d:
                d["minecraft:entity"]["components"].update({"minecraft:type_family": {"family": ["cow"]}}))),
            ("wrong_link", lambda root: apply_json(root / "finch/behavior/manifest.json", lambda d:
                d["dependencies"][0].update(version=[9, 9, 9]))),
        )
        for name, mutate in cases:
            with self.subTest(name=name):
                pack = build(self.root / name)
                mutate(pack)
                self.failed_pair(pack, self.root / (name + "-out"))

    def test_no_unrelated_client_reference_or_scripts_allowed_in_pair(self):
        other = self.source / "finch/resources/entity/extra.json"
        shutil.copyfile(self.source / FINCH_CLIENT, other)
        apply_json(other, lambda d: d["minecraft:client_entity"]["description"].update(identifier="trail_lab:extra"))
        self.failed_pair(self.source, self.output)
        other.unlink()
        script = self.source / "hinge/bp/scripts/inert.js"
        script.parent.mkdir()
        script.write_text("// inert fixture, never execute")
        self.failed_pair(self.source, self.output)

    def test_valid_fragment_cannot_reuse_other_registry_ids_paths(self):
        a, b = IDS
        required, _ = mob_paths(a, paired=True)
        with self.assertRaisesRegex(InputError, "invalid native mob fragment"):
            fragment_files(MobFragment(b, tuple((path, b"wrong member") for path in sorted(required))), b, paired=True)
        with self.assertRaisesRegex(InputError, "invalid native mob fragment"):
            fragment_files(MobFragment(a, tuple((path, b"wrong singleton") for path in sorted(required))), a)

    def test_single_pair_single_retracts_owned_assets_and_keeps_manual_files(self):
        single = self.source / "hinge"
        before = self.convert(single, self.output)
        snapshot = ordinary.snapshot(self.output)
        manual = self.output / "src/main/resources/private-note.txt"
        manual.parent.mkdir(parents=True, exist_ok=True)
        manual.write_bytes(b"user-owned")
        self.project_pair()
        self.assertFalse((self.output / MODEL).exists())
        self.assertTrue(all((self.output / p).is_file() for m in IDS for p in self.paired_paths(m)))
        self.assertEqual(self.convert(single, self.output), before)
        current = ordinary.snapshot(self.output)
        self.assertEqual({k: v for k, v in current.items() if k != "src/main/resources/private-note.txt"}, snapshot)
        self.assertEqual(manual.read_bytes(), b"user-owned")

    def test_manual_casefold_alias_does_not_allow_a_partial_write(self):
        registrar = next(path for path in self.paired_paths(IDS[1]) if path.endswith("/PreviewMod.java"))
        manual = self.output / registrar.replace(ROOT, "src/main/").replace("PreviewMod.java", "previewmod.java")
        manual.parent.mkdir(parents=True)
        manual.write_bytes(b"user-owned Java alias")
        before = ordinary.snapshot(self.output)
        result = self.cli("convert", self.source, self.output)
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn("conflicting generated mob path", result.stderr)
        self.assertEqual(ordinary.snapshot(self.output), before)

    def test_forged_complete_layout_and_ledger_from_different_digest_refused(self):
        self.project_pair()
        true_package, true_ns = mob_layout(IDS[1], paired=True)
        false_package, false_ns = mob_layout("trail_lab:forged", paired=True)
        original = json.loads((self.output / ordinary.LEDGER).read_bytes())
        ledger = original["files"]
        # Move a full group and even redefine its package, asset namespace and
        # outer references. Only the original source registration ID stays.
        # A syntax-only path/digest allowlist could be fooled.
        for path in sorted(ledger.copy()):
            alternate = (path.replace(true_package.replace(".", "/"), false_package.replace(".", "/"))
                         .replace(true_ns, false_ns))
            if alternate != path or path in (INIT, MANIFEST):
                old = self.output / path
                raw = old.read_bytes()
                if path.endswith((".json", ".java")):
                    raw = raw.replace(true_package.encode(), false_package.encode()).replace(
                        true_ns.encode(), false_ns.encode())
                ledger.pop(path)
                ledger[alternate] = sha256(raw).hexdigest()
                old.unlink()
                target = self.output / alternate
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(raw)
        (self.output / ordinary.LEDGER).write_text(json.dumps(original), encoding="utf-8")
        before = ordinary.snapshot(self.output)
        result = self.cli("convert", self.source / "hinge", self.output)
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn("invalid generated ownership manifest", result.stderr)
        self.assertEqual(ordinary.snapshot(self.output), before)

    def test_modified_face_or_unowned_name_blocks_retraction(self):
        self.project_pair()
        target = next(path for path in self.paired_paths(IDS[1]) if path.endswith("/preview.png"))
        (self.output / target).write_bytes(b"not original")
        before = ordinary.snapshot(self.output)
        result = self.cli("convert", self.source / "hinge", self.output)
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn("generated file changed", result.stderr)
        self.assertEqual(ordinary.snapshot(self.output), before)
