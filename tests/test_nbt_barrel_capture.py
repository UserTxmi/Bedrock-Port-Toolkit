"""Offline checks for the opt-in Bedrock capture kit (no native Bedrock runtime)."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tests.nbt_barrel_probe import CASES, compare, fixture, prepare
from tests.test_structure_codec import (
    _field, _fixture, _int_list, _le_int, _list, _position_record, _stack, _state,
)


def mock_capture(angle, *, primary=None, extra_layer=False, opened=False, direction=None,
                 stacks=(), findable=None, items_element=10, captured_xyz=None):
    # Independent, fully dense synthetic *world export*, not a structure to be loaded.
    # Palette: barrel=0, air=1, gold=2, stone=3.
    if angle == 0:
        size, layout, pos, off, face = (2, 1, 3), [1, 2, 3, 2, 2, 0], (101, 67, -38), 5, 4
    else:
        size, layout, pos, off, face = (3, 1, 2), [3, 0, 2, 2, 1, 2], (100, 67, -39), 1, 2
    states = _field(3, "facing_direction", _le_int(face if direction is None else direction))
    states += _field(1, "open_bit", bytes([opened]))
    palette = [_state("minecraft:barrel", states), _state("minecraft:air"),
               _state("minecraft:gold_block"), _state("minecraft:stone")]
    record = _position_record(str(off), "Barrel", pos if captured_xyz is None else captured_xyz,
                              items=_list(items_element, len(stacks), b"".join(stacks)),
                              extra=b"" if findable is None else _field(1, "Findable", bytes([findable])))
    secondary = [-1] * 6
    if extra_layer:
        secondary[off] = 3
    return _fixture(size=size, primary=_int_list(*(primary if primary is not None else layout)),
                    secondary=_int_list(*secondary), positions=record + b"\0",
                    palette=_list(10, 4, b"".join(palette)), origin=_int_list(100, 67, -40))


class BarrelCaptureTests(unittest.TestCase):
    def test_both_rotations_preserve_witnesses_and_report_the_observed_types(self):
        for angle in (0, 90):
            for findable in (None, 0):
                for element in (0, 10):
                    with self.subTest(angle=angle, findable=findable, element=element):
                        report = compare(mock_capture(angle, findable=findable, items_element=element),
                                         "findable_end", angle)
                        self.assertEqual(report["evidence"], "export_comparison_only")
                        self.assertEqual(report["mismatches"], [])
                        self.assertEqual(report["findable_tag_value"], None if findable is None else (1, 0))
                        self.assertEqual(report["items_element_tag"], element)
                        self.assertEqual(report["items_length"], 0)
                        self.assertEqual(report["slots"], [])
                        self.assertNotEqual(report["input_sha256"], report["capture_sha256"])

    def test_reader_distinguishes_slots_and_never_accepts_an_input_as_a_world_capture(self):
        stacks = [_stack("minecraft:black_dye", 26, 2), _stack("minecraft:cookie", 0, 3)]
        for angle in (0, 90):
            for case, contents, ok in [("filled_control", stacks, True), ("filled_control", stacks[:1], False),
                                       ("plain_compound", stacks, False), ("filled_control", [], False)]:
                with self.subTest(angle=angle, case=case, n=len(contents)):
                    self.assertEqual(not compare(mock_capture(angle, stacks=contents), case, angle)["mismatches"], ok)
        self.assertTrue(compare(fixture("findable_end"), "findable_end", 0)["mismatches"])

    def test_negative_evidence_fails_the_world_checks(self):
        for fields in ({"opened": True}, {"direction": 2}, {"extra_layer": True},
                       {"captured_xyz": (101, 70, -38)}, {"primary": [2, 2, 3, 2, 2, 0]},
                       {"primary": [1, 1, 3, 2, 2, 0]}, {"primary": [1, 2, 2, 2, 2, 0]}):
            with self.subTest(fields=fields):
                self.assertTrue(compare(mock_capture(0, **fields), "plain_end", 0)["mismatches"])
        raw = mock_capture(0)
        key = b"format_version"
        i = raw.index(key) + len(key)
        with self.assertRaisesRegex(ValueError, "unsupported capture format_version"):
            compare(raw[:i] + _le_int(2) + raw[i + 4:], "plain_end", 0)
        with self.assertRaisesRegex(ValueError, "Findable"):
            compare(mock_capture(0, findable=1), "plain_end", 0)
        with self.assertRaisesRegex(ValueError, "palette index"):
            compare(mock_capture(0, primary=[1, -2, 3, 2, 2, 0]), "plain_end", 0)

    def test_capture_cli_distinguishes_matches_mismatches_and_invalid_files(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "capture.mcstructure"
            for raw, code in ((mock_capture(90), 0), (mock_capture(90, opened=True), 1), (b"", 2)):
                path.write_bytes(raw)
                proc = subprocess.run([sys.executable, "-B", "-m", "tests.nbt_barrel_probe",
                                       "capture", str(path), "plain_compound", "90"],
                                      capture_output=True, text=True)
                self.assertEqual(proc.returncode, code)
                if code < 2:
                    self.assertEqual(bool(json.loads(proc.stdout)["mismatches"]), bool(code))
                else:
                    self.assertIn("truncated NBT", proc.stderr)

    def test_pack_is_reproducible_and_converter_rejects_secondary_and_unverified_encodings(self):
        with TemporaryDirectory() as tmp:
            cwd = Path(tmp)
            source = cwd / "pack"
            self.assertEqual(prepare(source), prepare(cwd / "repeat"))
            with self.assertRaises(FileExistsError):
                prepare(source)
            for angle in (0, 90):
                out = cwd / str(angle)
                proc = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", "convert",
                                       str(source), str(out), "--rotation", str(angle)], check=True,
                                      capture_output=True, text=True)
                report = json.loads(proc.stdout)
                self.assertEqual(report["counts"], {"planned": 2, "emitted": 2, "unsupported": 4})
                rows = {Path(row["source"]).stem: row for row in report["inventory"]["entries"]}
                self.assertEqual(set(rows), set(CASES))
                self.assertIn("secondary block layer is not empty", rows["secondary_control"]["reason"])
                self.assertEqual({p.stem for p in (out / "src/generated/main/resources/data/nbt_barrel/structure").glob("*.nbt")}, {"plain_compound", "filled_control"})
