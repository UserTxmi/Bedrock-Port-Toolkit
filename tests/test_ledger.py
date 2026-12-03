from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tests import recipe_metadata_probe
from tests.fixtures import build
from tests.test_convert import GAMETEST_RESOURCES, LEDGER, RESOURCES, snapshot


class LedgerTests(unittest.TestCase):
    def test_manual_placer_resources_block_refresh_without_writes(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            source = root / "placer"
            baseline, _ = build(root)
            recipe_metadata_probe.build(source, placer=True)

            def convert(addon, destination):
                return subprocess.run([sys.executable, "-B", "-m", "bedrock_port", "convert",
                                       str(addon), str(destination)], capture_output=True, text=True, encoding="utf-8")

            for directory in ("items", "blockstates"):
                for alias in (False, True):
                    with self.subTest(directory=directory, alias=alias):
                        output = root / f"{directory}-{alias}"
                        result = convert(baseline, output)
                        self.assertEqual((result.returncode, result.stderr), (0, ""))
                        relative = f"assets/recipe_metadata_probe/{directory}/placer.json"
                        manual = f"src/main/resources/{relative.upper() if alias else relative}"
                        (output / manual).parent.mkdir(parents=True)
                        (output / manual).write_bytes(b"handwritten")
                        before = snapshot(output)

                        result = convert(source, output)
                        self.assertEqual(snapshot(output), before)
                        self.assertEqual((result.returncode, result.stdout, result.stderr),
                                         (1, "", f"error: conflicting generated resource: {manual!r}\n"))

    def test_refresh_preserves_manual_resource_when_no_longer_emitted(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            source, output = root / "placer", root / "fabric"
            baseline, _ = build(root)
            recipe_metadata_probe.build(source, placer=True)

            def convert(addon, destination):
                result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", "convert",
                                         str(addon), str(destination)], capture_output=True, text=True, encoding="utf-8")
                return result.returncode, result.stdout, result.stderr

            code, _, stderr = convert(source, output)
            self.assertEqual((code, stderr), (0, ""))
            relative = "assets/recipe_metadata_probe/items/placer.json"
            self.assertTrue((output / RESOURCES / relative).is_file())
            manual = f"src/main/resources/{relative}"
            (output / manual).parent.mkdir(parents=True)
            (output / manual).write_bytes(b"handwritten")
            fresh = root / "fresh"
            expected = convert(baseline, fresh)
            self.assertEqual((expected[0], expected[2]), (0, ""))
            self.assertEqual(convert(baseline, output), expected)
            self.assertEqual(snapshot(output), {**snapshot(fresh), manual: b"handwritten"})

    def test_rejects_forged_claim_outside_generated_shapes_without_writes(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            source, alternate = build(root)
            command = [sys.executable, "-B", "-m", "bedrock_port", "convert"]
            output = root / "fabric"
            def convert(addon):
                return subprocess.run([*command, str(addon), str(output)], capture_output=True,
                                      text=True, encoding="utf-8")

            result = convert(source)
            self.assertEqual((result.returncode, result.stderr), (0, ""))
            ledger = output / LEDGER
            original_manifest = json.loads(ledger.read_bytes())
            for relative in ("src/main/resources/manual.txt", f"{GAMETEST_RESOURCES}/manual.txt"):
                with self.subTest(relative=relative):
                    manual = b"handwritten\x00\r\n"
                    (output / relative).write_bytes(manual)
                    manifest = {"files": {**original_manifest["files"], relative: sha256(manual).hexdigest()}}
                    ledger.write_text(json.dumps(manifest), encoding="utf-8")
                    before = snapshot(output)
                    result = convert(alternate)
                    self.assertEqual(result.returncode, 1)
                    self.assertEqual((result.stdout, result.stderr),
                                     ("", "error: invalid generated ownership manifest\n"))
                    self.assertEqual(snapshot(output), before)
