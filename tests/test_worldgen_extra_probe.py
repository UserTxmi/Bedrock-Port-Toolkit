"""Public CLI checks that retained native samples fail closed."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class ExtraProbeTests(unittest.TestCase):
    def test_check_accepts_only_matched_biome_and_height_evidence(self):
        def report(candidate):
            chunks = []
            for biome, x0, z0 in (("desert", 88, -200), ("plains", -16, 32)):
                for x in range(x0, x0 + 2):
                    for z in range(z0, z0 + 2):
                        ore = [0] * 384
                        if candidate:
                            ore[34] = ore[46] = 1
                        chunks.append(dict(x=x, z=z, biome=f"minecraft:{biome}", full=True,
                                           decoration=int(candidate and biome == "desert"),
                                           eligible_columns=256, ore=ore, terrain="a" * 64))
            return dict(version="26.3", dimension="minecraft:overworld", noise="minecraft:overworld",
                        seed=62231, min_y=-64, max_y=319, chunks=chunks)

        candidate, control = report(True), report(False)

        def change(label, field, value, index=0):
            pair = copy.deepcopy([candidate, control])
            pair[label]["chunks"][index][field] = value
            return pair

        def ore_at(y, *, single=False):
            ore = [0] * 384 if single else candidate["chunks"][0]["ore"].copy()
            ore[y + 64] = 1
            return ore

        no_decoration = copy.deepcopy(candidate)
        flat_ore = copy.deepcopy(candidate)
        substituted = copy.deepcopy([candidate, control])
        for chunk in no_decoration["chunks"]:
            chunk["decoration"] = 0
        for chunk in flat_ore["chunks"]:
            chunk["ore"] = ore_at(-30, single=True)
        impossible = change(0, "decoration", 2)
        for evidence in impossible:
            evidence["chunks"][0]["eligible_columns"] = 1
        for evidence in substituted:
            for chunk in evidence["chunks"]:
                chunk["x"] += 8

        cases = [
            ("valid", [candidate, control], 0,
             "worldgen extra probe: desert=4; plains=0; control=0; ore=16 at Y=-30:8,-18:8; control ore=0\n"),
            ("missing decoration", [no_decoration, control], 1, "no desert decoration"),
            ("excluded decoration", change(0, "decoration", 1, 4), 1, "decoration in excluded biome"),
            ("ambient marker", change(1, "decoration", 1), 1, "control contains decoration"),
            ("ineligible terrain", change(1, "eligible_columns", 0, 4), 1, "invalid eligible columns"),
            ("different terrain", change(1, "terrain", "b" * 64), 1, "candidate/control terrain differs"),
            ("low leakage", change(0, "ore", ore_at(-40)), 1, "ore outside conservative height bounds"),
            ("high leakage", change(0, "ore", ore_at(-10)), 1, "ore outside conservative height bounds"),
            ("one occupied Y", [flat_ore, control], 1, "ore did not occupy multiple origin heights"),
            ("ambient ore", change(1, "ore", ore_at(-30, single=True)), 1, "control contains ore"),
            ("duplicate chunk", change(0, "z", -199), 1, "invalid full chunk sample"),
            ("impossible placement count", impossible, 1, "invalid eligible columns"),
            ("substitute region", substituted, 1, "invalid full chunk sample"),
        ]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, pair, code, message in cases:
                with self.subTest(name=name):
                    snapshots = {}
                    for label, evidence in zip(("candidate", "control"), pair):
                        path = root / f"{label}.json"
                        snapshots[path] = json.dumps(evidence).encode()
                        path.write_bytes(snapshots[path])
                    result = subprocess.run([sys.executable, "-B", "-m", "tests.worldgen_extra_probe",
                                             "check", directory], capture_output=True, text=True)
                    expected = (code, message if not code else "",
                                f"worldgen extra probe: {message}\n" if code else "")
                    self.assertEqual((result.returncode, result.stdout, result.stderr), expected)
                    self.assertEqual({p: p.read_bytes() for p in snapshots}, snapshots)
                    self.assertEqual(set(root.iterdir()), set(snapshots))
