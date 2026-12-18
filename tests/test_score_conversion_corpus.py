import json
from pathlib import Path
import tempfile
import unittest

from tools.score_conversion_corpus import RESOURCES, Target, grade


class ConversionCorpusTests(unittest.TestCase):
    target = Target("features/root.json", "data/demo/worldgen/feature/root.json",
                    ("features", 0, "feature"), "demo:leaf")

    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.project = Path(scratch.name)

    def write(self, name, value):
        path = self.project / RESOURCES / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")

    def report(self, *, detected=True, emitted=True, category="manual"):
        entry = {"pack_uuid": "fixture", "source": self.target.source, "type": "world_feature",
                 "id": "demo:root", "status": "planned" if emitted else "unsupported",
                 "compatibility": category}
        return {"inventory": {"entries": [entry] if detected else []},
                "emitted": [{"id": "demo:root", "type": "world_feature"}] if emitted else []}

    def row(self, report, target=None):
        return grade(report, self.project, [target or self.target])["named_targets"][0]

    def test_empty_scaffold_does_not_prove_feature(self):
        self.write("fabric.mod.json", {"id": "demo"})
        r = self.row(self.report())
        self.assertEqual((r["reported_emitted"], r["field_witness"], r["witness_counted"]),
                         (True, "missing", False))

    def test_semantic_mutation_fails_despite_correct_filename(self):
        self.write(self.target.artifact, {"features": [{"feature": "demo:wrong"}]})
        r = self.row(self.report())
        self.assertEqual((r["field_witness"], r["witness_counted"]), ("mismatch", False))

    def test_manual_can_emit_without_promising_full_support(self):
        self.write(self.target.artifact, {"features": [{"feature": "demo:leaf"}]})
        r = self.row(self.report())
        self.assertEqual((r["compatibility"], r["witness_counted"]), ("manual", True))

    def test_file_match_without_emission_or_detection_is_not_credited(self):
        self.write(self.target.artifact, {"features": [{"feature": "demo:leaf"}]})
        for detected in (True, False):
            r = self.row(self.report(detected=detected, emitted=False, category="unsupported"))
            self.assertEqual((r["inventory_detected"], r["field_witness"], r["witness_counted"]),
                             (detected, "matched", False))

    def test_report_without_oracle_does_not_prove_gameplay(self):
        r = self.row(self.report(), Target(self.target.source))
        self.assertEqual((r["field_witness"], r["witness_counted"]), ("not_instrumented", False))

    def test_inconsistent_report_or_ambiguous_path_aborts(self):
        bad = self.report()
        bad["emitted"] = []
        with self.assertRaisesRegex(ValueError, "do not match"):
            self.row(bad)
        other = self.report()
        entry = dict(other["inventory"]["entries"][0], pack_uuid="other")
        other["inventory"]["entries"].append(entry)
        other["emitted"] *= 2
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            self.row(other)
