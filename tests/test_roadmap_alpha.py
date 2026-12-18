"""Static fixture and synthetic framebuffer tests, not a Java runtime claim."""
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
import zlib

from tests.roadmap_alpha_assets import probe


def _rgba(png):
    i = 8
    pieces = []
    while i < len(png):
        size = struct.unpack_from(">I", png, i)[0]
        if png[i+4:i+8] == b"IDAT":
            pieces.append(png[i+8:i+8+size])
        i += 12 + size
    pixels = zlib.decompress(b"".join(pieces))
    return [tuple(pixels[y*65+1+x*4:y*65+5+x*4]) for y in range(16) for x in range(16)]


class AlphaProbeTests(unittest.TestCase):
    def test_generated_texture_is_preserved_and_only_control_texture_is_changed(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, candidate, control = (root / p for p in ("source", "candidate", "control"))
            probe.build(source)
            result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", "generate-entity",
                                     str(source), str(candidate), "--geometry", "geometry.alpha_probe",
                                     "--texture", probe.SOURCE], check=True, capture_output=True)
            self.assertEqual(result.stderr, b"")
            initial = (source / probe.SOURCE).read_bytes()
            probe.control(candidate, control)
            self.assertEqual((candidate / probe.OUTPUT).read_bytes(), initial)
            self.assertEqual((control / probe.OUTPUT).read_bytes(), probe.texture(opaque=True))
            original_pixels = _rgba(initial)
            control_pixels = _rgba((control / probe.OUTPUT).read_bytes())
            self.assertEqual({pixel[:3] for pixel in original_pixels}, {(16, 255, 255)})
            self.assertEqual({pixel[:3] for pixel in control_pixels}, {(16, 255, 255)})
            self.assertEqual([p[3] for p in original_pixels],
                             [0 if 4 <= x < 12 and 4 <= y < 12 else 255 for y in range(16) for x in range(16)])
            self.assertEqual([p[3] for p in control_pixels], [255] * 256)
            for path in (candidate / "src").rglob("*"):
                relative = path.relative_to(candidate)
                if path.is_file() and relative.as_posix() != probe.OUTPUT:
                    self.assertEqual(path.read_bytes(), (control / relative).read_bytes())

    def test_expected_hole_passes_but_filled_missing_or_unstable_frame_does_not(self):
        gray, cyan = b"\x21\x23\x25", b"\x10\xaf\xaf"
        empty = probe.HEADER + gray * probe.SIDE**2

        def pane(fill, shift=0):
            return probe.HEADER + b"".join(
                cyan if (13 + shift <= x < 47 + shift and 13 <= y < 47
                         and (fill or not (22 + shift <= x < 38 + shift and 22 <= y < 38)))
                else gray
                for y in range(probe.SIDE) for x in range(probe.SIDE)
            )

        with TemporaryDirectory() as tmp:
            candidate, opaque = Path(tmp) / "candidate", Path(tmp) / "opaque"
            for directory in (candidate, opaque):
                directory.mkdir()
                for frame in ("before", "after"):
                    (directory / f"{frame}.ppm").write_bytes(empty)
            (opaque / "drawn.ppm").write_bytes(pane(True))
            for mode, image in (("valid hole", pane(False)), ("filled", pane(True)),
                                ("missing", empty), ("bad alignment", pane(False, shift=4))):
                with self.subTest(mode=mode):
                    (candidate / "drawn.ppm").write_bytes(image)
                    if mode == "valid hole":
                        probe._one_scene(candidate, opaque)
                    else:
                        with self.assertRaises(ValueError):
                            probe._one_scene(candidate, opaque)
            (candidate / "drawn.ppm").write_bytes(pane(False))
            (candidate / "after.ppm").write_bytes(probe.HEADER + gray * (probe.SIDE**2 - 1) + b"\x05\x05\x05")
            with self.assertRaisesRegex(ValueError, "drifted"):
                probe._one_scene(candidate, opaque)

            # Full public checker: the empty background in the hole has to be
            # visibly different in both runs, not merely stable within one.
            import shutil
            (candidate / "after.ppm").write_bytes(empty)
            both = Path(tmp) / "units"
            for branch, old in (("candidate", candidate), ("opaque", opaque)):
                for name in ("dark", "light"):
                    shutil.copytree(old, both / branch / name)
            c, o = both/"candidate", both/"opaque"
            with self.assertRaisesRegex(ValueError, "insufficient contrast"):
                probe.check(c, o)
            for branch in (c, o):
                for path in (branch/"light").glob("*.ppm"):
                    path.write_bytes(path.read_bytes().replace(gray, bytes([206]*3)))
            probe.check(c, o)
            with self.assertRaisesRegex(ValueError, "hole did not preserve"):
                probe.check(o, o)
            path = c/"light/drawn.ppm"
            buf = bytearray(path.read_bytes())
            offset = len(probe.HEADER) + 3*(32*probe.SIDE+32)
            buf[offset:offset+3] = gray  # Solid dark impostor over the light backdrop.
            path.write_bytes(buf)
            with self.assertRaisesRegex(ValueError, "hole did not preserve"):
                probe.check(c, o)
