"""Public-CLI controls for the optional static evidence notes."""
import json
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tests.fixtures import build, _uuid
from tests.test_report_fixture_portability import _edge, _finding
from tools.report_fixture_portability import build_report


class EvidenceNotesTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.source, _ = build(scratch.name)

    def edit(self, relative, change):
        path = self.source / relative
        doc = json.loads(path.read_bytes())
        change(doc)
        path.write_text(json.dumps(doc), encoding="utf-8")

    def run_cli(self, module, *args, source=None):
        return subprocess.run(
            [sys.executable, "-B", "-m", module, *args, "--",
             str(self.source if source is None else source)],
            capture_output=True, text=True, encoding="utf-8", check=False)

    def cli(self, *args):
        proc = self.run_cli("tools.report_fixture_portability", *args)
        self.assertEqual((proc.returncode, proc.stderr), (0, ""))
        return proc.stdout

    def assert_cli_reference(self):
        commands = (("inspect",), ("inspect", "--unified", "--details"), ("plan-port", "--details"))
        documents = []
        for args in commands:
            proc = self.run_cli("bedrock_port", *args)
            self.assertEqual((proc.returncode, proc.stderr), (0, ""))
            documents.append(json.loads(proc.stdout))
        for notes in (False, True):
            with self.subTest(evidence_notes=notes):
                expected = build_report(*documents, evidence_notes=notes)
                args = ("--evidence-notes",) if notes else ()
                self.assertEqual(self.cli(*args), json.dumps(expected, ensure_ascii=True,
                                                             indent=2, sort_keys=True) + "\n")

    @staticmethod
    def recipe(report):
        return next(row for row in report["findings"] if row["id"] == "claylab:tile_recipe")

    def test_first_diagnostic_is_not_a_claim_about_the_second_blocker(self):
        item_path = "Logic/items/minerals/chip.json"
        block_path = "Logic/blocks/tile.json"
        self.edit(item_path, lambda doc: doc["minecraft:item"]["components"].update({"tag:keep": {}}))
        self.edit(block_path, lambda doc: doc["minecraft:block"]["components"].update({"tag:other": {}}))

        self.assert_cli_reference()
        plain = json.loads(self.cli())
        self.assertNotIn("whole_pack_notes", plain)
        self.assertNotIn("other_referenced_non_emitting_entries", self.recipe(plain))
        raw = self.cli("--evidence-notes")
        self.assertEqual(self.cli("--evidence-notes"), raw)
        rich = json.loads(raw)
        self.assertEqual(plain["counts"], rich["counts"])
        self.assertEqual(rich["counts"], {"direct": 2, "dependent": 1, "unknown": 0,
                                         "legacy_no_emission_entries": 3})
        self.assertEqual(rich["whole_pack_notes"], {})
        row = self.recipe(rich)
        tile = next(r for r in rich["findings"] if r["id"] == "claylab:tile")
        self.assertEqual(row["converter_reason"], "unresolved recipe item: claylab:chip")
        self.assertEqual(row["dependency"]["referenced_id"], "claylab:chip")
        self.assertEqual(row["other_referenced_non_emitting_entries"],
                         [{"node_key": tile["node_key"], "referenced_id": "claylab:tile",
                           "evidence_fields": ["result"]}])

        # Only repairing the first definition reveals the second actual error.
        self.edit(item_path, lambda doc: doc["minecraft:item"]["components"].pop("tag:keep"))
        row = self.recipe(json.loads(self.cli("--evidence-notes")))
        self.assertEqual(row["dependency"]["referenced_id"], "claylab:tile")
        self.assertNotIn("other_referenced_non_emitting_entries", row)
        self.edit(block_path, lambda doc: doc["minecraft:block"]["components"].pop("tag:other"))
        self.assertEqual(json.loads(self.cli("--evidence-notes"))["findings"], [])

    def test_inherited_script_blocker_is_not_erased_by_individual_eligibility(self):
        self.edit("Art/Nested/manifest.json", lambda doc: doc["modules"].append({
            "type": "script", "uuid": _uuid(190), "version": [1, 0, 0], "entry": "scripts/main.js",
        }))
        self.assert_cli_reference()
        plain = json.loads(self.cli())
        rich = json.loads(self.cli("--evidence-notes"))
        self.assertEqual(rich["counts"], plain["counts"])
        chip = next(r for r in rich["findings"] if r["id"] == "claylab:chip")
        self.assertIsNotNone(chip["node_key"])
        self.assertEqual(chip["converter_reason"], "unsupported manifest module: script")
        self.assertEqual(chip["individual_eligibility"]["basis"], "declarative_only")
        self.assertNotIn("individual_eligibility", next(r for r in plain["findings"] if r["id"] == chip["id"]))
        pack = rich["whole_pack_notes"][chip["pack_uuid"]]
        self.assertEqual(pack["script_blockers"], [{"pack_uuid": _uuid(102),
                                                  "reason": "unsupported manifest module: script"}])
        self.assertEqual((pack["script_side_effects"], pack["parity"]), ("unknown", "not_verified"))
        self.assertEqual(rich["validation"]["native"], "not_run")

    def test_bad_pack_preserves_inspect_diagnostic_without_success_output(self):
        source = self.source.parent / "bad.mcaddon"
        source.write_bytes(b"not a Bedrock archive")
        expected = self.run_cli("bedrock_port", "inspect", source=source)
        self.assertEqual((expected.returncode, expected.stdout), (1, ""))
        self.assertTrue(expected.stderr.startswith("error: "))
        for flags in ((), ("--evidence-notes",)):
            with self.subTest(flags=flags):
                actual = self.run_cli("tools.report_fixture_portability", *flags, source=source)
                self.assertEqual((actual.returncode, actual.stdout), (2, ""))
                self.assertEqual(actual.stderr,
                                 f"report_fixture_portability.py: {expected.stderr.strip()}\n")


class CorroborationTests(unittest.TestCase):
    def test_optional_or_ambiguous_secondary_reference_is_not_a_note(self):
        a = _finding("test:a", "unsupported components: tag:a", kind="item")
        b = _finding("test:b", "unsupported components: tag:b", kind="item")
        alternative = _finding("test:b", "unused", kind="item", uuid="other")
        alternative[1]["emission"] = "planned"
        recipe = _finding("test:recipe", "unresolved recipe item: test:a")
        pairs = (a, b, recipe)
        first = _edge(a[1], recipe[1])
        for others in (
            [_edge(b[1], recipe[1], necessity="optional", phase="validation")],
            [_edge(b[1], recipe[1]), _edge(alternative[1], recipe[1])],
            [_edge(b[1], recipe[1], evidence={"kind": "atlas_binding", "value": "test:b"})],
        ):
            with self.subTest(edges=others):
                report = build_report(
                    {"entries": [row for row, _ in pairs], "packs": []},
                    {"nodes": [node for _, node in pairs] + [alternative[1]],
                     "edges": [first] + others, "requirements": []},
                    {"held": {}}, evidence_notes=True)
                finding = report["findings"][-1]
                self.assertEqual(finding["dependency"]["referenced_id"], "test:a")
                self.assertNotIn("other_referenced_non_emitting_entries", finding)
