"""Exercise a recoverable input-selection mistake from a normal user folder."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tests.fixtures import build


_CHECKOUT = Path(__file__).resolve().parents[1]


def _snapshot(root):
    return {p.relative_to(root).as_posix(): (None if p.is_dir() else p.read_bytes())
            for p in root.rglob("*")}


class CliDeliveryTests(unittest.TestCase):
    def test_selecting_manifest_then_full_addon_recovers_without_losing_manual_work(self):
        with tempfile.TemporaryDirectory(prefix="bedrock-cli-delivery-") as temp:
            cwd = Path(temp) / "Mis add-ons"
            source, _ = build(cwd / "Arcilla 01")
            output = cwd / "Mod Java á"
            manual = output / "src/main/resources/notas.txt"
            manual.parent.mkdir(parents=True)
            manual.write_bytes("No sustituir.\n".encode("utf-8"))
            source_bytes = _snapshot(source)

            def convert(input_path):
                # Match an installed CLI invoked from the user's working folder;
                # only the test runner puts the clean checkout on the import path.
                return subprocess.run(
                    [sys.executable, "-B", "-s", "-m", "bedrock_port", "convert",
                     str(input_path.relative_to(cwd)), str(output.relative_to(cwd))],
                    cwd=cwd, env={**os.environ, "PYTHONPATH": str(_CHECKOUT), "PYTHONIOENCODING": "utf-8"},
                    capture_output=True, encoding="utf-8", timeout=30)

            # A manifest is valid JSON, but it is not an add-on by itself.
            before = _snapshot(output)
            rejected = convert(source / "Logic/manifest.json")
            self.assertEqual((rejected.returncode, rejected.stdout), (1, ""))
            self.assertTrue(rejected.stderr.startswith("error: invalid ZIP archive:"), rejected.stderr)
            self.assertEqual(_snapshot(output), before)
            self.assertEqual(_snapshot(source), source_bytes)

            recovered = convert(source)
            self.assertEqual((recovered.returncode, recovered.stderr), (0, ""))
            self.assertEqual(sorted(entry["id"] for entry in json.loads(recovered.stdout)["emitted"]),
                             ["claylab:chip", "claylab:tile", "claylab:tile_recipe"])
            after = _snapshot(output)
            manual_path = manual.relative_to(output).as_posix()
            self.assertEqual(after[manual_path], before[manual_path])
            self.assertIn(".bedrock-port-generated.json", after)
            rerun = convert(source)
            self.assertEqual((rerun.returncode, rerun.stdout, rerun.stderr), (0, recovered.stdout, ""))
            self.assertEqual(_snapshot(output), after)
            self.assertEqual(_snapshot(source), source_bytes)
