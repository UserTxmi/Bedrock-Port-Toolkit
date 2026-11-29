from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tests.fixtures import build
from tests.test_convert import GAMETEST_RESOURCES, LEDGER, snapshot


class LedgerTests(unittest.TestCase):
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
