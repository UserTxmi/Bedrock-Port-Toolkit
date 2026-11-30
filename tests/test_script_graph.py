"""Public, in-memory script dependence reports."""
import json
import unittest

from bedrock_port.script_graph import DeclarativeAsset, EffectScope, ScriptModule, analyze_script_graph


ROOT = "scripts/main.js"
GEOMETRY = DeclarativeAsset("models/entity/test.geo.json", "geometry_bytes")
PLAYERS = DeclarativeAsset("entities/player.json", "players")
BLOCKS = DeclarativeAsset("blocks/tile.json", "blocks")
ITEMS = DeclarativeAsset("items/key.json", "items")


class ScriptGraphTests(unittest.TestCase):
    def analyze(self, modules, entries=(ROOT,), assets=(GEOMETRY, PLAYERS, BLOCKS, ITEMS)):
        report = analyze_script_graph("pack-id", entries, modules, assets)
        self.assertEqual(report, json.loads(json.dumps(report)))
        self.assertEqual(report["pack_uuid"], "pack-id")
        self.assertEqual(report["basis"], "standalone_artifact_only")
        return report

    def test_closed_graph_uses_all_roots_and_indirect_scopes(self):
        modules = (
            ScriptModule(ROOT, ("./nested/events.js",), EffectScope()),
            ScriptModule("scripts/nested/events.js", ("../effects.js", "@minecraft/server"), EffectScope()),
            ScriptModule("scripts/effects.js", effects=EffectScope(reads=("items",), writes=("players",),
                                                                  reaches=("blocks",))),
            ScriptModule("scripts/extra.js", effects=EffectScope(writes=("entities",))),
        )
        report = self.analyze(modules, (ROOT, "scripts/extra.js"))
        self.assertEqual(report["status"], "closed")
        self.assertEqual(report["entries"], [ROOT, "scripts/extra.js"])
        self.assertEqual(report["effects"], {"reads": ["items"], "writes": ["entities", "players"],
                                             "reaches": ["blocks"]})
        self.assertEqual(report["diagnostics"], [])
        self.assertEqual(report["edges"], [
            {"source": ROOT, "specifier": "./nested/events.js", "target": "scripts/nested/events.js", "status": "resolved"},
            {"source": "scripts/nested/events.js", "specifier": "../effects.js", "target": "scripts/effects.js", "status": "resolved"},
            {"source": "scripts/nested/events.js", "specifier": "@minecraft/server", "target": None, "status": "recognized_api"},
        ])
        self.assertEqual([(row["path"], row["status"], row["overlap"]) for row in report["assets"]], [
            (GEOMETRY.path, "independent", []), (PLAYERS.path, "dependent", ["writes"]),
            (BLOCKS.path, "dependent", ["reaches"]), (ITEMS.path, "dependent", ["reads"]),
        ])

    def test_declared_player_scope_proves_only_static_geometry_independent(self):
        asset = DeclarativeAsset("models/entity/not-proven.json", "custom_domain")
        report = self.analyze((ScriptModule(ROOT, effects=EffectScope(writes=("players",))),),
                              assets=(GEOMETRY, PLAYERS, BLOCKS, asset))
        self.assertEqual([row["status"] for row in report["assets"]],
                         ["independent", "dependent", "unknown", "unknown"])
        self.assertIn("bytes", report["assets"][0]["reason"])
        report = self.analyze((ScriptModule(ROOT, effects=EffectScope(reaches=("geometry_bytes",))),),
                              assets=(GEOMETRY,))
        self.assertEqual((report["assets"][0]["status"], report["assets"][0]["overlap"]),
                         ("dependent", ["reaches"]))

    def test_partial_graph_keeps_known_overlap_and_reachable_diagnostics(self):
        report = self.analyze((
            ScriptModule(ROOT, ("./dynamic.js", "./missing.js", "unknown-package"),
                         EffectScope(writes=("players",))),
            ScriptModule("scripts/dynamic.js", diagnostics=("line 2: dynamic import", "line 5: unknown call")),
        ))
        self.assertEqual(report["status"], "partial")
        self.assertEqual(report["reachable"], ["scripts/dynamic.js", ROOT])
        self.assertEqual([(row["code"], row["source"], row["detail"]) for row in report["diagnostics"]], [
            ("missing_effect_scope", "scripts/dynamic.js", None),
            ("module_diagnostic", "scripts/dynamic.js", "line 2: dynamic import"),
            ("module_diagnostic", "scripts/dynamic.js", "line 5: unknown call"),
            ("missing_module", ROOT, "./missing.js"),
            ("unknown_import", ROOT, "unknown-package"),
        ])
        self.assertEqual([row["status"] for row in report["assets"]],
                         ["unknown", "dependent", "unknown", "unknown"])

    def test_unknown_effect_scope_and_no_roots_fail_closed(self):
        cases = (((), (), "missing_entry"),
                 ((ROOT,), (ScriptModule(ROOT),), "missing_effect_scope"),
                 ((ROOT,), (), "missing_module"),
                 ((ROOT,), (ScriptModule(ROOT, effects=EffectScope(writes=("playrs",))),), "unknown_effect_domain"))
        for entries, modules, code in cases:
            with self.subTest(code=code):
                report = self.analyze(modules, entries)
                self.assertEqual(report["status"], "unknown")
                self.assertEqual([row["code"] for row in report["diagnostics"]], [code])
                self.assertTrue(all(row["status"] == "unknown" for row in report["assets"]))

    def test_recognized_module_cannot_hide_analyzer_diagnostics(self):
        report = self.analyze((ScriptModule(ROOT, ("@minecraft/server",), EffectScope(writes=("players",)),
                                           ("unknown method",)),))
        self.assertEqual(report["status"], "partial")
        self.assertEqual(report["edges"][0]["status"], "unknown_import")
        self.assertEqual(report["assets"][0]["status"], "unknown")
        self.assertIn("unknown method", [row["detail"] for row in report["diagnostics"]])

    def test_cycle_terminates_and_is_not_a_closed_proof(self):
        report = self.analyze((
            ScriptModule(ROOT, ("./other.js",), EffectScope()),
            ScriptModule("scripts/other.js", ("./main.js", "./other.js"), EffectScope()),
        ))
        self.assertEqual(report["reachable"], [ROOT, "scripts/other.js"])
        self.assertEqual(report["status"], "partial")
        self.assertEqual([(row["source"], row["detail"]) for row in report["diagnostics"]],
                         [("scripts/other.js", ROOT), ("scripts/other.js", "scripts/other.js")])
        self.assertTrue(all(row["code"] == "import_cycle" for row in report["diagnostics"]))
        self.assertEqual(report["assets"][0]["status"], "unknown")

    def test_rejects_escaping_or_noncanonical_entries_and_imports(self):
        for entry in (None, "../scripts/main.js", "/scripts/main.js", "C:/scripts/main.js",
                      "./scripts/main.js", "scripts//main.js", "scripts/./main.js", "scripts\\main.js"):
            with self.subTest(entry=entry):
                report = self.analyze((ScriptModule(ROOT, effects=EffectScope()),), (entry,))
                self.assertEqual((report["status"], report["reachable"]), ("unknown", []))
                self.assertEqual([row["code"] for row in report["diagnostics"]], ["invalid_entry"])
        for specifier in ("../../else.js", "/else.js", "C:/else.js", "./nested//else.js",
                          "./%2e%2e/else.js", "./path\\else.js", "./else.js?x", "./con.js", "./else"):
            with self.subTest(specifier=specifier):
                report = self.analyze((ScriptModule(ROOT, (specifier,), EffectScope()),))
                self.assertEqual(report["status"], "partial")
                self.assertEqual(report["edges"][0]["target"], None)
                self.assertEqual([row["code"] for row in report["diagnostics"]], ["invalid_import"])

    def test_duplicate_and_nonexact_module_paths_are_not_resolved(self):
        target = "scripts/child.js"
        for paths, code in (((target, target), "ambiguous_module"),
                            ((target, "scripts/Child.js"), "ambiguous_module"),
                            (("scripts/Child.js",), "module_case_mismatch")):
            with self.subTest(paths=paths):
                report = self.analyze((ScriptModule(ROOT, ("./child.js",), EffectScope()),
                                       *(ScriptModule(path, effects=EffectScope()) for path in paths)))
                self.assertEqual(report["reachable"], [ROOT])
                self.assertEqual(report["edges"][0]["target"], None)
                self.assertEqual([(row["code"], row["detail"]) for row in report["diagnostics"]],
                                 [(code, "./child.js")])
                self.assertEqual(report["assets"][0]["status"], "unknown")

    def test_ambiguous_parent_spellings_and_file_directory_aliases(self):
        legacy = "scripts/util.js"
        main = "scripts/util.js/entry.js"
        cases = ((ROOT, "Scripts/other.js"), (main, legacy))
        for entry, conflict in cases:
            with self.subTest(conflict=conflict):
                report = self.analyze((ScriptModule(entry, effects=EffectScope()),
                                       ScriptModule(conflict, effects=EffectScope())), (entry,))
                self.assertEqual((report["status"], report["reachable"]), ("unknown", []))
                self.assertEqual([row["code"] for row in report["diagnostics"]], ["ambiguous_module"])
                self.assertEqual(report["assets"][0]["status"], "unknown")

    def test_invalid_asset_path_never_receives_independence(self):
        report = self.analyze((ScriptModule(ROOT, effects=EffectScope()),),
                              assets=(DeclarativeAsset("../outside.geo.json", "geometry_bytes"),))
        self.assertEqual(report["status"], "closed")
        self.assertEqual(report["assets"], [{"path": "../outside.geo.json", "domain": "geometry_bytes",
                                            "status": "unknown", "overlap": [],
                                            "reason": "asset path is not canonical"}])

    def test_invalid_inventory_cannot_be_used_as_positive_proof(self):
        report = self.analyze((ScriptModule(ROOT, effects=EffectScope()), ScriptModule("./scripts/main.js")))
        self.assertEqual(report["reachable"], [ROOT])
        self.assertEqual(report["status"], "partial")
        self.assertEqual([(row["code"], row["source"]) for row in report["diagnostics"]],
                         [("invalid_module_path", "./scripts/main.js")])
        self.assertEqual(report["assets"][0]["status"], "unknown")

    def test_preserve_exact_pack_local_resolution_and_ignore_unreachable_code(self):
        modules = (ScriptModule(ROOT, effects=EffectScope()),
                   ScriptModule("scripts/unreachable.js", ("do-not-resolve",), diagnostics=("do not inspect",)))
        report = self.analyze(modules)
        self.assertEqual(report, self.analyze(tuple(reversed(modules))))
        self.assertEqual(report["reachable"], [ROOT])
        self.assertEqual(report["edges"], [])
        self.assertEqual(report["diagnostics"], [])
        self.assertEqual(report["assets"][0]["status"], "independent")
