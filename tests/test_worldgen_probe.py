import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class WorldgenProbeTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.candidate = self.root / "candidate.json"
        self.control = self.root / "control.json"
        self.sample = dict(version="26.3", dimension="minecraft:overworld",
                           noise="minecraft:overworld", seed=62231,
                           marker="minecraft:emerald_block", min_y=-32, max_y=-16,
                           chunks=[dict(x=x, z=z, full=True, count=0)
                                   for x in range(32, 36) for z in range(32, 36)])

    def cli(self, *args):
        return subprocess.run([sys.executable, "-B", "-m", "tests.worldgen_probe", *map(str, args)],
                              text=True, encoding="utf-8", capture_output=True)

    def check(self, candidate, control, *args):
        self.candidate.write_text(json.dumps(candidate), encoding="utf-8")
        self.control.write_text(json.dumps(control), encoding="utf-8")
        before = {p.name: p.read_bytes() for p in self.root.iterdir()}
        result = self.cli("check", self.root, *args)
        self.assertEqual({p.name: p.read_bytes() for p in self.root.iterdir()}, before)
        return result.returncode, result.stdout, result.stderr

    def test_fixed_full_sample_with_positive_candidate_and_zero_control(self):
        positive = copy.deepcopy(self.sample)
        positive["chunks"][0]["count"] = 12
        positive["chunks"][-1]["count"] = 8
        self.assertEqual(self.check(positive, self.sample),
                         (0, "worldgen probe: 16 chunks per world; candidate=20; control=0\n", ""))

    def test_requires_candidate_presence_and_unattached_control(self):
        self.assertEqual(self.check(self.sample, self.sample),
                         (1, "", "worldgen probe: candidate has no marker blocks\n"))
        contaminated = copy.deepcopy(self.sample)
        contaminated["chunks"][0]["count"] = 1
        self.assertEqual(self.check(contaminated, contaminated),
                         (1, "", "worldgen probe: control contains marker blocks\n"))

    def test_rejects_wrong_world_metadata(self):
        for field, value in (("version", "26.2"), ("dimension", "minecraft:the_nether"),
                             ("noise", "minecraft:flat"), ("seed", 123),
                             ("marker", "minecraft:stone"), ("min_y", -33), ("max_y", -15)):
            changed = dict(self.sample, **{field: value})
            with self.subTest(field=field):
                self.assertEqual(self.check(changed, self.sample),
                                 (1, "", f"worldgen probe: candidate.json: unexpected {field}\n"))

    def test_rejects_missing_duplicate_incomplete_and_impossible_chunk_counts(self):
        chunks = self.sample["chunks"]
        for invalid in (chunks[:-1], chunks[:-1] + chunks[:1],
                        [dict(chunks[0], x=36), *chunks[1:]],
                        [dict(chunks[0], full=False), *chunks[1:]],
                        *([dict(chunks[0], count=count), *chunks[1:]]
                          for count in (-1, 4353, True))):
            with self.subTest(invalid=invalid):
                self.assertEqual(self.check(dict(self.sample, chunks=invalid), self.sample),
                                 (1, "", "worldgen probe: candidate.json: invalid full chunk sample\n"))

    def test_custom_marker_and_malformed_evidence(self):
        control = dict(self.sample, marker="probe:marker")
        candidate = copy.deepcopy(control)
        candidate["chunks"][0]["count"] = 1
        self.assertEqual(self.check(candidate, control, "--marker", "probe:marker"),
                         (0, "worldgen probe: 16 chunks per world; candidate=1; control=0\n", ""))
        self.candidate.write_text("{", encoding="utf-8")
        rejected = self.cli("check", self.root)
        self.assertEqual((rejected.returncode, rejected.stdout, rejected.stderr),
                         (1, "", "worldgen probe: candidate.json: missing or invalid JSON\n"))
        self.assertEqual(self.candidate.read_text(encoding="utf-8"), "{")

    def test_run_requires_fresh_output(self):
        result = self.cli("run", self.root / "candidate", self.root / "control", self.root,
                          "--gradle", "unused", "--cache", self.root / "cache")
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (1, "", "worldgen probe: output directory must not already exist\n"))
        self.assertEqual(list(self.root.iterdir()), [])
