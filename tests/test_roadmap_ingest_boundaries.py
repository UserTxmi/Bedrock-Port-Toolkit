"""Comment evidence is not conversion eligibility; fixtures are entirely original."""

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tests.fixtures import _pack, _zip


# Sibling families with real comment evidence; not supported by the emitter.
# Pairs differ only by a comment. Delimiters inside strings remain data.
_SIBLINGS = {
    "BP/trading/probe.json": (
        b'{"tiers":[], "note":"// literal"}',
        b'{"tiers":[], // line\r\n "note":"// literal"}',
    ),
    "RP/particles/probe.json": (
        b'{"particle_effect":{"note":"/* literal */"}}',
        b'{"particle_effect":{ // line\n"note":"/* literal */"}}',
    ),
    "RP/biomes_client.json": (
        b'{"biomes":{}}', b'/* synthetic header */\n{"biomes":{}}',
    ),
}


class DefinitionBoundaryTests(unittest.TestCase):
    def test_unsupported_siblings_change_diagnostics_not_emitted_outputs(self):
        bp, rp = _pack("gate", "Definition boundary", 720, extra=False)
        original = {f"BP/{k}": v for k, v in bp.items()} | {f"RP/{k}": v for k, v in rp.items()}
        snapshots = []
        with TemporaryDirectory() as root:
            source = Path(root) / "sample.mcaddon"
            for index in range(2):
                with self.subTest(commented=bool(index)):
                    _zip(original | {p: pair[index] for p, pair in _SIBLINGS.items()}, source)
                    input_bytes = source.read_bytes()
                    target = Path(root) / f"java-{index}"
                    proc = subprocess.run(
                        [sys.executable, "-B", "-m", "bedrock_port", "convert", str(source), str(target)],
                        capture_output=True, text=True, encoding="utf-8",
                    )
                    self.assertEqual((proc.returncode, proc.stderr), (0, ""))
                    report = json.loads(proc.stdout)
                    self.assertEqual(source.read_bytes(), input_bytes)
                    rows = {r["source"]: r for r in report["inventory"]["entries"]}
                    for path in _SIBLINGS:
                        self.assertEqual(rows[path]["status"], "unsupported")
                        self.assertEqual(rows[path]["reason"].startswith("invalid JSON:"), bool(index))
                    self.assertTrue(report["emitted"], "control fixture must actually emit")
                    snapshots.append((report["emitted"], {
                        p.relative_to(target).as_posix(): p.read_bytes()
                        for p in target.rglob("*") if p.is_file()
                    }))
        self.assertEqual(snapshots[0], snapshots[1])
