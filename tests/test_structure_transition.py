import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tests.structure_fixture import encode_structure
from tests.test_convert import RESOURCES, snapshot


FLAT = f"{RESOURCES}/data/lab/structure/room.nbt"
NESTED = f"{FLAT}/inside.nbt"


class StructureTransitionTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.output = self.root / "output"
        self.flat = self.pack("flat", "room")
        self.nested = self.pack("nested", "room.nbt/inside")

    def pack(self, label, structure):
        root = self.root / label
        template = root / f"structures/lab/{structure}.mcstructure"
        template.parent.mkdir(parents=True)
        template.write_bytes(encode_structure((1, 1, 1), [("minecraft:stone", {})], {(0, 0, 0): 0}))
        (root / "manifest.json").write_text(json.dumps({
            "format_version": 2,
            "header": {"name": "Transition Lab", "description": "Original fixture",
                       "uuid": "71be90e4-b9ce-48fe-b7f3-3d9853185b99", "version": [1, 0, 0],
                       "min_engine_version": [1, 21, 80]},
            "modules": [{"type": "data", "uuid": "0221687a-fdd1-4520-8d82-ad67ac45be63",
                         "version": [1, 0, 0]}],
        }), encoding="utf-8")
        return root

    def cli(self, source, output):
        result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", "convert", str(source), str(output)],
                                text=True, encoding="utf-8", capture_output=True)
        return result.returncode, result.stdout, result.stderr

    def convert(self, source, output):
        code, stdout, stderr = self.cli(source, output)
        self.assertEqual((code, stderr), (0, ""))
        self.assertEqual(json.loads(stdout)["counts"], {"planned": 1, "emitted": 1, "unsupported": 0})
        return stdout

    def assert_unchanged_on_rejection(self, source, message):
        before = snapshot(self.output), sorted(self.output.rglob("*"))
        self.assertEqual(self.cli(source, self.output), (1, "", f"error: {message}\n"))
        self.assertEqual((snapshot(self.output), sorted(self.output.rglob("*"))), before)

    def assert_transition(self, previous, current, old_nbt, new_nbt):
        previous_stdout = self.convert(previous, self.output)
        manual = {"src/main/java/Handwritten.java": b"// handwritten\r\n",
                  "src/main/resources/manual.bin": b"\x00\xff\r\n", "local-notes.txt": b"notes\r\n"}
        for path, data in manual.items():
            (self.output / path).write_bytes(data)
        empty = self.output / f"{RESOURCES}/unrelated-empty"
        empty.mkdir()
        before = snapshot(self.output)
        self.assertIn(old_nbt, before)
        self.assertEqual(self.cli(previous, self.output), (0, previous_stdout, ""))
        self.assertEqual(snapshot(self.output), before)

        clean = self.root / "clean"
        expected_stdout = self.convert(current, clean)
        expected = snapshot(clean)
        self.assertIn(new_nbt, expected)
        self.assertNotIn(old_nbt, expected)
        self.assertEqual(self.cli(current, self.output), (0, expected_stdout, ""))
        self.assertEqual(snapshot(self.output), expected | manual)
        self.assertTrue(empty.is_dir())
        self.assertEqual(self.cli(current, self.output), (0, expected_stdout, ""))
        self.assertEqual(snapshot(self.output), expected | manual)

    def test_owned_file_can_become_directory(self):
        self.assert_transition(self.flat, self.nested, FLAT, NESTED)

    def test_owned_directory_can_become_file(self):
        self.assert_transition(self.nested, self.flat, NESTED, FLAT)

    def test_edited_blocking_files_are_not_replaced_in_either_direction(self):
        for previous, current, path in ((self.flat, self.nested, FLAT), (self.nested, self.flat, NESTED)):
            with self.subTest(path=path):
                self.output = self.root / f"{previous.name}-output"
                self.convert(previous, self.output)
                (self.output / path).write_bytes(b"edited template\x00\r\n")
                self.assert_unchanged_on_rejection(current, f"generated file changed: {path!r}")

    def test_unowned_file_in_blocking_directory_is_not_removed(self):
        self.convert(self.nested, self.output)
        relative = f"{FLAT}/manual.bin"
        (self.output / relative).write_bytes(b"manual\x00\xff\r\n")
        self.assert_unchanged_on_rejection(self.flat, f"unowned output file: {relative!r}")

    def test_unowned_empty_directory_is_not_removed(self):
        self.convert(self.nested, self.output)
        relative = f"{FLAT}/manual-empty"
        (self.output / relative).mkdir()
        self.assert_unchanged_on_rejection(self.flat, f"unsafe output path: {relative!r}")

    def test_empty_blocking_directory_without_owned_files_is_not_removed(self):
        self.convert(self.nested, self.output)
        (self.output / NESTED).unlink()
        self.assert_unchanged_on_rejection(self.flat, f"unsafe output path: {FLAT!r}")

    def test_hardlinked_blocking_files_are_not_replaced_in_either_direction(self):
        for previous, current, path in ((self.flat, self.nested, FLAT), (self.nested, self.flat, NESTED)):
            with self.subTest(path=path):
                self.output = self.root / f"{previous.name}-output"
                self.convert(previous, self.output)
                owned = self.output / path
                original = owned.read_bytes()
                target = self.root / f"{previous.name}-linked.nbt"
                target.hardlink_to(owned)
                self.assert_unchanged_on_rejection(current, f"unsafe output path: {path!r}")
                self.assertTrue(target.samefile(owned))
                self.assertEqual(target.read_bytes(), original)
