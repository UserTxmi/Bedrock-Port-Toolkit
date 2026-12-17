"""Offline rejection witness for an observed Bedrock barrel encoding, not runtime parity."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tests.test_structure_codec import (
    _field, _fixture, _int_list, _list, _position_record, _read_java, _state, _le_int,
)


class NativeOracleContractsTests(unittest.TestCase):
    def test_closed_barrel_requires_observed_fields_and_items_tag_to_be_supported(self):
        """Vary only the two differences observed in Microsoft's Creator Camp sample."""
        manifest = {
            "format_version": 2,
            "header": {"name": "Native oracle contract", "description": "Synthetic rejection control",
                       "uuid": "f3800db2-d621-46d4-825c-ee8ffbdd263b", "version": [1, 0, 0],
                       "min_engine_version": [1, 21, 80]},
            "modules": [{"type": "data", "uuid": "19720c52-3be2-4899-811b-9b6450bfbcbb",
                         "version": [1, 0, 0]}],
        }
        palette = _list(10, 3, _state("minecraft:barrel", _field(3, "facing_direction", _le_int(4))
                                     + _field(1, "open_bit", b"\0"))
                        + _state("minecraft:air") + _state("minecraft:stone"))
        unknown = "block_position_data[5]: unsupported Barrel fields"
        wrong_list = "block_position_data[5]: expected a TAG_Compound Items list"
        cases = ((False, 10, ()), (True, 10, (unknown,)),
                 (False, 0, (wrong_list,)), (True, 0, (unknown, wrong_list)))
        with TemporaryDirectory() as scratch:
            root = Path(scratch)
            source = root / "source"
            template = source / "structures/oracle_contract/barrel.mcstructure"
            template.parent.mkdir(parents=True)
            (source / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            for findable, item_tag, reasons in cases:
                fields = _field(1, "Findable", b"\0") if findable else b""
                record = _position_record("5", "Barrel", (12, -35, 9),
                                          items=_list(item_tag, 0), extra=fields)
                raw = _fixture(size=(2, 1, 3), primary=_int_list(1, -1, 2, -1, -1, 0),
                               secondary=_int_list(*([-1] * 6)), positions=record + b"\0",
                               palette=palette, origin=_int_list(11, -35, 7))
                template.write_bytes(raw)
                for rotation, size, barrel, facing, air, omitted in (
                    (0, [2, 1, 3], (1, 0, 2), "west", (0, 0, 0), (0, 0, 1)),
                    (90, [3, 1, 2], (0, 0, 1), "north", (2, 0, 0), (1, 0, 0)),
                ):
                    with self.subTest(findable=findable, item_tag=item_tag, rotation=rotation):
                        output = root / f"out-{findable}-{item_tag}-{rotation}"
                        result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", "convert",
                                                 str(source), str(output), "--rotation", str(rotation)],
                                                capture_output=True, text=True, encoding="utf-8")
                        self.assertEqual((result.returncode, result.stderr), (0, ""))
                        report = json.loads(result.stdout)
                        row, = report["inventory"]["entries"]
                        self.assertEqual(template.read_bytes(), raw)
                        product = (output / "src/generated/main/resources/data/oracle_contract/"
                                   "structure/barrel.nbt")
                        if reasons:
                            self.assertIn(row["reason"], reasons)
                            self.assertEqual(row["data"]["nbt"], "not_encoded")
                            self.assertEqual(report["emitted"], [])
                            self.assertFalse(product.exists())
                            continue
                        self.assertEqual(report["counts"], {"planned": 1, "emitted": 1, "unsupported": 0})
                        nbt = _read_java(product.read_bytes())
                        self.assertEqual(nbt["size"], size)
                        cells = {tuple(cell["pos"]): cell for cell in nbt["blocks"]}
                        self.assertEqual(nbt["palette"][cells[barrel]["state"]],
                                         {"id": "minecraft:barrel", "properties": {"facing": facing, "open": "false"}})
                        self.assertEqual(cells[barrel]["nbt"], {"id": "minecraft:barrel", "Items": []})
                        self.assertEqual(nbt["palette"][cells[air]["state"]]["id"], "minecraft:air")
                        self.assertNotIn(omitted, cells)
