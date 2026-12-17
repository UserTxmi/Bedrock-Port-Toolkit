import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from bedrock_port import port_inventory
from bedrock_port.behavior_export import export_behaviors
from bedrock_port.planner import plan_addon
from bedrock_port.reader import read_addon
from tests.fixtures import _pack, build
from tests.structure_fixture import encode_structure
from tests.test_custom_biomes import lagoon, leaf, rule
from tests.test_script_patterns import SOURCE


class PortInventoryTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root, self.archive = build(scratch.name)

    def put(self, path, data):
        path = self.root / path
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, bytes):
            path.write_bytes(data)
        else:
            path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")

    def node(self, report, path, family, identifier=None):
        node, = [node for node in report["nodes"] if node["path"] == path and node["family"] == family
                 and (identifier is None or node.get("id") == identifier)]
        return node

    def test_mixed_pack_edges_are_scoped_and_typed(self):
        self.put("Logic/loot_tables/tile.json", {"pools": [{"rolls": 1, "entries": [
            {"type": "item", "name": "claylab:chip"}]}]})
        bp = self.root / "Logic/blocks/tile.json"
        block = json.loads(bp.read_text(encoding="utf-8"))
        block["minecraft:block"]["components"]["minecraft:loot"] = "loot_tables/tile.json"
        self.put("Logic/blocks/tile.json", block)
        self.put("Art/Nested/entity/mob.json", {"format_version": "1.10.0", "minecraft:client_entity": {
            "description": {"identifier": "claylab:mob", "geometry": {"default": "geometry.shared"},
                            "textures": {"default": "textures/art/tile"},
                            "animations": {"idle": "animation.mob.idle"}}}})
        self.put("Art/Nested/models/mob.json", {"format_version": "1.12.0", "minecraft:geometry": [
            {"description": {"identifier": name, "texture_width": 16, "texture_height": 16},
             "bones": [{"name": "root", "pivot": [0, 0, 0]}]} for name in ("geometry.shared", "geometry.other")]})
        self.put("Art/Nested/animations/mob.json", {"format_version": "1.8.0", "animations": {
            "animation.mob.idle": {"animation_length": 1, "bones": {"root": {"rotation": [0, 0, 0]}}}}})
        self.put("Logic/entities/mob.json", {"format_version": "1.21.0", "minecraft:entity": {
            "description": {"identifier": "claylab:mob"}, "components": {"minecraft:health": {"value": 12}}}})
        self.put("Logic/features/tile.json", {"format_version": "1.13.0", "minecraft:ore_feature": {
            "description": {"identifier": "claylab:tile"}, "count": 8,
            "replace_rules": [{"places_block": "claylab:tile", "may_replace": ["minecraft:stone"]}]}})
        self.put("Logic/structures/claylab/marker.mcstructure", encode_structure(
            (1, 1, 1), [("claylab:tile", {})], {(0, 0, 0): 0}))
        self.put("Logic/biomes/lagoon.json", lagoon("claylab:lagoon"))
        placement = rule(leaf("claylab:lagoon", "is_biome"))
        placement["minecraft:feature_rules"]["description"] = {
            "identifier": "claylab:attach", "places_feature": "claylab:tile"}
        self.put("Logic/feature_rules/attach.json", placement)
        self.put("Logic/misc/note.txt", "claylab:chip geometry.other")
        self.put("Art/Nested/misc/shadow.json", {"minecraft:item": {
            "description": {"identifier": "claylab:chip"}}})
        before = {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        report = port_inventory.unified_inventory(self.root)
        self.assertEqual(report, port_inventory.unified_inventory(self.root))
        self.assertEqual(before, {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()})
        encoded = json.dumps(report, allow_nan=False)
        self.assertNotIn(str(self.root), encoded)
        self.assertEqual(json.loads(encoded), report)
        self.assertEqual(len({n["key"] for n in report["nodes"]}), len(report["nodes"]))
        item = self.node(report, "items/minerals/chip.json", "item")
        tile = self.node(report, "blocks/tile.json", "block")
        recipe = self.node(report, "recipes/tile.json", "recipe")
        loot = self.node(report, "loot_tables/tile.json", "loot_table")
        feature = self.node(report, "features/tile.json", "worldgen")
        texture = self.node(report, "textures/art/tile.png", "texture")
        model = self.node(report, "models/mob.json", "model", "geometry.shared")
        other = self.node(report, "models/mob.json", "model", "geometry.other")
        clip = self.node(report, "animations/mob.json", "animation")
        client = self.node(report, "entity/mob.json", "entity")
        mob = self.node(report, "entities/mob.json", "entity")
        behavior = self.node(report, "entities/mob.json", "behavior")
        note = self.node(report, "misc/note.txt", "unknown")
        shadow = self.node(report, "misc/shadow.json", "unknown")
        structure = self.node(report, "structures/claylab/marker.mcstructure", "structure")
        biome = self.node(report, "biomes/lagoon.json", "biome")
        attach = self.node(report, "feature_rules/attach.json", "worldgen")
        self.assertEqual((item["status"], recipe["status"], note["status"]), ("partial", "automatic", "manual"))
        self.assertEqual(report["metrics"]["recipe"], {"automatic": 1, "partial": 0, "manual": 0, "blocked": 0})
        edges = {(e["prerequisite"], e["dependent"], e["necessity"], e["certainty"], e["phase"])
                 for e in report["edges"] if e["evidence"]}
        for pre, dep in ((item, recipe), (tile, recipe), (tile, loot), (tile, feature),
                         (texture, tile), (model, client), (texture, client), (behavior, mob),
                         (tile, structure), (feature, attach), (biome, attach)):
            self.assertIn((pre["key"], dep["key"], "required", "proven", "implementation"), edges)
        self.assertIn((item["key"], loot["key"], "required", "proven", "validation"), edges)
        self.assertIn((clip["key"], client["key"], "optional", "proven", "implementation"), edges)
        self.assertIn((client["key"], mob["key"], "optional", "proven", "validation"), edges)
        self.assertFalse(any({other["key"], note["key"], shadow["key"]}.intersection(e[:2]) for e in edges))
        external, = [r for r in report["requirements"] if r["target"] == "minecraft:stone"]
        self.assertEqual((external["dependent"], external["resolution"]), (feature["key"], "external"))

    def cli(self, *args):
        result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", *map(str, args)],
                                text=True, encoding="utf-8", capture_output=True, check=False)
        self.assertEqual((result.returncode, result.stderr), (0, ""), result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(result.stdout, json.dumps(report, sort_keys=True, indent=2) + "\n")
        return report

    def test_client_entity_reference_distinguishes_unparseable_from_missing(self):
        self.put("Logic/entities/mob.json", {"format_version": "1.21.0", "minecraft:entity": {
            "description": {"identifier": "claylab:mob"}}})
        manifest = json.loads((self.root / "Art/Nested/manifest.json").read_bytes())
        manifest["header"]["uuid"] = "00000000-0000-4000-8000-000000008890"
        manifest["modules"][0]["uuid"] = "00000000-0000-4000-8000-000000008891"
        self.put("Unlinked/manifest.json", manifest)
        self.put("Unlinked/entity/mob.json", b"/* no identity can be recovered */\n{}")

        def check(resolution, expected_reason=None, *, edge=False):
            before = {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
            inventory = self.cli("inspect", self.root, "--unified", "--details")
            plan = self.cli("plan-port", self.root, "--details")
            mob = self.node(inventory, "entities/mob.json", "entity")
            linked = [row for row in inventory["nodes"] if row["source"] == "Art/Nested/entity/not_the_id.json"]
            if expected_reason is not None:
                candidate, = linked
                self.assertEqual((candidate.get("id"), candidate["status"], candidate["emission"], candidate["reason"]),
                                 (None, "blocked", "not_planned", expected_reason))
                self.assertEqual(plan["work"][candidate["key"]]["action"], "resolve_blocker")
            evidence = {"kind": "source_reference", "path": "entities/mob.json", "field": "description.identifier",
                        "value": "claylab:mob"}
            if resolution == "unknown":
                evidence["reason"] = "Visible candidate definition JSON could not be parsed"
            expected = [] if edge else [dict(target="claylab:mob", families=["client_entity"],
                dependent=mob["key"], resolution=resolution, evidence=evidence, necessity="optional",
                certainty="uncertain" if resolution == "unknown" else "proven", phase="validation")]
            for report in (inventory, plan):
                self.assertEqual(report["requirements"], expected)
                self.assertEqual(report["summary"]["requirements"], {} if edge else {resolution: 1})
            expected_edges = ([] if not edge else [dict(prerequisite=linked[0]["key"], dependent=mob["key"],
                evidence=evidence, necessity="optional", certainty="proven", phase="validation")])
            self.assertEqual([row for row in inventory["edges"] if row["dependent"] == mob["key"]
                              and row["phase"] == "validation"], expected_edges)
            self.assertEqual(plan["constraints"]["validation"], expected_edges)
            self.assertNotIn(mob["key"], plan["held"])
            self.assertEqual(before, {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()})

        check("missing")  # Only the unlinked pack has an unreadable candidate.
        path = "Art/Nested/entity/not_the_id.json"
        client = {"format_version": "1.10.0", "minecraft:client_entity": {"description": {"identifier": "claylab:other"}}}
        self.put(path, client)
        check("missing")  # A readable declaration with another ID does not qualify.
        client["minecraft:client_entity"]["description"]["identifier"] = "claylab:mob"
        plain = json.dumps(client).encode()
        self.put(path, plain)
        check(None, edge=True)
        for name, raw, reason in (
            ("line", b"// heading\n" + plain, "invalid JSON: Expecting value: line 1 column 1 (char 0)"),
            ("block", b"/* heading */\n" + plain, "invalid JSON: Expecting value: line 1 column 1 (char 0)"),
            ("duplicate", b'{"minecraft:client_entity": {}, "minecraft:client_entity": {}}',
             "invalid JSON: duplicate JSON key: minecraft:client_entity"),
            ("malformed", b"{", "invalid JSON: Expecting property name enclosed in double quotes: line 1 column 2 (char 1)"),
        ):
            with self.subTest(name=name):
                self.put(path, raw)
                check("unknown", reason)

    def test_client_visual_references_keep_readable_assets_and_report_unknowns_by_family(self):
        client = "Art/Nested/entity/mob.json"
        self.put(client, {"format_version": "1.10.0", "minecraft:client_entity": {"description": {
            "identifier": "claylab:mob", "geometry": {"default": "geometry.unknown", "extra": "geometry.present"},
            "animations": {"present": "animation.mob.present", "unknown": "animation.mob.unknown",
                           "controller": "controller.animation.mob.unknown"},
            "textures": {"default": "textures/art/tile", "extra": "textures/absent"}}}})
        self.put("Art/Nested/models/entity/mob.geo.json", {"format_version": "1.12.0", "minecraft:geometry": [
            {"description": {"identifier": name, "texture_width": 16, "texture_height": 16},
             "bones": [{"name": "root", "pivot": [0, 0, 0]}]} for name in ("geometry.present", "geometry.other")]})
        self.put("Art/Nested/models/entity/opaque.geo.json", b"/* still strict */ {}")
        self.put("Art/Nested/animations/mob.animation.json", b'// supported\n{"format_version":"1.8.0", "animations": {'
                 b'"animation.mob.present":{"bones":{"root":{"rotation":[0,0,0]}}},'
                 b'"animation.mob.other":{"bones":{"root":{"rotation":[0,0,0]}}}}}')
        self.put("Art/Nested/animation_controllers/opaque.animation_controllers.json", b"/* still strict */ {}")
        before = {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        inventory = self.cli("inspect", self.root, "--unified", "--details")
        plan = self.cli("plan-port", self.root, "--details")
        node = self.node(inventory, "entity/mob.json", "entity")
        for report in (inventory, plan):
            requirements = [row for row in report["requirements"] if row["dependent"] == node["key"]]
            self.assertEqual({row["target"]: (row["resolution"], row["certainty"]) for row in requirements}, {
                "geometry.unknown": ("unknown", "uncertain"),
                "animation.mob.unknown": ("unknown", "uncertain"),
                "controller.animation.mob.unknown": ("unknown", "uncertain"),
                "textures/absent.png": ("missing", "proven"),
            })
        sources = {row["key"]: row.get("id", row["path"]) for row in inventory["nodes"]}
        self.assertEqual({sources[row["prerequisite"]] for row in inventory["edges"] if row["dependent"] == node["key"]},
                         {"geometry.present", "animation.mob.present", "textures/art/tile.png"})
        self.assertEqual((node["status"], node["reason"], plan["work"][node["key"]]["action"]),
                         ("blocked", "Required source reference is unknown", "resolve_blocker"))
        self.assertEqual(plan["held"][node["key"]]["reason"], "blocked")
        self.assertEqual(before, {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()})

    def test_cross_drops_convert_without_registry_cycle_and_compare_at_emitted_paths(self):
        block = json.loads((self.root / "Logic/blocks/tile.json").read_text(encoding="utf-8"))
        for name, drop in (("tile", "slate"), ("slate", "tile"), ("paver", "slate")):
            source = "tile" if name == "paver" else name
            body = block["minecraft:block"]
            body["description"]["identifier"] = f"claylab:{name}"
            body["components"]["minecraft:loot"] = f"loot_tables/authored/{source}.json"
            self.put(f"Logic/blocks/{name}.json", block)
            self.put(f"Logic/loot_tables/authored/{source}.json", {"pools": [{"rolls": 1, "entries": [
                {"type": "item", "name": f"claylab:{drop}"}]}]})
        before = {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        output = self.root.parent / "fabric"
        conversion = self.cli("convert", self.root, output)
        self.assertEqual({r["id"] for r in conversion["emitted"] if r["type"] == "block"},
                         {"claylab:tile", "claylab:slate", "claylab:paver"})
        inventory = self.cli("inspect", self.root, "--unified", "--details")
        schedule = self.cli("plan-port", self.root, "--details")
        blocks = {name: self.node(inventory, f"blocks/{name}.json", "block")["key"]
                  for name in ("tile", "slate", "paver")}
        tables = {name: self.node(inventory, f"loot_tables/authored/{name}.json", "loot_table")
                  for name in ("tile", "slate")}
        self.assertEqual((schedule["cycles"], schedule["held"]), ({}, {}))
        waves = {key: number for number, wave in enumerate(schedule["frontiers"]) for key in wave}
        for source, owners, drop in (("tile", ("paver", "tile"), "slate"), ("slate", ("slate",), "tile")):
            node = tables[source]
            key = node["key"]
            self.assertEqual(node.get("id"), "claylab:blocks/slate" if source == "slate" else None)
            paths = [f"data/claylab/loot_table/blocks/{name}.json" for name in owners]
            self.assertEqual(node["resource_locations"], paths)
            self.assertEqual(node["resource_owners"], dict(zip(paths, (blocks[name] for name in owners))))
            self.assertEqual({e["prerequisite"] for e in schedule["constraints"]["implementation"]
                              if e["dependent"] == key}, {blocks[name] for name in owners})
            drop_edge, = [e for e in schedule["constraints"]["validation"] if e["dependent"] == key]
            self.assertEqual((drop_edge["prerequisite"], drop_edge["certainty"], drop_edge["necessity"]),
                             (blocks[drop], "proven", "required"))
            for name, path in zip(owners, paths):
                self.assertLess(waves[blocks[name]], waves[key])
                payload = json.loads((output / "src/generated/main/resources" / path).read_bytes())
                self.assertEqual(payload["pools"][0]["entries"], [{"type": "minecraft:item", "name": f"claylab:{drop}"}])
        compare = self.cli("compare-project", self.root, output, "--details", "--family", "loot_table")
        observations = {r["key"]: r for r in compare["observations"]}
        for node in tables.values():
            row = observations[node["key"]]
            self.assertEqual((row["status"], row["verification"]), ("present_resource", "not_run"))
            self.assertEqual(row["evidence"], [{"kind": "resource_path", "path": "src/generated/main/resources/" + path}
                                               for path in node["resource_locations"]])
        self.assertEqual(before, {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()})

    def test_behavior_export_still_emits_a_standalone_profile(self):
        path = "Logic/entities/mob.json"
        self.put(path, {"format_version": "1.21.0", "minecraft:entity": {
            "description": {"identifier": "claylab:mob"}, "components": {"minecraft:health": {"value": 12}}}})
        output = self.root.parent / "profile"
        report = export_behaviors(self.root, output, "claylab:mob")
        row, = report["selected"]
        self.assertEqual((report["status"], report["runtime"], report["parity"], report["rejected"], report["unmatched"]),
                         ("partial", "not_generated", "not_verified", [], []))
        self.assertEqual((row["id"], row["source"]), ("claylab:mob", path))
        self.assertIn("physics", row["outputs"])
        profile = json.loads((output / row["outputs"]["physics"]).read_bytes())
        self.assertEqual((profile["id"], profile["profile"], profile["runtime"]),
                         ("claylab:mob", "physics", "not_generated"))

    def test_missing_requirements_and_script_closure(self):
        manifest = self.root / "Logic/manifest.json"
        original = json.loads(manifest.read_text(encoding="utf-8"))
        original["modules"].append({"type": "script", "language": "javascript", "entry": "scripts/main.js"})
        self.put("Logic/manifest.json", original)
        self.put("Logic/scripts/main.js", 'import "./helper.js";\nimport "./missing.js";\n')
        self.put("Logic/scripts/helper.js", "export const n = 1;\n")
        self.put("Logic/scripts/unreached.js", 'const incidental = "claylab:tile";\n')
        with patch.object(port_inventory, "read_addon", wraps=read_addon) as read:
            report = port_inventory.unified_inventory(self.root)
            read.assert_called_once_with(self.root)
        main = self.node(report, "scripts/main.js", "script")
        helper = self.node(report, "scripts/helper.js", "script")
        unused = self.node(report, "scripts/unreached.js", "script")
        recipe = self.node(report, "recipes/tile.json", "recipe")
        self.assertEqual(main["status"], "blocked")
        self.assertEqual((recipe["status"], recipe["standalone_status"]), ("blocked", "partial"))
        requirement, = [r for r in report["requirements"] if r["dependent"] == main["key"]]
        self.assertEqual((requirement["target"], requirement["resolution"], requirement["certainty"]),
                         ("./missing.js", "missing", "proven"))
        edge, = [e for e in report["edges"] if e["dependent"] == main["key"]]
        self.assertEqual((edge["prerequisite"], edge["necessity"], edge["certainty"], edge["phase"]),
                         (helper["key"], "required", "proven", "implementation"))
        self.assertFalse(any(unused["key"] in (e["prerequisite"], e["dependent"]) for e in report["edges"]))
        self.assertFalse(any(n["path"] == "scripts/missing.js" for n in report["nodes"]))
        self.put("Logic/scripts/main.js", 'import "./helper.js";\n')
        closed = port_inventory.unified_inventory(self.root)
        self.assertTrue(any(p.get("script", {}).get("import_closure_complete") for p in closed["packs"]))
        self.assertFalse(closed["requirements"])

    def test_mechanic_uses_static_selector_and_keeps_tag_origin_external(self):
        manifest = json.loads((self.root / "Logic/manifest.json").read_text(encoding="utf-8"))
        manifest["modules"].append({"type": "script", "language": "javascript", "entry": "scripts/main.js"})
        manifest["dependencies"].append({"module_name": "@minecraft/server", "version": "2.0.0"})
        self.put("Logic/manifest.json", manifest)
        self.put("Logic/scripts/main.js", SOURCE)
        self.put("Logic/items/meal.json", {"format_version": "1.21.90", "minecraft:item": {
            "description": {"identifier": "claylab:meal"}, "components": {"demo:meal": {}}}})
        report = port_inventory.unified_inventory(self.root)
        item = self.node(report, "items/meal.json", "item")
        mechanic = self.node(report, "scripts/main.js", "mechanic", "demo:meal")
        script = self.node(report, "scripts/main.js", "script")
        self.assertEqual(mechanic["status"], "partial")
        self.assertEqual(mechanic["emission"], "not_planned")
        links = {(e["prerequisite"], e["dependent"], e["evidence"]["kind"]) for e in report["edges"]}
        self.assertIn((script["key"], mechanic["key"], "script_registration"), links)
        self.assertIn((mechanic["key"], item["key"], "script_binding"), links)
        tag, = [r for r in report["requirements"] if r.get("dependent") == mechanic["key"]]
        self.assertEqual((tag["target"], tag["resolution"], tag["phase"]), ("demo:ready", "external", "validation"))
        bp, = [p for p in report["packs"] if p["kind"] == "data"]
        self.assertEqual(bp["script"]["state_sites"]["tag:read"], 1)
        self.assertFalse(bp["script"]["execution_proven"])

    def test_missing_manifest_version_does_not_link_out_of_scope_textures(self):
        manifest = json.loads((self.root / "Logic/manifest.json").read_text(encoding="utf-8"))
        manifest["dependencies"][0]["version"] = [2, 0, 0]
        self.put("Logic/manifest.json", manifest)
        report = port_inventory.unified_inventory(self.root)
        self.assertEqual(json.loads(json.dumps(report)), report)
        item = self.node(report, "items/minerals/chip.json", "item")
        texture = self.node(report, "textures/art/chip.png", "texture")
        self.assertEqual(item["status"], "blocked")
        self.assertFalse(any(e["prerequisite"] == texture["key"] and e["dependent"] == item["key"] for e in report["edges"]))
        manifest_requirement, = [r for r in report["requirements"] if r["evidence"]["kind"] == "manifest_dependency"]
        self.assertEqual((manifest_requirement["target"], manifest_requirement["resolution"],
                          manifest_requirement["evidence"]["version"]), (texture["pack_uuid"], "unresolved", [2, 0, 0]))

    def test_schema_handoff_fixture_reports_missing_assets(self):
        root = self.root.parent / "inventory-handoff"
        behavior, resources = _pack("handoff", "Inventory Handoff", 18000, extra=False)
        files = {
            "BP/manifest.json": behavior["manifest.json"],
            "RP/manifest.json": resources["manifest.json"],
            "BP/items/token.json": {"format_version": "1.26.0", "minecraft:item": {
                "description": {"identifier": "handoff:token", "menu_category": {"category": "items"}},
                "components": {"minecraft:icon": "token_icon"},
            }},
            "RP/textures/item_texture.json": {
                "resource_pack_name": "handoff", "texture_name": "atlas.items",
                "texture_data": {"token_icon": {"textures": "textures/token"}},
            },
            "RP/entity/observer.json": {"format_version": "1.10.0", "minecraft:client_entity": {
                "description": {"identifier": "handoff:observer",
                                "geometry": {"default": "geometry.observer"},
                                "textures": {"default": "textures/observer"}},
            }},
            "RP/models/observer.json": {"format_version": "1.12.0", "minecraft:geometry": [{
                "description": {"identifier": "geometry.observer", "texture_width": 16, "texture_height": 16},
                "bones": [{"name": "root", "pivot": [0, 0, 0]}],
            }]},
        }
        # Both references are valid, but the referenced PNG files are deliberately absent.
        for relative, doc in files.items():
            target = root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(doc), encoding="utf-8")
        report = port_inventory.unified_inventory(root)
        self.assertEqual(set(report), {"nodes", "edges", "requirements", "packs", "metrics", "unknown"})
        item = self.node(report, "items/token.json", "item")
        client = self.node(report, "entity/observer.json", "entity")
        model = self.node(report, "models/observer.json", "model")
        self.assertEqual((item["status"], client["status"], model["status"]), ("blocked", "blocked", "partial"))
        self.assertEqual({(r["target"], r["dependent"], r["resolution"]) for r in report["requirements"]},
                         {("textures/token.png", item["key"], "missing"),
                          ("textures/observer.png", client["key"], "missing")})

    def test_archive_reuse_preserves_effective_plan_and_finds_blocked_recipe_targets(self):
        before = plan_addon(self.archive).report()
        report = port_inventory.unified_inventory(self.archive)
        self.assertEqual(plan_addon(self.archive).report(), before)
        recipe = self.node(report, "recipes/bright.json", "recipe", "pixelkiln:bright_recipe")
        bright = self.node(report, "items/bright.json", "item", "pixelkiln:bright")
        marked = self.node(report, "recipes/marked.json", "recipe", "pixelkiln:marked_recipe")
        for node in (recipe, bright):
            self.assertEqual((node["status"], node["emission"]), ("automatic", "planned"))
        self.assertEqual((marked["status"], marked["emission"]), ("blocked", "not_planned"))

        result_edge, = [edge for edge in report["edges"]
                        if (edge["prerequisite"], edge["dependent"]) == (bright["key"], recipe["key"])]
        self.assertEqual((result_edge["necessity"], result_edge["certainty"]), ("required", "proven"))
        self.assertEqual((result_edge["evidence"]["kind"], result_edge["evidence"]["field"],
                          result_edge["evidence"]["value"]), ("source_reference", "result", "pixelkiln:bright"))

        texture = self.node(report, "textures/art/chip.png", "texture")
        chip = self.node(report, "items/minerals/chip.json", "item", "pixelkiln:chip")
        for item in (chip, bright):
            bindings = [edge for edge in report["edges"] if edge["dependent"] == item["key"]
                        and edge["evidence"].get("kind") == "atlas_binding"]
            binding, = bindings
            self.assertEqual((binding["prerequisite"], binding["necessity"], binding["certainty"]),
                             (texture["key"], "required", "proven"))
            self.assertEqual(binding["evidence"]["texture"], "textures/art/chip.png")
        self.assertFalse(any(node["family"] == "texture" and
                             (node.get("id") == "pixelkiln:bright" or Path(node["path"]).name == "bright.png")
                             for node in report["nodes"]))
