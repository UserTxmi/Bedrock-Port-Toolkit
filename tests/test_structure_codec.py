import gzip
from io import BytesIO
import json
from pathlib import Path
import re
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from bedrock_port.structure_codec import (
    BedrockState, BedrockStructure, JavaState, StructureError,
    decode_mcstructure, encode_java_structure,
)
from tests.fixtures import _bytes, _uuid


def _le_int(n):
    return n.to_bytes(4, "little", signed=True)


def _le_string(text):
    data = text.encode("utf-8")
    return len(data).to_bytes(2, "little") + data


def _field(tag, key, value):
    return bytes([tag]) + _le_string(key) + value


def _list(tag, count, payload=b""):
    return bytes([tag]) + _le_int(count) + payload


def _int_list(*values):
    return _list(3, len(values), b"".join(map(_le_int, values)))


def _state(name, states=b""):
    return (_field(8, "name", _le_string(name)) + _field(10, "states", states + b"\0")
            + _field(3, "version", _le_int(18168865)) + b"\0")


_AXIS = (_field(8, "pillar_axis", _le_string("z")) + _field(1, "deprecated", b"\0")
         + _field(3, "variant", _le_int(7)))
_PALETTE = _list(10, 2, _state("minecraft:air") + _state("example:column", _AXIS))
_PRIMARY = (1, -1, 0, -1, 1, -1, 1, -1, -1, -1, -1, 1)


def _fixture(*, size=(2, 2, 3), primary=_int_list(*_PRIMARY), secondary=_int_list(*([-1] * 12)),
             entities=_list(0, 0), positions=b"\0", palette=_PALETTE,
             origin=_int_list(-40, 72, 150), format_tag=3, version=_le_int(1)):
    named = _field
    body = (named(9, "block_indices", _list(9, 2, primary + secondary))
            + named(9, "entities", entities)
            + named(10, "palette", named(10, "default",
                                         named(9, "block_palette", palette)
                                         + named(10, "block_position_data", positions) + b"\0")
                    + b"\0") + b"\0")
    # Compound field order is deliberately not schema order.
    return (b"\x0a\0\0" + named(10, "structure", body) + named(9, "structure_world_origin", origin)
            + named(9, "size", _int_list(*size)) + named(format_tag, "format_version", version) + b"\0")


def _read_java(raw):
    """Small independent BE NBT reader for exactly the output's tag vocabulary."""
    stream = BytesIO(gzip.decompress(raw))

    def number(fmt):
        return struct.unpack(fmt, stream.read(struct.calcsize(fmt)))[0]

    def string():
        length = number(">H")
        data = stream.read(length)
        if len(data) != length:
            raise AssertionError("truncated output string")
        return data.decode("ascii")

    def payload(tag):
        if tag == 1:
            return number(">b")
        if tag == 3:
            return number(">i")
        if tag == 8:
            return string()
        if tag == 9:
            element, count = number(">B"), number(">i")
            if count < 0:
                raise AssertionError("negative output list length")
            return [payload(element) for _ in range(count)]
        if tag == 10:
            compound = {}
            while child := number(">B"):
                key = string()
                if key in compound:
                    raise AssertionError("duplicate output field")
                compound[key] = payload(child)
            return compound
        raise AssertionError(f"unexpected output tag {tag}")

    if number(">B") != 10 or string() != "":
        raise AssertionError("wrong output root")
    root = payload(10)
    if stream.read():
        raise AssertionError("trailing output bytes")
    return root


def _position_record(offset, entity, xyz, *, items=_list(10, 0), extra=b"", movable=b"\1"):
    fields = (_field(8, "id", _le_string(entity)) + _field(1, "isMovable", movable)
              + b"".join(_field(3, k, _le_int(v)) for k, v in zip("xyz", xyz))
              + _field(9, "Items", items) + extra + b"\0")
    return _field(10, offset, _field(10, "block_entity_data", fields) + b"\0")


def _stack(name="minecraft:cookie", slot=7, count=3, damage=0, picked_up=0, extra=b""):
    return (_field(8, "Name", _le_string(name)) + _field(1, "Slot", struct.pack("b", slot))
            + _field(1, "Count", struct.pack("b", count)) + _field(2, "Damage", struct.pack("<h", damage))
            + _field(1, "WasPickedUp", struct.pack("b", picked_up)) + extra + b"\0")


class StructurePositionCliTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "source"
        self.template = self.source / "structures/lab/test.mcstructure"
        self.template.parent.mkdir(parents=True)
        self.manifest = self.source / "manifest.json"
        self.document = {"format_version": 2, "header": {"name": "Position Lab", "description": "Synthetic",
                          "uuid": _uuid(172), "version": [1, 0, 0], "min_engine_version": [1, 26, 0]},
                         "modules": [{"type": "data", "uuid": _uuid(173), "version": [1, 0, 0]}]}
        self.manifest.write_bytes(_bytes(self.document))
        barrel = _field(3, "facing_direction", _le_int(2)) + _field(1, "open_bit", b"\0")
        self.palette = _list(10, 3, _state("minecraft:air") + _state("minecraft:barrel", barrel)
                             + _state("minecraft:enchanting_table"))

    def template_bytes(self, *records):
        return _fixture(size=(2, 1, 3), primary=_int_list(-1, 1, -1, 0, -1, 2),
                        secondary=_int_list(*([-1] * 6)), palette=self.palette,
                        positions=b"".join(records) + b"\0")

    def cli(self, mode, output, raw, rotation=90):
        self.template.write_bytes(raw)
        manifest = self.manifest.read_bytes()
        result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", mode, str(self.source),
                                 str(output), "--rotation", str(rotation)], capture_output=True, text=True,
                                encoding="utf-8")
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        report = json.loads(result.stdout)
        self.assertEqual(result.stdout, json.dumps(report, indent=2, sort_keys=True) + "\n")
        self.assertEqual(self.template.read_bytes(), raw)
        self.assertEqual(self.manifest.read_bytes(), manifest)
        return report

    def test_rotates_empty_block_entities_in_lockstep_with_sparse_cells(self):
        raw = self.template_bytes(_position_record("1", "Barrel", (-40, 72, 151)),
                                  _position_record("5", "EnchantTable", (-39, 72, 152)))
        for angle, size, barrel, facing, table, air in (
            (0, [2, 1, 3], [0, 0, 1], "north", [1, 0, 2], [1, 0, 0]),
            (90, [3, 1, 2], [1, 0, 0], "east", [0, 0, 1], [2, 0, 1]),
            (180, [2, 1, 3], [1, 0, 1], "south", [0, 0, 0], [0, 0, 2]),
            (270, [3, 1, 2], [1, 0, 1], "west", [2, 0, 0], [0, 0, 0]),
        ):
            with self.subTest(angle=angle):
                output = self.root / str(angle)
                report = self.cli("convert", output, raw, angle)
                self.assertEqual(report["counts"], {"planned": 1, "emitted": 1, "unsupported": 0})
                path, = (output / "src/generated/main/resources").rglob("*.nbt")
                self.assertEqual(_read_java(path.read_bytes()), {
                    "DataVersion": 5023, "size": size, "entities": [],
                    "palette": [{"id": "minecraft:air"}, {"id": "minecraft:barrel", "properties": {
                        "facing": facing, "open": "false",
                    }}, {"id": "minecraft:enchanting_table"}],
                    "blocks": sorted([{"pos": barrel, "state": 1, "nbt": {"id": "minecraft:barrel", "Items": []}},
                                      {"pos": table, "state": 2, "nbt": {"id": "minecraft:enchanting_table"}},
                                      {"pos": air, "state": 0}], key=lambda cell: cell["pos"]),
                })

    def barrel_inventory(self, *stacks):
        return self.template_bytes(_position_record("1", "Barrel", (-40, 72, 151),
                                                   items=_list(10, len(stacks), b"".join(stacks))))

    def test_plain_stacks_rotate_with_barrel_slots_and_counts(self):
        raw = self.barrel_inventory(_stack(slot=26, count=64), _stack("minecraft:cooked_fish", slot=0, count=1),
                                    _stack("minecraft:black_dye", slot=5, count=2))
        for angle, position in ((0, [0, 0, 1]), (90, [1, 0, 0]), (180, [1, 0, 1]), (270, [1, 0, 1])):
            with self.subTest(angle=angle):
                output = self.root / f"filled-{angle}"
                report = self.cli("convert", output, raw, angle)
                self.assertEqual(report["counts"], {"planned": 1, "emitted": 1, "unsupported": 0})
                path, = (output / "src/generated/main/resources").rglob("*.nbt")
                cell, = (cell for cell in _read_java(path.read_bytes())["blocks"] if "nbt" in cell)
                self.assertEqual(cell["pos"], position)
                self.assertEqual(cell["nbt"], {"id": "minecraft:barrel", "Items": [
                    {"Slot": 0, "id": "minecraft:cooked_cod", "count": 1},
                    {"Slot": 5, "id": "minecraft:black_dye", "count": 2},
                    {"Slot": 26, "id": "minecraft:cookie", "count": 64},
                ]})

    def test_unsupported_inventory_payload_does_not_emit(self):
        for stack, reason in (
            (_stack("minecraft:unverified"), "no verified plain item mapping"),
            (_stack(damage=1), "no verified plain item mapping"),
            (_stack(picked_up=1), "non-default WasPickedUp is not supported"),
            (_stack(extra=_field(10, "tag", b"\0")), "unsupported item fields"),
        ):
            with self.subTest(reason=reason):
                output = self.root / "unsupported"
                report = self.cli("convert", output, self.barrel_inventory(stack))
                self.assertEqual(report["counts"], {"planned": 0, "emitted": 0, "unsupported": 1})
                self.assertEqual(report["emitted"], [])
                entry, = report["inventory"]["entries"]
                self.assertEqual(entry["reason"], f"block_position_data[1].Items[0]: {reason}")
                self.assertNotIn("block_position_data", entry["data"])
                self.assertEqual(list(output.rglob("*.nbt")), [])

    def test_malformed_inventory_refuses_refresh_atomically(self):
        output = self.root / "refresh"
        report = self.cli("convert", output, self.template_bytes(_position_record("1", "Barrel", (-40, 72, 151))))
        self.assertEqual(report["counts"], {"planned": 1, "emitted": 1, "unsupported": 0})

        def snapshot():
            return {path.relative_to(output): (path.read_bytes(), path.stat().st_mtime_ns) if path.is_file() else None
                    for path in output.rglob("*")}

        original = snapshot()
        for stacks, reason in (
            ((_stack(slot=-1),), "Items[0]: Slot must be a TAG_Byte in 0..26"),
            ((_stack(slot=27),), "Items[0]: Slot must be a TAG_Byte in 0..26"),
            ((_stack(count=0),), "Items[0]: Count must be a positive TAG_Byte"),
            ((_stack(count=65),), "Items[0]: Count exceeds stack limit 64"),
            ((_stack().replace(_field(1, "Count", b"\3"), _field(3, "Count", _le_int(3))),),
             "Items[0]: Count must be a positive TAG_Byte"),
            ((_stack(name=""),), "Items[0]: Name must be a nonempty TAG_String"),
            ((_stack().replace(_field(2, "Damage", b"\0\0"), _field(3, "Damage", _le_int(0))),),
             "Items[0]: Damage must be a TAG_Short"),
            ((_stack(picked_up=2),), "Items[0]: WasPickedUp must be a TAG_Byte in 0..1"),
            ((_stack("minecraft:unverified"), _stack()), "Items[1]: duplicate Slot 7"),
        ):
            with self.subTest(reason=reason):
                raw = self.barrel_inventory(*stacks)
                self.template.write_bytes(raw)
                result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", "convert",
                                         str(self.source), str(output)], capture_output=True, text=True,
                                        encoding="utf-8")
                self.assertEqual((result.returncode, result.stdout, result.stderr), (
                    1, "", "error: malformed block position data in structures/lab/test.mcstructure: "
                    f"block_position_data[1].{reason}; output was not changed\n"))
                self.assertEqual(snapshot(), original)
                self.assertEqual(self.template.read_bytes(), raw)

    def test_opaque_or_inconsistent_position_data_never_emits(self):
        for number, (record, reason, malformed) in enumerate((
            (_field(10, "1", _field(9, "tick_queue_data", _list(10, 1, b"\0")) + b"\0"),
             "block_position_data[1]: tick_queue_data has no Java structure equivalent", False),
            (_position_record("1", "Barrel", (-40, 72, 151), items=_list(10, 1, _stack()))[:-1]
             + _field(9, "tick_queue_data", _list(10, 1, b"\0")) + b"\0",
             "block_position_data[1]: tick_queue_data has no Java structure equivalent", False),
            (_field(10, "1", _field(3, "tick_queue_data", _le_int(1)) + b"\0"),
             "block_position_data[1]: tick_queue_data must be a TAG_List of TAG_Compound", True),
            (_position_record("01", "Barrel", (-40, 72, 151)), "invalid block_position_data index", True),
            (_position_record("6", "Barrel", (-40, 72, 151)), "invalid block_position_data index", True),
            (_position_record("0", "Barrel", (-40, 72, 150)), "block_position_data[0]: no primary block", True),
            (_position_record("3", "Barrel", (-39, 72, 150)), "block_position_data[3]: Barrel requires minecraft:barrel", True),
            (_position_record("1", "Barrel", (0, 0, 1)), "block_position_data[1]: block entity coordinates do not match its cell", True),
            (_position_record("1", "Barrel", (-40, 72, 151), movable=b"\0"),
             "block_position_data[1]: expected isMovable=1", False),
            (_position_record("1", "Barrel", (-40, 72, 151), items=_list(10, 1, b"\0")),
             "block_position_data[1].Items[0]: Slot must be a TAG_Byte in 0..26", True),
            (_position_record("1", "Barrel", (-40, 72, 151), extra=_field(3, "opaque", _le_int(0))),
             "block_position_data[1]: unsupported Barrel fields", False),
            (_position_record("1", "Sign", (-40, 72, 151)), "block_position_data[1]: unsupported block entity type", False),
            (_position_record("1", "Sign", (-40, 72, 151)) + _position_record("6", "Barrel", (-40, 72, 151)),
             "invalid block_position_data index", True),
            (_position_record("1", "Barrel", (-40, 72, 151), extra=_field(3, "x", _le_int(-40))),
             "duplicate NBT field 'x'", True),
        )):
            with self.subTest(reason=reason):
                output = self.root / f"rejected-{number}"
                report = self.cli("convert", output, self.template_bytes(record))
                self.assertEqual(report["counts"], {"planned": 0, "emitted": 0, "unsupported": 1})
                self.assertEqual(report["emitted"], [])
                entry = report["inventory"]["entries"][0]
                self.assertEqual(entry["reason"], reason)
                self.assertEqual(entry["data"].get("block_position_data"), "malformed" if malformed else None)
                self.assertEqual(list(output.rglob("*.nbt")), [])

    def ender_chest_template(self, *records, states=None, second=False):
        if states is None:
            states = _field(8, "minecraft:cardinal_direction", _le_string("west"))
        return _fixture(size=(2, 1, 3), primary=_int_list(-1, 0, -1, -1, 0 if second else -1, -1),
                        secondary=_int_list(*([-1] * 6)), palette=_list(10, 1, _state("minecraft:ender_chest", states)),
                        positions=b"".join(records) + b"\0")

    def test_rotates_empty_ender_chest_with_its_facing(self):
        raw = self.ender_chest_template(_position_record("1", "EnderChest", (-40, 72, 151)))
        for angle, size, facing, pos in (
            (0, [2, 1, 3], "west", [0, 0, 1]), (90, [3, 1, 2], "north", [1, 0, 0]),
            (180, [2, 1, 3], "east", [1, 0, 1]), (270, [3, 1, 2], "south", [1, 0, 1]),
        ):
            with self.subTest(angle=angle):
                output = self.root / f"ender-{angle}"
                report = self.cli("convert", output, raw, angle)
                self.assertEqual(report["counts"], {"planned": 1, "emitted": 1, "unsupported": 0})
                path, = (output / "src/generated/main/resources").rglob("*.nbt")
                self.assertEqual(_read_java(path.read_bytes()), {
                    "DataVersion": 5023, "size": size, "entities": [],
                    "palette": [{"id": "minecraft:ender_chest", "properties": {
                        "facing": facing, "waterlogged": "false",
                    }}],
                    "blocks": [{"pos": pos, "state": 0, "nbt": {"id": "minecraft:ender_chest"}}],
                })

    def test_ender_chest_does_not_drop_inventory_or_unexplained_fields(self):
        label = "block_position_data[1]: "
        no_rule = "block_palette[0]: minecraft:ender_chest: no verified vanilla block rule"
        record = _position_record("1", "EnderChest", (-40, 72, 151))
        for index, (raw, reason) in enumerate((
            (self.ender_chest_template(_position_record("1", "EnderChest", (-40, 72, 151),
                                                      items=_list(10, 1, _stack()))),
             label + "expected an empty TAG_Compound Items list"),
            (self.ender_chest_template(_position_record("1", "EnderChest", (-40, 72, 151),
                                                      extra=_field(3, "opaque", _le_int(0)))),
             label + "unsupported EnderChest fields"),
            (self.ender_chest_template(_position_record("1", "EnderChest", (-40, 72, 151), movable=b"\0")),
             label + "expected isMovable=1"),
            (self.ender_chest_template(), no_rule),
            (self.ender_chest_template(record, second=True), no_rule),
            (self.ender_chest_template(record, states=_field(3, "minecraft:cardinal_direction", _le_int(2))),
             "block_palette[0]: minecraft:ender_chest: expected only minecraft:cardinal_direction=north/east/south/west"),
        )):
            with self.subTest(reason=reason):
                output = self.root / f"refused-ender-{index}"
                report = self.cli("convert", output, raw)
                self.assertEqual(report["counts"], {"planned": 0, "emitted": 0, "unsupported": 1})
                self.assertEqual(report["emitted"], [])
                entry, = report["inventory"]["entries"]
                self.assertEqual(entry["reason"], reason)
                self.assertNotIn("block_position_data", entry["data"])
                self.assertEqual(list(output.rglob("*.nbt")), [])

    def test_ender_chest_malformed_coordinates_leave_refresh_unchanged(self):
        output = self.root / "ender-refresh"
        raw = self.ender_chest_template(_position_record("1", "EnderChest", (-40, 72, 151)))
        self.assertEqual(self.cli("convert", output, raw)["counts"], {"planned": 1, "emitted": 1, "unsupported": 0})

        def snapshot():
            return {path.relative_to(output): (path.read_bytes(), path.stat().st_mtime_ns) if path.is_file() else None
                    for path in output.rglob("*")}

        before = snapshot()
        bad = self.ender_chest_template(_position_record("1", "EnderChest", (0, 0, 1)))
        self.template.write_bytes(bad)
        result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", "convert", str(self.source), str(output)],
                                capture_output=True, text=True, encoding="utf-8")
        self.assertEqual((result.returncode, result.stdout, result.stderr), (
            1, "", "error: malformed block position data in structures/lab/test.mcstructure: "
            "block_position_data[1]: block entity coordinates do not match its cell; output was not changed\n"))
        self.assertEqual(snapshot(), before)
        self.assertEqual(self.template.read_bytes(), bad)

    def test_chest_inventory_is_not_emitted_without_movable_equivalence(self):
        # Bedrock pistons can push the observed single chest; Java pistons cannot.
        chest = _state("minecraft:chest", _field(8, "minecraft:cardinal_direction", _le_string("north")))
        self.palette = _list(10, 3, _state("minecraft:air") + chest + _state("minecraft:enchanting_table"))
        for name, extra in (("single", b""), ("paired", _field(1, "pairlead", b"\1")
                                                    + _field(3, "pairx", _le_int(-39))
                                                    + _field(3, "pairz", _le_int(151)))):
            with self.subTest(name=name):
                raw = self.template_bytes(_position_record("1", "Chest", (-40, 72, 151), extra=extra,
                                                           items=_list(10, 1, _stack("minecraft:emerald"))))
                output = self.root / name
                report = self.cli("convert", output, raw)
                self.assertEqual(report["counts"], {"planned": 0, "emitted": 0, "unsupported": 1})
                self.assertEqual(report["emitted"], [])
                entry, = report["inventory"]["entries"]
                self.assertEqual(entry["reason"], "block_position_data[1]: unsupported block entity type")
                self.assertNotIn("block_position_data", entry["data"])
                self.assertEqual(list(output.rglob("*.nbt")), [])

    def test_standalone_export_still_excludes_position_data(self):
        self.document["modules"].append({"type": "script", "language": "javascript", "entry": "scripts/main.js",
                                         "uuid": _uuid(174), "version": [1, 0, 0]})
        self.manifest.write_bytes(_bytes(self.document))
        output = self.root / "export"
        report = self.cli("export-structures", output, self.template_bytes(
            _position_record("1", "Barrel", (-40, 72, 151)),
            _position_record("5", "EnchantTable", (-39, 72, 152))))
        rejected, = report["rejected"]
        self.assertEqual((report["status"], report["selected"], rejected["reason"], output.exists()),
                         ("no_artifacts", [], "block position data is not supported", False))
        filled_report = self.cli("export-structures", output, self.barrel_inventory(_stack()))
        filled, = filled_report["rejected"]
        self.assertEqual((filled_report["status"], filled_report["selected"], filled["reason"], output.exists()),
                         ("no_artifacts", [], "block position data is not supported", False))
        ender_report = self.cli("export-structures", output, self.ender_chest_template(
            _position_record("1", "EnderChest", (-40, 72, 151))))
        ender, = ender_report["rejected"]
        self.assertEqual((ender_report["status"], ender_report["selected"], ender["reason"], output.exists()),
                         ("no_artifacts", [], "block position data is not supported", False))


class StructureCodecTests(unittest.TestCase):
    def test_decodes_relative_sparse_cells_with_z_fastest_and_preserves_air(self):
        self.assertEqual(decode_mcstructure(_fixture()), BedrockStructure(
            (2, 2, 3), (-40, 72, 150),
            (BedrockState("minecraft:air", {}, 18168865),
             BedrockState("example:column", {"pillar_axis": "z", "deprecated": 0, "variant": 7}, 18168865)),
            (((0, 0, 0), 1), ((0, 0, 2), 0), ((0, 1, 1), 1), ((1, 0, 0), 1), ((1, 1, 2), 1)),
        ))

    def test_empty_byte_entities_decode_like_existing_empty_lists(self):
        expected = decode_mcstructure(_fixture())  # Empty TAG_End list.
        self.assertEqual(decode_mcstructure(_fixture(entities=_list(1, 0))), expected)
        self.assertEqual(decode_mcstructure(_fixture(entities=_list(10, 0))), expected)

    def test_empty_structure_has_no_palette_or_cells(self):
        self.assertEqual(decode_mcstructure(_fixture(size=(1, 1, 1), primary=_int_list(-1),
                                                     secondary=_int_list(-1), palette=_list(0, 0))),
                         BedrockStructure((1, 1, 1), (-40, 72, 150), (), ()))

    def test_malformed_nbt_fails_closed(self):
        valid = _fixture()
        cases = (
            (gzip.compress(valid), "expected an unnamed NBT compound"),
            (valid + b"\0", "trailing NBT bytes"), (valid[:-1], "truncated NBT"),
            (valid[:-1] + _field(3, "format_version", _le_int(1)) + b"\0", "duplicate NBT field 'format_version'"),
            (_fixture(palette=_list(10, 1, _state("example:column", _AXIS + _AXIS))),
             "duplicate NBT field 'pillar_axis'"),
            (_fixture(format_tag=1, version=b"\1"), "format_version must be TAG_Int"),
            (_fixture(version=_le_int(2)), "unsupported Bedrock structure format version: 2"),
            (_fixture(origin=_list(1, 3, b"\0\0\0")), "structure_world_origin must contain three TAG_Int values"),
            (_fixture(palette=_list(10, 1, _state("example:block", _field(2, "axis", b"\0\0")))),
             "block_palette[0].states['axis'] must be TAG_Byte, TAG_Int, or TAG_String"),
            (_fixture(entities=_list(3, 0)), "entities must be a list of TAG_Compound"),
            (_fixture(palette=_list(10, 1, _field(8, "name", b"\x01\0\xff") + b"\0")), "invalid UTF-8 in NBT string"),
        )
        for raw, error in cases:
            with self.subTest(error=error), self.assertRaisesRegex(StructureError, rf"\A{re.escape(error)}\Z"):
                decode_mcstructure(raw)

    def test_bounds_and_wire_lengths(self):
        cases = (
            (_fixture(size=(1, 0, 1)), "structure size must be positive"),
            (_fixture(size=(1024, 1024, 2)), "structure volume exceeds 1048576 cells"),
            (_fixture(size=(1, 1)), "size must contain three TAG_Int values"),
            (_fixture(primary=_int_list()), "primary block index count must equal volume 12"),
            (_fixture(secondary=_int_list(-1)), "secondary block index count must equal volume 12"),
            (_fixture(primary=_list(1, 12, b"\0" * 12)), "primary block indices must be a list of TAG_Int"),
            (_fixture(primary=_int_list(-2, *_PRIMARY[1:])), "primary palette index out of range at offset 0: -2"),
            (_fixture(primary=_int_list(*_PRIMARY[:-1], 2)), "primary palette index out of range at offset 11: 2"),
            (_fixture(primary=_list(3, -1)), "negative NBT list length"),
            (_fixture(primary=_list(3, 2**31 - 1)), "NBT list length exceeds 1048576 entries"),
            (_fixture(primary=_list(3, 10000)), "truncated NBT list"),
            (b"\x0a\0\0" + _field(10, "deep", b"\x0a\x01\0x" * 33 + b"\0" * 34), "NBT nesting exceeds 32 levels"),
            (b"\0" * (16 * 1024 * 1024 + 1), "Bedrock structure exceeds 16 MiB"),
        )
        for raw, error in cases:
            with self.subTest(error=error), self.assertRaisesRegex(StructureError, rf"\A{re.escape(error)}\Z"):
                decode_mcstructure(raw)

    def test_does_not_silently_discard_unsupported_data(self):
        for raw, error in (
            (_fixture(entities=_list(1, 1, b"\0")), "entities must be a list of TAG_Compound"),
            (_fixture(entities=_list(10, 1, _field(5, "Health", struct.pack("<f", 10)) + b"\0")),
             "entities are not supported"),
            (_fixture(secondary=_int_list(-1, 0, *([-1] * 10))), "secondary block layer is not empty at offset 1"),
            (_fixture(secondary=_int_list(-2, *([-1] * 11))), "secondary palette index out of range at offset 0: -2"),
            (_fixture(positions=_field(10, "3", _field(10, "block_entity_data", b"\0") + b"\0") + b"\0"),
             "block_position_data[3]: no primary block"),
        ):
            with self.subTest(error=error), self.assertRaisesRegex(StructureError, rf"\A{re.escape(error)}\Z"):
                decode_mcstructure(raw)

    def test_emits_deterministic_java_nbt_for_already_translated_states(self):
        size = (2, 2, 3)
        cells = (((0, 0, 0), 1), ((0, 0, 2), 0), ((0, 1, 1), 1), ((1, 0, 0), 1), ((1, 1, 2), 1))
        palette = [JavaState("minecraft:air"), JavaState("example:pillar", {"axis": "z", "waterlogged": "false"})]
        raw = encode_java_structure(size, palette, cells)
        self.assertEqual(raw, encode_java_structure(size, [palette[0], JavaState(
            "example:pillar", {"waterlogged": "false", "axis": "z"})], reversed(cells)))
        self.assertEqual(raw[:10], b"\x1f\x8b\x08\0\0\0\0\0\x02\xff")
        self.assertEqual(_read_java(raw), {
            "DataVersion": 5023, "size": [2, 2, 3], "entities": [],
            # Java 26.3 shipped templates (e.g. fossil/skull_1) use id and properties.
            "palette": [{"id": "minecraft:air"}, {"id": "example:pillar", "properties": {
                "axis": "z", "waterlogged": "false",
            }}],
            "blocks": [{"pos": pos, "state": index} for pos, index in (
                ([0, 0, 0], 1), ([0, 0, 2], 0), ([1, 0, 0], 1), ([0, 1, 1], 1), ([1, 1, 2], 1),
            )],
        })
        self.assertEqual(_read_java(encode_java_structure((1, 1, 1), [], [])), {
            "DataVersion": 5023, "size": [1, 1, 1], "entities": [], "palette": [], "blocks": [],
        })

    def test_writer_refuses_invalid_relative_cells(self):
        for cells, error in (
            ([((0, 0, -1), 0)], "Java cell position out of bounds: (0, 0, -1)"),
            ([((0, 0, 1), 0)], "Java cell position out of bounds: (0, 0, 1)"),
            ([((0, 0, 0), 1)], "Java palette index out of range at (0, 0, 0): 1"),
            ([((0, 0, 0), -1)], "Java palette index out of range at (0, 0, 0): -1"),
            ([((0, 0, 0), 0)] * 2, "duplicate Java cell position: (0, 0, 0)"),
        ):
            with self.subTest(error=error), self.assertRaisesRegex(StructureError, rf"\A{re.escape(error)}\Z"):
                encode_java_structure((1, 1, 1), [JavaState("minecraft:air")], cells)
