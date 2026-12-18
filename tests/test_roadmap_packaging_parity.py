import tempfile
from pathlib import Path
import unittest

from tools.roadmap_packaging_parity import _compare, _files


class PackagingParityTests(unittest.TestCase):
    def test_relative_names_and_binary_contents(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = (Path(tmp) / name for name in ("a", "b"))
            for base in a, b:
                (base / "assets").mkdir(parents=True)
                (base / "assets" / "t.png").write_bytes(b"\x89PNG\x00\xff")
                (base / ".manifest").write_bytes(b"v1\n")
            _compare(_files(a), _files(b))
            (b / "assets" / "t.png").write_bytes(b"\x89PNG\x00\xfe")
            (b / ".manifest").rename(b / ".extra")
            with self.assertRaisesRegex(ValueError,
                    r"missing=\['\.manifest'\]; extra=\['\.extra'\]; changed=\['assets/t\.png'\]"):
                _compare(_files(a), _files(b))
