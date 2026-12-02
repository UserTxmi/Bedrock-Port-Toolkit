"""Public CLI regressions for evidence-scoped Bedrock line comments."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tests.fixtures import _bytes, _pack, _uuid, _zip


_CLIP = "animation.synthetic.move"
_BONE = 'joint // literal /* literal */ "quote" \\tail'
_ANIMATION = {"format_version": "1.8.0", "animations": {_CLIP: {"bones": {_BONE: {"rotation": [0, 0, 1]}}}}}


class DefinitionCommentsTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.source = self.root / "pack.mcaddon"
        self.output = self.root / "clips"
        self.behavior, self.resources = _pack("test", "Synthetic", 100, extra=False)

    def write_pack(self):
        _zip({f"BP/{path}": raw for path, raw in self.behavior.items()}
             | {f"RP/{path}": raw for path, raw in self.resources.items()}, self.source)

    def run_cli(self, command, *args):
        before = self.source.read_bytes()
        result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", command, str(self.source),
                                 *map(str, args)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(self.source.read_bytes(), before)
        return result

    def report(self, command, *args):
        result = self.run_cli(command, *args)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        doc = json.loads(result.stdout)
        self.assertEqual(result.stdout, json.dumps(doc, indent=2, sort_keys=True) + "\n")
        return doc

    def test_inspect_line_comments_match_plain_pack(self):
        item = "items/minerals/chip.json"
        atlas = ["textures/item_texture.json", "textures/terrain_texture.json", "textures/flipbook_textures.json"]
        self.resources[atlas[-1]] = []
        self.behavior["animations/test.json"] = _ANIMATION
        self.resources["animations/test.json"] = _ANIMATION
        for pack in (self.behavior, self.resources):
            pack["animation_controllers/test.json"] = {"animation_controllers": {"controller.animation.test": {}}}
        self.behavior["entities/test.json"] = {"minecraft:entity": {"description": {"identifier": "test:mob"}}}
        self.behavior["spawn_rules/test.json"] = {"minecraft:spawn_rules": {"description": {"identifier": "test:mob"}}}
        loot = "loot_tables/blocks/tile.json"
        self.behavior["blocks/tile.json"]["minecraft:block"]["components"]["minecraft:loot"] = loot
        self.behavior[loot] = {"pools": [{"rolls": 1, "entries": [{"type": "item", "name": "test:chip"}]}]}
        self.write_pack()
        baseline = self.report("inspect")
        rows = {row["source"]: row for row in baseline["entries"]}
        self.assertEqual([rows[path]["status"] for path in (f"BP/{item}", "BP/blocks/tile.json")],
                         ["planned", "planned"])

        for pack, paths in ((self.behavior, [item, loot, "animations/test.json", "animation_controllers/test.json",
                                              "entities/test.json", "spawn_rules/test.json"]),
                            (self.resources, [*atlas, "animations/test.json", "animation_controllers/test.json"])):
            for path in paths:
                pack[path] = b"\xef\xbb\xbf// heading with /* text */\r\n" + _bytes(pack[path]) + b"// end"
        self.write_pack()
        self.assertEqual(self.report("inspect"), baseline)

    def test_export_line_comments_keep_escaped_strings_and_original_hash(self):
        path = "animations/test.json"
        self.resources[path] = _ANIMATION
        controller_path = "animation_controllers/test.json"
        self.resources[controller_path] = {"animation_controllers": {"controller.animation.test": {}}}
        self.write_pack()
        baseline_dir = self.root / "plain"
        baseline = self.report("export-animations", baseline_dir)
        self.assertEqual((baseline["status"], len(baseline["selected"])), ("partial", 1))
        self.assertEqual([row["reason"] for row in baseline["rejected"]], ["controller playback is unsupported"])

        clip = b'// heading\r\n{ // near syntax\r' + _bytes(_ANIMATION)[1:] + b'// end'
        controller = b"// heading\n" + _bytes(self.resources[controller_path])
        self.resources.update({path: clip, controller_path: controller})
        self.write_pack()
        baseline["selected"][0]["source_sha256"] = sha256(clip).hexdigest()
        baseline["rejected"][0]["source_sha256"] = sha256(controller).hexdigest()
        self.assertEqual(self.report("export-animations", self.output), baseline)
        self.assertEqual([p.name for p in self.output.iterdir()], [f"{_CLIP}.json"])
        artifact = (self.output / f"{_CLIP}.json").read_bytes()
        self.assertEqual(artifact, (baseline_dir / f"{_CLIP}.json").read_bytes())
        self.assertEqual(list(json.loads(artifact)["data"]["bones"]), [_BONE])

    def test_export_line_comments_do_not_relax_json_grammar(self):
        # Python 3.11 and 3.13 report the trailing comma at different positions.
        with self.assertRaises(json.JSONDecodeError) as trailing_error:
            json.loads('     \n{"animations": {},        \n}')
        cases = {
            "block": (b"/* closed */{}", "Expecting value: line 1 column 1 (char 0)"),
            "unterminated": (b"/* unclosed\n{}", "Expecting value: line 1 column 1 (char 0)"),
            "duplicate": (b'// ok\n{"animations": {}, "animations": {}}', "duplicate JSON key: animations"),
            "trailing": (b'// ok\n{"animations": {}, // note\n}', str(trailing_error.exception)),
            "nonfinite": (b'// ok\n{"animations": NaN}', "invalid JSON constant: NaN"),
            "split": (b'// ok\n{"animations": tr// no token joining\nue}',
                      "Expecting value: line 2 column 16 (char 21)"),
            "missing_comma": (b'// ok\n{"animations": {} // note\n"format_version": "1.8.0"}',
                              "Expecting ',' delimiter: line 3 column 1 (char 32)"),
        }
        for name, (raw, _) in cases.items():
            self.resources[f"animations/{name}.json"] = raw
        self.write_pack()
        rejected = [{"source": f"RP/animations/{name}.json", "pack_uuid": _uuid(102), "entry": "$", "id": None,
                     "source_sha256": sha256(raw).hexdigest(), "reason": "invalid JSON: " + reason}
                    for name, (raw, reason) in sorted(cases.items())]
        self.assertEqual(self.report("export-animations", self.output), {
            "mode": "animations_only", "status": "no_artifacts", "whole_addon": "not_converted",
            "parity": "not_verified", "selected": [], "rejected": rejected, "requested": [], "unmatched": [],
        })
        self.assertFalse(self.output.exists())
        inspected = self.report("inspect")
        rows = {row["source"]: row for row in inspected["entries"]}
        self.assertEqual([(rows[row["source"]]["id"], rows[row["source"]]["status"],
                           rows[row["source"]]["reason"]) for row in rejected],
                         [(None, "unsupported", row["reason"]) for row in rejected])
        self.assertEqual(inspected["compatibility_totals"]["unsupported"], len(cases))

    def test_resource_paths_distinguish_plain_line_and_block_comments(self):
        model_id = "geometry.synthetic"
        definitions = {
            "entity/probe.entity.json": {"format_version": "1.10.0", "minecraft:client_entity": {
                "description": {"identifier": "test:probe", "geometry": {"default": model_id},
                                "animations": {"move": _CLIP}}}},
            "models/entity/probe.geo.json": {"format_version": "1.12.0", "minecraft:geometry": [{
                "description": {"identifier": model_id, "texture_width": 16, "texture_height": 16},
                "bones": [{"name": "root", "pivot": [0, 0, 0]}]}]},
            "animations/probe.animation.json": _ANIMATION,
            "animation_controllers/probe.animation_controllers.json": {
                "format_version": "1.10.0", "animation_controllers": {"controller.animation.probe": {}}},
        }
        invalid = "invalid JSON: Expecting value: line 1 column 1 (char 0)"
        for form, heading, strict in (
            ("plain", b"", ()),
            ("line", b"// heading\n", ("entity", "models")),
            ("block", b"/* heading */\n", ("entity", "models", "animations", "animation_controllers")),
        ):
            with self.subTest(form=form):
                self.resources.update({path: heading + _bytes(definition) for path, definition in definitions.items()})
                self.write_pack()
                inventory = self.report("inspect", "--unified", "--details")
                rows = [row for row in inventory["nodes"] if row["path"] in definitions]
                self.assertEqual({row["path"]: (row["status"], row["emission"], row.get("id")) for row in rows}, {
                    path: ("blocked", "not_planned", None) if path.split("/")[0] in strict else
                    (status, "not_planned", identifier) for path, (status, identifier) in zip(definitions, (
                        ("manual", "test:probe"), ("partial", model_id), ("partial", _CLIP),
                        ("manual", "controller.animation.probe"),
                    ), strict=True)
                })
                self.assertEqual([row["reason"] for row in rows if row["status"] == "blocked"], [invalid] * len(strict))
                for command, identifier, folder in (("export-models", model_id, "models"),
                                                    ("export-animations", _CLIP, "animations")):
                    output = self.root / f"{form}-{folder}"
                    report = self.report(command, output)
                    if folder in strict:
                        self.assertEqual((report["status"], report["selected"], output.exists()),
                                         ("no_artifacts", [], False))
                        self.assertTrue(report["rejected"])
                        self.assertEqual({(row["id"], row["reason"]) for row in report["rejected"]}, {(None, invalid)})
                    else:
                        clip, = report["selected"]
                        self.assertEqual((report["status"], clip["id"], [file.name for file in output.iterdir()]),
                                         ("partial", identifier, [f"{identifier}.json"]))

    def test_rp_render_controller_comments_match_plain_inspection_and_behavior_export(self):
        path = "render_controllers/probe.json"
        self.behavior["entities/probe.json"] = {"format_version": "1.21.0", "minecraft:entity": {
            "description": {"identifier": "test:probe"},
            "components": {"minecraft:health": {"value": 12, "max": 16}},
        }}
        definition = {"format_version": "1.8.0", "render_controllers": {
            "controller.render.probe": {"geometry": "Geometry.default", "part_visibility": [{_BONE: True}]},
        }}
        plain = _bytes(definition)
        self.resources[path] = plain
        self.write_pack()
        expected_inventory = self.report("inspect")
        baseline_dir = self.root / "plain"
        expected_export = self.report("export-behaviors", baseline_dir)
        selected, = expected_export["selected"]
        self.assertEqual((selected["id"], selected["blockers"], expected_export["rejected"]), ("test:probe", [], []))
        profile = selected["outputs"]["physics"]
        self.assertEqual([p.relative_to(baseline_dir).as_posix() for p in baseline_dir.rglob("*.json")], [profile])

        self.resources[path] = (b"\xef\xbb\xbf// heading with /* text */\r\n"
                                + plain.replace(b'"geometry"', b'// inside controller\r\n"geometry"') + b"// end")
        self.write_pack()
        self.assertEqual(self.report("inspect"), expected_inventory)
        self.assertEqual(self.report("export-behaviors", self.output), expected_export)
        self.assertEqual([p.relative_to(self.output).as_posix() for p in self.output.rglob("*.json")], [profile])
        self.assertEqual((self.output / profile).read_bytes(), (baseline_dir / profile).read_bytes())

        # A comment must never hide an existing default-controller override.
        for name, heading in (("override-plain", b""), ("override-line", b"// heading\n")):
            with self.subTest(name=name):
                self.resources[path] = heading + plain.replace(b"controller.render.probe", b"controller.render.default")
                self.write_pack()
                selected["blockers"] = [f"linked resource pack redeclares controller.render.default: RP/{path}"]
                self.assertEqual(self.report("export-behaviors", self.root / name), expected_export)

    def test_rp_render_controller_line_comments_keep_strict_json_diagnostics(self):
        cases = {
            "duplicate": (b'// note\n{"render_controllers": {}, "render_controllers": {}}',
                          "duplicate JSON key: render_controllers"),
            "nonfinite": (b'// note\n{"render_controllers": NaN}', "invalid JSON constant: NaN"),
            "malformed": (b'// note\r\n{"render_controllers": {} // note\r\n"format_version": "1.8.0"}',
                          "Expecting ',' delimiter: line 3 column 1 (char 44)"),
        }
        for name, (raw, _) in cases.items():
            self.resources[f"render_controllers/{name}.json"] = raw
        self.write_pack()
        report = self.report("inspect")
        found = {row["source"]: (row["id"], row["status"], row["reason"]) for row in report["entries"]
                 if row["source"].startswith("RP/render_controllers/")}
        self.assertEqual(found, {f"RP/render_controllers/{name}.json": (None, "unsupported", f"invalid JSON: {reason}")
                                 for name, (_, reason) in cases.items()})
        self.assertEqual(report["compatibility_totals"]["unsupported"], len(cases))

    def test_inspect_keeps_scope_and_manifests_strict(self):
        behavior = ["features/test.json", "animations_wrong/test.json", "blocks/other.json", "recipes/other.json",
                    "render_controllers/test.json"]
        strict_rp = ["entity/test.json", "models/entity/test.json", "unknown/test.json",
                     "render_controllers_wrong/test.json"]
        for heading in (b"// not enabled\n", b"/* not enabled */\n"):
            with self.subTest(heading=heading):
                resources = strict_rp + (["render_controllers/test.json"] if heading.startswith(b"/*") else [])
                self.behavior.update(dict.fromkeys(behavior, heading + b"{}"))
                self.resources.update(dict.fromkeys(resources, heading + b"{}"))
                self.write_pack()
                report = self.report("inspect")
                rows = {row["source"]: row for row in report["entries"]}
                for source in [*(f"BP/{path}" for path in behavior), *(f"RP/{path}" for path in resources)]:
                    self.assertEqual((rows[source]["id"], rows[source]["status"], rows[source]["reason"]),
                                     (None, "unsupported", "invalid JSON: Expecting value: line 1 column 1 (char 0)"))
                self.assertEqual(report["compatibility_totals"]["unsupported"], len(behavior) + len(resources))

                manifest = self.behavior["manifest.json"]
                self.behavior["manifest.json"] = heading + _bytes(manifest)
                self.write_pack()
                for command, args in (("inspect", ()), ("export-animations", (self.output,))):
                    result = self.run_cli(command, *args)
                    self.assertEqual((result.returncode, result.stdout, result.stderr),
                                     (1, "", "error: BP: invalid JSON: Expecting value: line 1 column 1 (char 0)\n"))
                self.assertFalse(self.output.exists())
                self.behavior["manifest.json"] = manifest

    def test_convert_keeps_ownership_manifest_strict(self):
        self.write_pack()
        project = self.root / "project"
        self.report("convert", project)
        ledger = project / ".bedrock-port-generated.json"
        ledger.write_bytes(b"// must stay strict\n" + ledger.read_bytes())

        def snapshot():
            return {path.relative_to(project): path.read_bytes() for path in project.rglob("*") if path.is_file()}

        before = snapshot()
        result = self.run_cli("convert", project)
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (1, "", "error: invalid generated ownership manifest\n"))
        self.assertEqual(snapshot(), before)
