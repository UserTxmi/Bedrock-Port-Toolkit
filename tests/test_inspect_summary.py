import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tests.fixtures import _bytes, _pack, _zip, build


class InspectSummaryTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)

    def cli(self, *args, encoding="utf-8"):
        return subprocess.run([sys.executable, "-B", "-m", "bedrock_port", *map(str, args)],
                              text=True, encoding=encoding, capture_output=True,
                              env={**os.environ, "PYTHONIOENCODING": encoding})

    def summary(self, source, *, encoding="utf-8"):
        result = self.cli("inspect", source, "--summary", encoding=encoding)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        body, duration = result.stdout.rstrip("\n").rsplit("\n", 1)
        self.assertRegex(duration, r"^Analysis duration: [0-9]+\.[0-9]{3} s$")
        self.assertTrue(result.stdout.endswith(duration + "\n"))
        return body

    def test_large_archive_ranks_reasons_and_bounds_the_summary(self):
        _, resources = _pack("large", "Large", 400, extra=False)
        kinds = {"entity": 2464, "unknown_0": 3, "unknown_1": 2,
                 **{f"unknown_{index}": 1 for index in range(2, 11)}}
        files = {"00/manifest.json": resources["manifest.json"]}
        files.update({f"00/defs/{kind}_{index}.json": {f"minecraft:{kind}": {}}
                      for kind, count in kinds.items() for index in range(count)})
        for index in range(1, 12):
            _, pack = _pack("empty", f"Empty {index:02d}", 500 + index * 10, extra=False)
            files[f"{index:02d}/manifest.json"] = pack["manifest.json"]
        source = self.root / "large.mcaddon"
        _zip(files, source)
        before = source.read_bytes()
        summary = self.summary(source)
        self.assertEqual(source.read_bytes(), before)
        self.assertEqual(summary, "\n".join([
            "Inspect summary (conversion planning only; no output generated or gameplay verified)",
            "Packs (12):", "  Large resources v1.0.0 (resources)",
            *[f"  Empty {index:02d} resources v1.0.0 (resources)" for index in range(1, 10)],
            "  (2 more packs)",
            "Total analyzed entries: 2478", "Automatic: 0", "Manual: 0", "Unsupported: 2478",
            "Automatic conversion coverage: 0.0%", "",
            "By content category (automatic / manual / unsupported):",
            "  entity: 0 / 0 / 2464", "  unknown_0: 0 / 0 / 3", "  unknown_1: 0 / 0 / 2",
            *[f"  unknown_{index}: 0 / 0 / 1" for index in (10, 2, 3, 4, 5, 6, 7)],
            "  Other (2 categories): 0 / 0 / 2", "", "Top reported reasons:",
            *[f"  {kinds[kind]} x unsupported definition type: minecraft:{kind}"
              for kind in ("entity", "unknown_0", "unknown_1", "unknown_10", "unknown_2")],
            "  (7 more distinct reasons)",
        ]))

    def test_empty_inventory_has_zero_coverage(self):
        _, resources = _pack("empty", "Empty", 500, extra=False)
        source = self.root / "empty.mcpack"
        _zip({"manifest.json": resources["manifest.json"]}, source)
        self.assertEqual(self.summary(source), """Inspect summary (conversion planning only; no output generated or gameplay verified)
Packs (1):
  Empty resources v1.0.0 (resources)
Total analyzed entries: 0
Automatic: 0
Manual: 0
Unsupported: 0
Automatic conversion coverage: 0.0%

By content category (automatic / manual / unsupported):
  None

Top reported reasons:
  None""")

    def test_multipack_summary_matches_effective_json_inventory(self):
        behavior, resources = _pack("mixed", "Mixed", 600, extra=False)
        blocked, own_resources = _pack("blocked", "Blocked", 700, extra=False)
        blocked_manifest = blocked["manifest.json"]
        blocked_manifest["dependencies"].append({"module_name": "@minecraft/server", "version": "2.0.0"})
        manifest = resources["manifest.json"]
        manifest["format_version"] = 3
        manifest["header"].update(version="2.1.0-rc.1+fixture", min_engine_version="1.20.0")
        manifest["modules"][0]["version"] = "1.0.0"
        manifest = behavior["manifest.json"]
        manifest["format_version"] = 3
        manifest["header"].update(version="1.0.0", min_engine_version="1.20.0")
        manifest["modules"][0]["version"] = "1.0.0"
        manifest["dependencies"][0]["version"] = "2.1.0-rc.1+fixture"
        # A manual entry can be planned rather than unsupported by status.
        behavior["features/vein.json"] = {"format_version": "1.13.0", "minecraft:ore_feature": {
            "description": {"identifier": "mixed:vein"}, "count": 8,
            "replace_rules": [{"places_block": "minecraft:emerald_block", "may_replace": ["minecraft:stone"]}],
        }}
        source = self.root / "mixed.mcaddon"
        _zip({f"{prefix}/{path}": value
              for prefix, pack in (("A-art", resources), ("B-logic", behavior), ("C-art", own_resources),
                                   ("D-logic", {"manifest.json": blocked_manifest,
                                                "blocks/tile.json": blocked["blocks/tile.json"]}))
              for path, value in pack.items()}, source)

        before = source.read_bytes()
        default = self.cli("inspect", source)
        self.assertEqual((default.returncode, default.stderr), (0, ""))
        report = json.loads(default.stdout)
        self.assertEqual(default.stdout, json.dumps(report, indent=2, sort_keys=True) + "\n")
        self.assertEqual(report["compatibility_totals"], {"automatic": 3, "manual": 1, "unsupported": 1})
        self.assertEqual(report["individual_eligibility_totals"]["eligible"], 1)
        self.assertEqual(self.summary(source), """Inspect summary (conversion planning only; no output generated or gameplay verified)
Packs (4):
  Mixed resources v2.1.0-rc.1+fixture (resources)
  Mixed data v1.0.0 (data)
  Blocked resources v1.0.0 (resources)
  Blocked data v1.0.0 (data)
Total analyzed entries: 5
Automatic: 3
Manual: 1
Unsupported: 1
Automatic conversion coverage: 60.0%

By content category (automatic / manual / unsupported):
  block: 1 / 0 / 1
  item: 1 / 0 / 0
  recipe_shaped: 1 / 0 / 0
  world_feature: 0 / 1 / 0

Top reported reasons:
  1 x unsupported module dependency: @minecraft/server""")
        after = self.cli("inspect", source)
        self.assertEqual((after.returncode, after.stdout, after.stderr), (0, default.stdout, ""))
        self.assertEqual(source.read_bytes(), before)

    def test_summary_keeps_input_errors_read_only(self):
        source = self.root / "invalid"
        source.mkdir()
        sentinel = source / "notes.txt"
        sentinel.write_bytes(_bytes("Unchanged"))
        result = self.cli("inspect", source, "--summary")
        self.assertEqual((result.returncode, result.stdout, result.stderr), (1, "", "error: no manifest.json found\n"))
        self.assertEqual(list(source.iterdir()), [sentinel])
        self.assertEqual(sentinel.read_bytes(), b"Unchanged")

    def test_summary_escapes_only_characters_stdout_cannot_encode(self):
        _, resources = _pack("unicode", "Café Ω", 800, extra=False)
        source = self.root / "unicode.mcpack"
        _zip({"manifest.json": resources["manifest.json"]}, source)
        before = source.read_bytes()

        unicode_summary = self.summary(source)
        self.assertIn("\n  Café Ω resources v1.0.0 (resources)\n", unicode_summary)
        self.assertEqual(self.summary(source, encoding="cp1252"), unicode_summary.replace("Ω", r"\u03a9"))

        default = self.cli("inspect", source)
        legacy_encoding = self.cli("inspect", source, encoding="cp1252")
        self.assertEqual((default.returncode, default.stderr), (0, ""))
        self.assertEqual((legacy_encoding.returncode, legacy_encoding.stdout, legacy_encoding.stderr),
                         (0, default.stdout, ""))
        self.assertIn(r'Caf\u00e9 \u03a9 resources', default.stdout)
        self.assertEqual(source.read_bytes(), before)

    def test_inspect_help_describes_summary_and_default(self):
        result = self.cli("inspect", "--help")
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        usage = result.stdout.split("\n\n", 1)[0]
        self.assertIn("inspect [-h] [--rotation {0,90,180,270}] input [--summary]", " ".join(usage.split()))
        self.assertIn("--summary show a concise compatibility summary (default: full JSON report)",
                      " ".join(result.stdout.split()))

    def test_default_inspection_still_matches_existing_conversion_inventory(self):
        source, _ = build(self.root)
        inspected = self.cli("inspect", source, "--rotation", 90)
        converted = self.cli("convert", source, self.root / "fabric", "--rotation", 90)
        self.assertEqual((inspected.returncode, inspected.stderr), (0, ""))
        self.assertEqual((converted.returncode, converted.stderr), (0, ""))
        inventory = json.loads(converted.stdout)["inventory"]
        self.assertEqual(inventory["compatibility_totals"], {"automatic": 3, "manual": 0, "unsupported": 0})
        self.assertEqual(inspected.stdout, json.dumps(inventory, indent=2, sort_keys=True) + "\n")
