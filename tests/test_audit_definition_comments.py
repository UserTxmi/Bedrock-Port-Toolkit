"""Synthetic fixtures only: the official corpus is evaluated separately."""

from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import warnings
from zipfile import ZipFile

from tools.audit_definition_comments import audit, main, scan


class CommentLexingTests(unittest.TestCase):
    def test_strings_escapes_and_comment_delimiters(self):
        text = r'{"url":"https://example.com","literal":"/* // */","escaped":"\"//","backslash":"\\"}'
        payload = text + " // line /* ignored */\r\n/* block // ignored */\n"
        comments, diagnostics = scan(payload)
        self.assertEqual(comments, [
            {"kind": "line", "closed": True, "line": 1, "column": len(text) + 2},
            {"kind": "block", "closed": True, "line": 2, "column": 1},
        ])
        self.assertEqual(diagnostics, [])

    def test_terminating_at_eof_and_unclosed_block(self):
        self.assertEqual(scan("// EOF"), ([{"kind": "line", "closed": True, "line": 1, "column": 1}], []))
        self.assertEqual(scan("{}\r/* no closer //"), (
            [{"kind": "block", "closed": False, "line": 2, "column": 1}],
            [{"code": "unterminated_block_comment", "line": 2, "column": 1}],
        ))

    def test_incomplete_quoted_text_does_not_create_comment_evidence(self):
        comments, diagnostics = scan('"open // still a string\n/* still a string')
        self.assertEqual(comments, [])
        self.assertEqual(diagnostics, [
            {"code": "unterminated_string", "line": 1, "column": 1},
            {"code": "newline_in_string", "line": 1, "column": 24},
        ])


class InventoryTests(unittest.TestCase):
    def test_directory_and_wrapped_zip_match_and_exclude_adjacent_families(self):
        samples = {
            "resource_pack/animations/nested/z.json": b'\xef\xbb\xbf// line\n{}\n',
            "resource_pack/animation_controllers/a.json": b'{"url":"https://x"}',
            "resource_pack/entity/b.json": b'/**/{}',
            "resource_pack/entity/broken.json": b'\xef\xbb\xbf\xff',
            "resource_pack/entity/other.txt": b'/* excluded */',
            "resource_pack/render_controllers/not-in-scope.json": b'// excluded',
            "behavior_pack/entities/not-in-scope.json": b'// excluded',
            "resource_pack/entity_backup/not-in-scope.json": b'// excluded',
        }
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "samples"
            archive = Path(tmp) / "samples.zip"
            with ZipFile(archive, "w") as out:
                for name, raw in reversed(tuple(samples.items())):
                    path = root / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(raw)
                    out.writestr("pinned-sample/" + name, raw)
            folder_result = audit(root, "v-test@commit")
            zip_result = audit(archive, "v-test@commit")
            expected_paths = sorted(name for name in tuple(samples)[:4])
            self.assertEqual(zip_result["revision"], "v-test@commit")
            self.assertEqual(zip_result["evidence"], "lexical_only_not_parser_or_runtime_support")
            self.assertEqual([row["path"] for row in zip_result["files"]], expected_paths)
            self.assertEqual(folder_result["files"], zip_result["files"])
            self.assertEqual(folder_result["families"], zip_result["families"])
            for row in zip_result["files"]:
                self.assertEqual(row["sha256"], sha256(samples[row["path"]]).hexdigest())
            entity = zip_result["families"]["entity"]
            self.assertEqual((entity["files"], entity["files_scanned"], entity["block_comment_openers"],
                              entity["files_with_diagnostics"]), (2, 1, 1, 1))
            broken = next(row for row in zip_result["files"] if row["path"].endswith("/broken.json"))
            self.assertEqual(broken["diagnostics"], [{"code": "invalid_utf8", "byte_offset": 3}])
            self.assertEqual((root / expected_paths[0]).read_bytes(), samples[expected_paths[0]])

    def test_missing_families_visible_and_cli_emits_json(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "resource_pack" / "entity").mkdir(parents=True)
            out = StringIO()
            with redirect_stdout(out):
                self.assertEqual(main([tmp, "--revision", "synthetic"]), 0)
        report = json.loads(out.getvalue())
        self.assertTrue(report["families"]["entity"]["present"])
        self.assertFalse(report["families"]["animations"]["present"])
        self.assertEqual(report["files"], [])

    def test_duplicate_paths_are_not_reported_as_distinct_samples(self):
        with TemporaryDirectory() as tmp:
            archive = Path(tmp) / "samples.zip"
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                with ZipFile(archive, "w") as out:
                    out.writestr("resource_pack/entity/a.json", "{}")
                    out.writestr("resource_pack/entity/a.json", "{}")
            with self.assertRaisesRegex(ValueError, "duplicate ZIP path"):
                audit(archive, "synthetic")
