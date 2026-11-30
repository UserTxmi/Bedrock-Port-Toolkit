import gzip
from io import BytesIO
import re
import struct
import unittest

from bedrock_port.structure_codec import (
    BedrockState, BedrockStructure, JavaState, StructureError,
    decode_mcstructure, encode_java_structure,
)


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
             "block position data is not supported"),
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
