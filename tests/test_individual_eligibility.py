"""CLI evidence for declarative eligibility without converting scripts."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tests.fixtures import _bytes, _pack, _uuid, build
from tests.test_world_rules import native_surface_rule


class IndividualEligibilityTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.source, _ = build(self.root)
        self.bp = "Logic/manifest.json"
        self.rp = "Art/Nested/manifest.json"

    def write(self, path, document):
        target = self.source / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(_bytes(document))

    def change(self, path, edit):
        document = json.loads((self.source / path).read_bytes())
        edit(document)
        self.write(path, document)

    def cli(self, command, *args):
        def snapshot():
            return {path: path.read_bytes() for path in self.source.rglob("*") if path.is_file()}

        before = snapshot()
        result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", command, str(self.source), *map(str, args)],
                                capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(snapshot(), before)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        report = json.loads(result.stdout)
        self.assertEqual(result.stdout, json.dumps(report, indent=2, sort_keys=True) + "\n")
        return report

    def ore(self, identifier, target):
        return {"format_version": "1.13.0", "minecraft:ore_feature": {
            "description": {"identifier": identifier}, "count": 8,
            "replace_rules": [{"places_block": target, "may_replace": ["minecraft:stone"]}],
        }}

    def test_inherited_script_blockers_keep_static_candidates_out_of_emission(self):
        clean = self.cli("inspect")
        self.assertNotIn("individual_eligibility_totals", clean)
        self.assertTrue(all("whole_pack" not in pack for pack in clean["packs"]))
        self.assertTrue(all("individual_eligibility" not in row for row in clean["entries"]))
        self.change(self.rp, lambda doc: doc["modules"].append({
            "type": "script", "uuid": _uuid(190), "version": [1, 0, 0], "entry": "scripts/main.js",
        }))
        self.write("Art/Nested/scripts/main.js", "// Original fixture; no Java counterpart.\n")
        self.write("Logic/features/vein.json", self.ore("claylab:vein", "claylab:tile"))
        self.write("Logic/features/wrapper.json", {"format_version": "1.13.0", "minecraft:aggregate_feature": {
            "description": {"identifier": "claylab:wrapper"}, "features": ["claylab:vein"],
        }})
        rule = native_surface_rule()
        rule["minecraft:feature_rules"]["description"]["places_feature"] = "claylab:wrapper"
        self.write("Logic/feature_rules/vein.json", rule)
        self.change("Logic/items/minerals/chip.json", lambda doc: doc["minecraft:item"]["components"].update({
            "minecraft:glint": False,
        }))
        unrelated, _ = _pack("unrelated", "Unrelated", 200, extra=False)
        manifest = unrelated["manifest.json"]
        manifest.pop("dependencies")
        self.write("Independent/manifest.json", manifest)
        independent = "Independent/features/vein.json"
        self.write(independent, self.ore("unrelated:vein", "minecraft:emerald_block"))

        report = self.cli("inspect")
        rp, independent_pack, bp = report["packs"]
        self.assertNotIn("whole_pack", independent_pack)
        self.assertEqual(independent_pack["issues"], [])
        blocker = "unsupported manifest module: script"
        for pack in (rp, bp):
            self.assertEqual(pack["issues"], [blocker])
            self.assertEqual(pack["whole_pack"], {
                "status": "blocked", "script_blockers": [{"pack_uuid": rp["uuid"], "reason": blocker}],
                "script_side_effects": "unknown", "parity": "not_verified",
            })
        self.assertEqual(report["compatibility_totals"], {"automatic": 0, "manual": 1, "unsupported": 7})
        self.assertEqual(report["individual_eligibility_totals"], {"eligible": 1, "partial": 3, "manual": 0, "unsupported": 3})
        rows = {row["source"]: row for row in report["entries"]}
        unaffected = rows.pop(independent)
        self.assertNotIn("individual_eligibility", unaffected)
        self.assertEqual((unaffected["status"], unaffected["compatibility"]), ("planned", "manual"))
        diagnoses = {
            "Art/Nested/scripts/main.js": ("unsupported", "unsupported resources content: scripts"),
            "Logic/blocks/tile.json": ("eligible", None),
            "Logic/items/minerals/chip.json": ("unsupported", "unsupported components: minecraft:glint"),
            "Logic/recipes/tile.json": ("unsupported", "unresolved recipe item: claylab:chip"),
            "Logic/features/vein.json": ("partial", None),
            "Logic/features/wrapper.json": ("partial", None),
            "Logic/feature_rules/vein.json": ("partial", None),
        }
        self.assertEqual(set(rows), set(diagnoses))
        for source, (status, reason) in diagnoses.items():
            with self.subTest(source=source):
                row = rows[source]
                eligibility = row["individual_eligibility"]
                self.assertEqual((row["compatibility"], row["status"]), ("unsupported", "unsupported"))
                self.assertEqual(row["reason"], blocker if row["id"] is not None else reason)
                self.assertEqual((eligibility["basis"], eligibility["status"], eligibility.get("reason")),
                                 ("declarative_only", status, reason))
                if status == "partial":
                    self.assertTrue(any("vein shape" in text for text in eligibility["limitations"]))
                    self.assertEqual(row["data"]["emission"], "not_planned")
        output = self.root / "fabric"
        conversion = self.cli("convert", output)
        self.assertEqual(conversion["inventory"], report)
        self.assertEqual(conversion["counts"], {"emitted": 1, "planned": 1, "unsupported": 7})
        self.assertEqual([(row["id"], row["type"]) for row in conversion["emitted"]],
                         [("unrelated:vein", "world_feature")])
        self.assertEqual([p.relative_to(output).as_posix() for p in output.rglob("*") if p.is_file()
                          and (p.suffix == ".js" or "worldgen" in p.parts)],
                         ["src/generated/main/resources/data/unrelated/worldgen/feature/vein.json"])

    def test_api_only_diagnosis_does_not_waive_uuid_versions_or_unknown_modules(self):
        def add_dependencies(doc):
            doc["dependencies"][0]["version"] = [2, 0, 0]
            doc["dependencies"].extend([
                {"module_name": "@minecraft/server", "version": "2.0.0"},
                {"module_name": "@fixture/unknown", "version": "1.0.0"},
                {"uuid": _uuid(909), "version": [1, 0, 0]},
            ])

        self.change(self.bp, add_dependencies)
        report = self.cli("inspect")
        rp, bp = report["packs"]
        self.assertNotIn("whole_pack", rp)
        script = "unsupported module dependency: @minecraft/server"
        retained = ["unsupported module dependency: @fixture/unknown",
                    f"unresolved pack dependency: {rp['uuid']} @ 2.0.0",
                    f"unresolved pack dependency: {_uuid(909)} @ 1.0.0"]
        self.assertEqual(bp["issues"], [script, *retained])
        self.assertEqual(bp["whole_pack"]["script_blockers"], [{"pack_uuid": bp["uuid"], "reason": script}])
        self.assertEqual(report["individual_eligibility_totals"], {"eligible": 0, "partial": 0, "manual": 0, "unsupported": 3})
        self.assertEqual(report["compatibility_totals"], {"automatic": 0, "manual": 0, "unsupported": 3})
        self.assertEqual({row["reason"] for row in report["entries"]}, {"; ".join([script, *retained])})
        self.assertEqual([row["individual_eligibility"] for row in report["entries"]], [
            {"basis": "declarative_only", "status": "unsupported", "reason": "; ".join(retained)},
        ] * 3)
        conversion = self.cli("convert", self.root / "fabric")
        self.assertEqual(conversion["inventory"], report)
        self.assertEqual(conversion["counts"], {"emitted": 0, "planned": 0, "unsupported": 3})
        self.assertEqual(conversion["emitted"], [])

    def test_worldgen_diagnosis_follows_missing_unsupported_ambiguous_and_cyclic_targets(self):
        self.write("Logic/features/missing.json", self.ore("claylab:missing", "claylab:absent"))
        self.write("Logic/features/first.json", self.ore("claylab:duplicate", "claylab:tile"))
        self.write("Logic/features/second.json", self.ore("claylab:duplicate", "claylab:tile"))
        broken = self.ore("claylab:broken", "claylab:tile")
        broken["minecraft:ore_feature"]["unexpected"] = True
        self.write("Logic/features/broken.json", broken)
        self.write("Logic/features/cycle.json", {"format_version": "1.13.0", "minecraft:aggregate_feature": {
            "description": {"identifier": "claylab:cycle"}, "features": ["claylab:cycle"],
        }})
        for target in ("missing", "duplicate", "broken", "cycle"):
            rule = native_surface_rule()
            rule["minecraft:feature_rules"]["description"].update(
                identifier=f"claylab:{target}_rule", places_feature=f"claylab:{target}")
            self.write(f"Logic/feature_rules/{target}.json", rule)
        # The exact graph diagnostics must survive the script-only counterfactual.
        clean = {row["source"]: row for row in self.cli("inspect")["entries"] if row["type"] in {
            "world_feature", "feature_rule",
        }}
        self.assertEqual(len(clean), 9)
        self.assertTrue(all(row["status"] == "unsupported" for row in clean.values()))
        self.assertEqual(clean["Logic/features/missing.json"]["reason"],
                         "replace_rules[0].places_block: unresolved block claylab:absent")
        self.assertEqual(clean["Logic/features/broken.json"]["reason"], "unsupported ore_feature fields: unexpected")
        self.assertEqual(clean["Logic/feature_rules/duplicate.json"]["reason"],
                         "unresolved configured feature: claylab:duplicate (duplicate world_feature identifier: claylab:duplicate)")
        self.assertIn("cyclic configured feature dependency", clean["Logic/features/cycle.json"]["reason"])
        self.assertIn("cyclic configured feature dependency", clean["Logic/feature_rules/cycle.json"]["reason"])
        self.change(self.bp, lambda doc: doc["dependencies"].append({
            "module_name": "@minecraft/server", "version": "2.0.0",
        }))
        report = self.cli("inspect")
        rows = {row["source"]: row for row in report["entries"]}
        manual = sum(row["compatibility"] == "manual" for row in clean.values())
        self.assertEqual(report["individual_eligibility_totals"], {
            "eligible": 3, "partial": 0, "manual": manual, "unsupported": 9 - manual,
        })
        self.assertEqual(report["compatibility_totals"], {"automatic": 0, "manual": 0, "unsupported": 12})
        for source, baseline in clean.items():
            with self.subTest(source=source):
                row = rows[source]
                self.assertEqual((row["status"], row["reason"], row["data"]["emission"]),
                                 ("unsupported", "unsupported module dependency: @minecraft/server", "not_planned"))
                self.assertEqual(row["individual_eligibility"], {
                    "basis": "declarative_only", "status": baseline["compatibility"], "reason": baseline["reason"],
                })
        conversion = self.cli("convert", self.root / "fabric")
        self.assertEqual(conversion["inventory"], report)
        self.assertEqual(conversion["counts"], {"emitted": 0, "planned": 0, "unsupported": 12})
        self.assertEqual(conversion["emitted"], [])
