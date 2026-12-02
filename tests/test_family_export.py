"""Public grouped-artifact tests with authored resource-pack controls."""
from hashlib import sha256
import json
from pathlib import Path
from unittest.mock import patch

from bedrock_port.family_export import export_family
from bedrock_port.reader import InputError
from tests.fixtures import _bytes, _uuid
from tests.test_entity_export import ExportFixture, geometry, models, synthetic_plate


class FamilyExportTests(ExportFixture):
    def write_models(self):
        self.resources["models/good.json"] = models(geometry("geometry.good"))
        self.resources["models/plate.json"] = synthetic_plate()
        self.resources["models/plate.json"]["minecraft:geometry"][0]["item_display_transforms"] = {
            "gui": {"fit_to_frame": False, "translation": [0, 0.25, 0]}}
        self.resources["models/mixed.json"] = models(geometry("geometry.invalid", size="bad"),
                                                   geometry("geometry.Clash"), geometry("geometry.clash"),
                                                   geometry("geometry.evil:escape"))
        self.resources["models/legacy.json"] = {"format_version": "1.8.0", "geometry.legacy": {}}
        self.directory()

    def export(self, *, ids=(), output=None, family="model"):
        output = output if output is not None else self.output
        before = self.snapshot(self.source)
        try:
            return export_family(self.source, output, family, ids=ids)
        finally:
            self.assertEqual(self.snapshot(self.source), before)

    def test_all_candidates_with_stable_manifest_and_standalone_bytes(self):
        self.write_models()
        report = self.export()
        files = self.snapshot(self.output)
        self.assertEqual(set(files), {"family-export-manifest.json", "geometry.good.json", "geometry.synthetic_plate.json"})
        self.assertEqual(json.loads(files["family-export-manifest.json"]), report)
        self.assertEqual((report["family"], report["status"], report["requested"], report["unmatched"],
                          report["runtime_validation"], report["parity"]),
                         ("model", "partial", [], [], "not_run", "not_verified"))
        self.assertEqual([(group["id"], group["status"]) for group in report["groups"]], [
            ("geometry.good", "preserved"), ("geometry.legacy", "omitted"), ("geometry.invalid", "rejected"),
            ("geometry.Clash", "omitted"), ("geometry.clash", "omitted"), ("geometry.evil:escape", "rejected"),
            ("geometry.synthetic_plate", "manual"),
        ])
        good, legacy, invalid, first, second, unsafe, plate = report["groups"]
        self.assertEqual((good["source"], good["entry"], good["pack_uuid"], good["source_sha256"]),
                         ("models/good.json", "minecraft:geometry[0]", _uuid(102),
                          sha256(_bytes(self.resources["models/good.json"])).hexdigest()))
        self.assertEqual(good["resources"], [{"entry": "minecraft:geometry[0]", "status": "preserved",
                                              "output": "geometry.good.json",
                                              "sha256": sha256(files["geometry.good.json"]).hexdigest()}])
        self.assertEqual([group["resources"][0]["reason"] for group in (legacy, invalid, first, second, unsafe)], [
            "legacy geometry is unsupported", "minecraft:geometry[0].bones[0].cubes[0].size: expected an array of length 3",
            "conflicting export identifier", "conflicting export identifier", "unsafe export identifier",
        ])
        self.assertEqual(plate["resources"][1:], [{"entry": "minecraft:geometry[0].item_display_transforms.gui",
                                                  "status": "manual",
                                                  "reason": "GUI item display transforms are not translated"}])
        keys = [group["key"] for group in report["groups"]]
        self.assertEqual(len(set(keys)), len(keys))
        standalone = self.root / "standalone"
        self.cli("export-models", output=standalone)
        self.assertEqual(self.snapshot(standalone), {key: value for key, value in files.items()
                                                     if key != "family-export-manifest.json"})
        repeated = self.root / "repeat"
        self.assertEqual(self.export(output=repeated), report)
        self.assertEqual(self.snapshot(repeated), files)

    def test_mixed_document_reports_rejection_at_original_entry(self):
        path = "models/mixed.json"
        doc = self.resources[path] = models(geometry("geometry.good"), geometry("geometry.bad", size=[-1, 2, 3]),
                                            geometry("geometry.transform"))
        doc["format_version"] = "1.26.0"
        doc["minecraft:geometry"][2]["item_display_transforms"] = {"gui": {"translation": "invalid"}}
        self.directory()
        entry = "minecraft:geometry[1]"
        reason = f"{entry}.bones[0].cubes[0].size[0]: expected a finite integer in [0, 1048576]"
        report = self.export()
        files = self.snapshot(self.output)
        self.assertEqual(set(files), {"family-export-manifest.json", "geometry.good.json"})
        manifest = json.loads(files["family-export-manifest.json"])
        self.assertEqual(manifest, report)
        self.assertEqual(manifest["status"], "partial")
        good, bad, transform = manifest["groups"]
        self.assertEqual((good["id"], good["entry"], good["status"]), ("geometry.good", "minecraft:geometry[0]", "preserved"))
        self.assertEqual((bad["id"], bad["source"], bad["entry"], bad["status"]),
                         ("geometry.bad", path, entry, "rejected"))
        self.assertEqual(bad["resources"], [{"entry": entry, "status": "rejected", "reason": reason}])
        transform_entry = "minecraft:geometry[2]"
        self.assertEqual((transform["id"], transform["entry"], transform["status"]),
                         ("geometry.transform", transform_entry, "rejected"))
        self.assertEqual(transform["resources"], [{"entry": transform_entry, "status": "rejected",
                                                  "reason": f"{transform_entry}.item_display_transforms.gui.translation: "
                                                            "expected an array of length 3"}])
        standalone = self.root / "standalone"
        provenance = {"source": path, "pack_uuid": _uuid(102), "source_sha256": sha256(_bytes(doc)).hexdigest()}
        self.assertEqual(self.cli("export-models", output=standalone)["rejected"], [
            dict(provenance, id="geometry.bad", entry=entry, reason=reason),
            dict(provenance, id="geometry.transform", entry=transform_entry,
                 reason=f"{transform_entry}: unsupported field 'item_display_transforms'"),
        ])
        self.assertEqual(self.snapshot(standalone), {"geometry.good.json": files["geometry.good.json"]})

    def test_no_eligible_output_for_all_omitted_or_unmatched_selection(self):
        self.write_models()
        for ids, unmatched, expected in (
            (("geometry.Clash", "geometry.legacy"), [], ["geometry.legacy", "geometry.Clash"]),
            (("geometry.absent",), ["geometry.absent"], []),
        ):
            with self.subTest(ids=ids):
                report = self.export(ids=ids)
                self.assertEqual((report["status"], report["requested"], report["unmatched"]),
                                 ("no_artifacts", sorted(ids), unmatched))
                self.assertEqual([(group["id"], group["status"], group["resources"][0]["status"])
                                  for group in report["groups"]], [(name, "omitted", "omitted") for name in expected])
                self.assertFalse(self.output.exists())

    def test_selected_complete_and_mixed_groups(self):
        self.write_models()
        complete = self.export(ids=("geometry.good", "geometry.good"))
        self.assertEqual((complete["status"], complete["requested"], complete["unmatched"]),
                         ("prepared", ["geometry.good"], []))
        self.assertEqual(set(self.snapshot(self.output)), {"family-export-manifest.json", "geometry.good.json"})
        mixed_root = self.root / "mixed"
        ids = ("geometry.legacy", "geometry.absent", "geometry.good")
        mixed = self.export(ids=ids, output=mixed_root)
        self.assertEqual((mixed["status"], mixed["requested"], mixed["unmatched"]),
                         ("partial", sorted(ids), ["geometry.absent"]))
        self.assertEqual([(group["id"], group["status"]) for group in mixed["groups"]],
                         [("geometry.good", "preserved"), ("geometry.legacy", "omitted")])
        self.assertEqual(set(self.snapshot(mixed_root)), {"family-export-manifest.json", "geometry.good.json"})

    def test_unreadable_candidate_keeps_ambiguity_explicit(self):
        self.resources["models/good.json"] = models(geometry("geometry.good"))
        self.resources["models/unreadable.json"] = "{"
        self.directory()
        report = self.export(ids=("geometry.good",))
        self.assertEqual((report["status"], report["unmatched"]), ("no_artifacts", []))
        good, unknown = report["groups"]
        self.assertEqual((good["status"], good["resources"][0]["reason"]),
                         ("omitted", "model ID uniqueness is unverified: resource declarations could not be read"))
        self.assertEqual((unknown["id"], unknown["source"], unknown["status"]),
                         (None, "models/unreadable.json", "rejected"))
        self.assertIn("invalid JSON", unknown["resources"][0]["reason"])
        self.assertFalse(self.output.exists())

    def test_staging_failure_leaves_no_partial_destination(self):
        self.write_models()
        original_open = Path.open

        def fail_last_artifact(path, mode="r", *args, **kwargs):
            if path.name == "geometry.synthetic_plate.json" and mode == "xb":
                raise OSError("controlled staging failure")
            return original_open(path, mode, *args, **kwargs)

        root = self.root / "new-parent" / "export"
        before = self.snapshot(self.root)
        with patch.object(Path, "open", fail_last_artifact), self.assertRaisesRegex(OSError, "controlled staging failure"):
            self.export(output=root)
        self.assertEqual(self.snapshot(self.root), before)
        self.assertFalse(root.parent.exists())

    def test_unsafe_or_existing_destinations_and_invalid_selections_never_write(self):
        self.write_models()
        existing = self.root / "existing"
        existing.mkdir()
        (existing / "keep.txt").write_text("keep", encoding="utf-8")
        host = self.root / "host"
        host.mkdir()
        (host / "fabric.mod.json").write_bytes(b'{"id":"control"}')
        for output, family, ids, message in (
            (existing, "model", (), "requires a new output directory"),
            (self.source / "nested", "model", (), "input and output must not overlap"),
            (host / "nested", "model", (), "family export must not be inside a Fabric project"),
            (self.root / "con" / "nested", "model", (), "unsafe path"),
            (self.output, "recipe", (), "unsupported artifact family: 'recipe'"),
            (self.output, "model", ("namespace:plate",), "unsafe --id: 'namespace:plate'"),
        ):
            with self.subTest(output=output, family=family, ids=ids):
                before = self.snapshot(self.root), output.exists()
                with self.assertRaisesRegex(InputError, message):
                    self.export(ids=ids, output=output, family=family)
                self.assertEqual((self.snapshot(self.root), output.exists()), before)
