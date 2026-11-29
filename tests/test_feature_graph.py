"""CLI coverage of composed configured features and their required dependencies."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tests.fixtures import _bytes, _pack, _uuid
from tests.test_world_rules import native_surface_rule


def feature(kind, name, **body):
    return {"format_version": "1.21.80", f"minecraft:{kind}_feature": {
        "description": {"identifier": name}, **body,
    }}


def tree(name):
    return feature("tree", name,
                   trunk={"trunk_block": "minecraft:oak_log", "trunk_height": 5},
                   pine_canopy={"leaf_block": "minecraft:oak_leaves", "base_radius": 2, "canopy_height": 2},
                   base_block=["coarse_dirt"], may_grow_on=["grass_block", "dirt", "coarse_dirt", "podzol"],
                   may_grow_through=["air"], may_replace=["air"])


def scatter(name, child, count):
    return feature("scatter", name, places_feature=child, iterations=count, x=0, y=0, z=0)


class FeatureGraphTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.source = self.root / "source"
        self.manifest("Local", 600)

    def write(self, path, document):
        target = self.source / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(_bytes(document))

    def manifest(self, pack, uid, *links):
        behavior, _ = _pack(pack.lower(), pack, uid, extra=False)
        manifest = behavior["manifest.json"]
        manifest["dependencies"] = [{"uuid": _uuid(link), "version": [1, 0, 0]} for link in links]
        self.write(f"{pack}/manifest.json", manifest)

    def add(self, path, document, pack="Local"):
        self.write(f"{pack}/features/{path}.json", document)

    def rule(self, name, child, count=1):
        rule = native_surface_rule()
        body = rule["minecraft:feature_rules"]
        body["description"].update(identifier=f"grove:{name}", places_feature=child)
        body["distribution"]["iterations"] = count
        self.write(f"Local/feature_rules/{name}.json", rule)

    def cli(self, command, *args):
        def snapshot():
            return {path: path.read_bytes() for path in self.source.rglob("*") if path.is_file()}

        before = snapshot()
        result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", command, str(self.source), *map(str, args)],
                                text=True, encoding="utf-8", capture_output=True)
        self.assertEqual((result.returncode, result.stderr, snapshot()), (0, "", before))
        report = json.loads(result.stdout)
        self.assertEqual(result.stdout, json.dumps(report, indent=2, sort_keys=True) + "\n")
        return report

    def test_weighted_scatter_aggregate_tree_chain_reports_and_emits_child_ids(self):
        self.add("a", feature("aggregate", "grove:group", features=["grove:scattered", "grove:tree"],
                              early_out="first_success"))
        self.add("b", scatter("grove:scattered", "grove:choice", 2))
        self.add("c", feature("weighted_random", "grove:choice", features=[["grove:tree", 2], ["grove:tree", 3]]))
        self.add("z", tree("grove:tree"))
        self.rule("attach", "grove:group")
        report = self.cli("inspect")
        self.assertEqual(report["compatibility_totals"], {"automatic": 0, "manual": 5, "unsupported": 0})
        rows = {row["id"]: row for row in report["entries"]}
        self.assertEqual(rows["grove:group"]["data"]["dependencies"], ["grove:scattered", "grove:tree"])
        self.assertEqual(rows["grove:choice"]["data"]["dependencies"], ["grove:tree"])
        tree_limitations = rows["grove:tree"]["limitations"]
        for row in rows.values():
            self.assertEqual((row["status"], row["data"]["parity"]), ("planned", "not_verified"))
            self.assertTrue(all(row["limitations"].count(text) == 1 for text in tree_limitations))
        output = self.root / "fabric"
        conversion = self.cli("convert", output)
        self.assertEqual(conversion["inventory"], report)
        self.assertEqual(conversion["counts"], {"planned": 5, "emitted": 5, "unsupported": 0})
        worldgen = output / "src/generated/main/resources/data/grove/worldgen"
        def emitted(path):
            return json.loads((worldgen / path).read_bytes())

        self.assertEqual(emitted("placed_feature/attach.json")["feature"], "grove:group")
        self.assertEqual(emitted("feature/group.json"), {
            "type": "bedrock_port_generated:aggregate", "early_out": "first_success",
            "features": ["grove:scattered", "grove:tree"],
        })
        helper, = output.rglob("BedrockAggregateFeature.java")
        self.assertIn("bedrock_port_generated:aggregate", helper.read_text(encoding="utf-8"))
        java, = output.rglob("GeneratedMod.java")
        self.assertEqual(java.read_text(encoding="utf-8").count("BedrockAggregateFeature.register();"), 1)
        self.assertEqual(emitted("feature/scattered.json")["features"][0]["feature"], "grove:choice")
        self.assertEqual([option["weight"] for option in emitted("feature/choice.json")["features"]], [2, 3])
        tree_placement, = emitted("feature/tree.json")["features"]
        self.assertEqual(tree_placement["feature"]["trunk_provider"], {"id": "minecraft:oak_log", "properties": {"axis": "y"}})
        ground = tree_placement["placement"][0]["predicate"]["predicates"][0]
        self.assertEqual(ground["blocks"], ["minecraft:grass_block", "minecraft:dirt", "minecraft:coarse_dirt", "minecraft:podzol"])

    def test_malformed_dependencies_and_reserved_ids_never_emit(self):
        self.add("a", scatter("grove:a", "grove:b", 1))
        self.add("b", feature("aggregate", "grove:b", features=["grove:a"]))
        self.add("self", scatter("grove:self", "grove:self", 1))
        self.add("downstream", scatter("grove:downstream", "grove:b", 1))
        self.add("missing", scatter("grove:missing", "grove:absent", 1))
        self.add("indirect", scatter("grove:indirect", "grove:missing", 1))
        self.add("override", scatter("minecraft:oak", "grove:a", 1))
        self.add("reserved", scatter("grove:reserved", "minecraft:oak", 1))
        self.add("duplicate_a", tree("grove:duplicate"))
        self.add("duplicate_b", tree("grove:duplicate"))
        self.add("ambiguous", scatter("grove:ambiguous", "grove:duplicate", 1))
        for target in ("a", "missing", "ambiguous", "reserved"):
            self.rule(f"{target}_rule", f"grove:{target}")
        report = self.cli("inspect")
        rows = {row["id"]: row for row in report["entries"]}
        for name in ("a", "b", "self", "downstream", "a_rule"):
            self.assertIn("cyclic configured feature dependency", rows[f"grove:{name}"]["reason"])
        self.assertEqual(rows["grove:missing"]["reason"], "unresolved configured feature: grove:absent")
        self.assertEqual(rows["grove:indirect"]["reason"],
                         "unresolved configured feature: grove:missing (unresolved configured feature: grove:absent)")
        self.assertIn("duplicate world_feature identifier: grove:duplicate", rows["grove:ambiguous"]["reason"])
        self.assertIn("must be a custom namespaced feature ID", rows["minecraft:oak"]["reason"])
        self.assertIn("must be a custom namespaced feature ID", rows["grove:reserved"]["reason"])
        self.assertTrue(all(row["status"] == "unsupported" and row["data"]["emission"] == "not_planned"
                            for row in report["entries"]))
        conversion = self.cli("convert", self.root / "fabric")
        self.assertEqual(conversion["inventory"], report)
        self.assertEqual(conversion["counts"], {"planned": 0, "emitted": 0, "unsupported": 15})
        self.assertEqual(conversion["emitted"], [])

    def test_legacy_version_validation_and_new_family_namespace_guard(self):
        legacy = feature("ore", "minecraft:former", count=8, replace_rules=[{
            "places_block": "minecraft:emerald_block", "may_replace": ["minecraft:stone"],
        }])
        legacy["format_version"] = "1.abc"
        self.add("legacy", legacy)
        self.add("tree", tree("grove:leaf"))
        self.add("reserved_scatter", scatter("minecraft:scatter_override", "grove:leaf", 1))
        self.add("reserved_tree", tree("minecraft:tree_override"))
        report = self.cli("inspect")
        rows = {row["id"]: row for row in report["entries"]}
        reasons = {"minecraft:former": "unsupported feature format_version",
                   "minecraft:scatter_override": "description.identifier must be a custom namespaced feature ID",
                   "minecraft:tree_override": "description.identifier must be a custom namespaced feature ID"}
        for identifier, reason in reasons.items():
            row = rows[identifier]
            self.assertEqual((row["status"], row["compatibility"], row["reason"], row["data"]["emission"]),
                             ("unsupported", "unsupported", reason, "not_planned"))
        conversion = self.cli("convert", self.root / "fabric")
        self.assertEqual(conversion["inventory"], report)
        self.assertEqual(conversion["counts"], {"planned": 1, "emitted": 1, "unsupported": 3})
        self.assertEqual([row["id"] for row in conversion["emitted"]], ["grove:leaf"])

    def test_cross_pack_edges_use_the_owners_visibility_regardless_of_pack_order(self):
        # The local rule sees both foreign packs; the intermediate feature sees only its own links.
        for middle, leaf in (("A-Middle", "Z-Leaf"), ("Z-Middle", "A-Leaf")):
            with self.subTest(middle=middle):
                self.source = self.root / middle
                self.manifest("Local", 600, 700, 800)
                self.manifest(middle, 700)
                self.manifest(leaf, 800)
                self.add("child", scatter("mid:wrapper", "leaf:tree", 2), middle)
                self.add("tree", tree("leaf:tree"), leaf)
                self.rule("attach", "mid:wrapper")
                rows = {row["id"]: row for row in self.cli("inspect")["entries"]}
                self.assertIn("not visible through manifest dependencies", rows["mid:wrapper"]["reason"])
                self.assertIn("not visible through manifest dependencies", rows["grove:attach"]["reason"])
                self.manifest(middle, 700, 800)
                rows = {row["id"]: row for row in self.cli("inspect")["entries"]}
                self.assertEqual({k: row["status"] for k, row in rows.items()}, dict.fromkeys(rows, "planned"))
                self.manifest(leaf, 800, 900)
                rows = {row["id"]: row for row in self.cli("inspect")["entries"]}
                self.assertEqual({row["reason"] for row in rows.values()},
                                 {f"unresolved pack dependency: {_uuid(900)} @ 1.0.0"})

    def test_execution_budgets_cover_depth_scatter_aggregate_and_rule_count(self):
        self.add("tree", tree("grove:leaf"))
        for i in range(1200):
            child = f"grove:depth/{i + 1}" if i < 1199 else "grove:leaf"
            self.add(f"depth/{i:04}", scatter(f"grove:depth/{i}", child, 1))
        self.add("unit", scatter("grove:unit", "grove:leaf", 256))
        self.add("times", scatter("grove:times", "grove:unit", 256))
        self.add("sum", feature("aggregate", "grove:sum", features=["grove:unit"] * 256))
        child = "grove:leaf"
        for i in range(3):
            name = f"grove:weighted/{i}"
            self.add(f"weighted/{i}", feature("weighted_random", name, features=[[child, 1]] * 256))
            child = name
        self.rule("too_many", "grove:unit", 256)
        self.rule("bounded", "grove:unit", 255)
        report = self.cli("inspect")
        rows = {row["id"]: row for row in report["entries"]}
        self.assertIn("configured feature depth exceeds", rows["grove:depth/0"]["reason"])
        self.assertEqual(rows["grove:depth/1168"]["reason"], "configured feature depth exceeds 32")
        self.assertEqual(rows["grove:depth/1169"]["status"], "planned")
        for name in ("times", "sum", "too_many"):
            self.assertIn("configured feature work exceeds", rows[f"grove:{name}"]["reason"])
            self.assertEqual(rows[f"grove:{name}"]["data"]["emission"], "not_planned")
        self.assertIn("configured feature expansion exceeds", rows["grove:weighted/1"]["reason"])
        self.assertIn("configured feature expansion exceeds", rows["grove:weighted/2"]["reason"])
        self.assertEqual(rows["grove:weighted/0"]["status"], "planned")
        self.assertEqual(rows["grove:bounded"]["status"], "planned")
        converted = self.cli("convert", self.root / "fabric")
        self.assertEqual(converted["inventory"], report)
        self.assertEqual(converted["counts"], {"planned": 35, "emitted": 35, "unsupported": 1174})
        self.assertTrue({"grove:times", "grove:sum", "grove:too_many", "grove:depth/0"}.isdisjoint(
            row["id"] for row in converted["emitted"]))
