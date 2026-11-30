"""Static comparison against independent Fabric hosts, never the active port."""
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from bedrock_port.__main__ import main
from bedrock_port.port_compare import compare_inventory
from bedrock_port.reader import InputError
from tests import advanced_fixture


MINECRAFT_IMPORTS = '''import net.minecraft.core.Registry;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.resources.Identifier;
'''


class PortCompareTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.host = Path(scratch.name) / "host"
        self.write("src/main/resources/fabric.mod.json", '{"id":"independent_fixture"}')
        self.write("build.gradle", "throw new RuntimeException('never run Gradle')")

    def write(self, relative, contents):
        path = self.host / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents if isinstance(contents, bytes) else contents.encode())
        return path

    def snapshot(self, root=None):
        root = root or self.host
        return {path.relative_to(root).as_posix(): path.read_bytes() if path.is_file() else None
                for path in root.rglob("*")}

    @staticmethod
    def entry(family, name, *, key=None, kind=None):
        return {"key": key or f"{family}:{name}", "family": family, "kind": kind or family,
                "id": f"fixture:{name}", "path": f"source/{key or name}.json".replace(":", "_"),
                "status": "manual"}

    def compare(self, entries, *, error=None, host=None):
        data = {"nodes": entries}
        observed_root = host if error is None else None
        before = self.snapshot(observed_root), deepcopy(data)
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            if error is None:
                report = compare_inventory(data, host or self.host)
            else:
                with self.assertRaises(InputError) as caught:
                    compare_inventory(data, host or self.host)
                self.assertEqual(str(caught.exception), error)
                report = None
        self.assertEqual((out.getvalue(), err.getvalue()), ("", ""))
        self.assertEqual((self.snapshot(observed_root), data), before)
        return report

    def test_typed_paths_and_calls_are_hints_not_fidelity(self):
        asset = "src/main/resources/assets/fixture/items/looks.json"
        recipe = "src/main/resources/data/fixture/recipe/looks.json"
        template = "src/generated/main/resources/data/fixture/structure/nested/ruin.nbt"
        placed = "src/main/resources/data/fixture/worldgen/placed_feature/looks.json"
        java = "src/main/java/probe/Manual.java"
        for path in (asset, recipe, placed):
            self.write(path, "{}")
        self.write(template, b"opaque NBT bytes, not loaded")
        self.write(java, MINECRAFT_IMPORTS + '''class Manual {
  void example() {
    Registry.register(BuiltInRegistries.ITEM, Identifier.fromNamespaceAndPath("fixture", "chip"), chip);
    Registry.register(BuiltInRegistries.ENTITY_TYPE, Identifier.parse("fixture:beast"), beast);
    String lead = "fixture:lead";
    // Registry.register(BuiltInRegistries.ITEM, "fixture:line", item);
    /* Registry.register(BuiltInRegistries.ITEM, "fixture:block_comment", item); */
    String doc = """
        Registry.register(BuiltInRegistries.ITEM, "fixture:text_block", item);
        """;
  }
}''')
        entries = [self.entry(family, name, kind=kind) for family, name, kind in (
            ("item", "chip", None), ("item", "lead", None), ("item", "line", None),
            ("item", "block_comment", None), ("item", "text_block", None), ("entity", "beast", None),
            ("block", "beast", None), ("item", "looks", None), ("block", "looks", None),
            ("recipe", "looks", "recipe_shaped"), ("structure", "nested/ruin", None),
            ("worldgen", "looks", "feature_rule"), ("worldgen", "looks", "world_feature"),
        )]
        entries[-1]["key"] = "worldgen:configured"
        report = self.compare(entries)
        self.assertEqual(json.dumps(report), json.dumps(self.compare(entries[::-1])))
        rows = {row["key"]: row for row in report.get("observations", [])}
        expected = {
            "item:chip": ("apparent_registration", "static_call", "registration_call", java),
            "entity:beast": ("apparent_registration", "static_call", "registration_call", java),
            "item:lead": ("uncertain_candidate", "textual_only", "java_literal", java),
            "item:looks": ("present_resource", "path_only", "resource_path", asset),
            "recipe:looks": ("present_resource", "path_only", "resource_path", recipe),
            "structure:nested/ruin": ("present_resource", "path_only", "resource_path", template),
            "worldgen:looks": ("present_resource", "path_only", "resource_path", placed),
        }
        for key in ("item:line", "item:block_comment", "item:text_block", "block:beast", "block:looks",
                    "worldgen:configured"):
            expected[key] = ("missing_or_unobserved", "none", None, None)
        self.assertEqual({key: (row["status"], row["confidence"],
                                next((e["kind"] for e in row["evidence"]), None),
                                next((e["path"] for e in row["evidence"]), None))
                          for key, row in rows.items()}, expected)
        for entry in entries:
            row = rows[entry["key"]]
            self.assertEqual((row["family"], row["id"], row["path"], row["source_status"], row["verification"]),
                             (entry["family"], entry["id"], entry["path"], "manual", "not_run"))
        self.assertEqual(report["existing_keys"], sorted(key for key, (status, *_) in expected.items()
                         if status in {"present_resource", "apparent_registration"}))
        self.assertEqual(report["pending_keys"], sorted(set(rows) - set(report["existing_keys"])))
        self.assertEqual(report["conflict_keys"], [])
        self.assertEqual(report["summary"], {"present_resource": 4, "apparent_registration": 2,
                         "uncertain_candidate": 1, "missing_or_unobserved": 6, "conflict": 0})

    def test_reports_id_owners_and_casefolded_file_and_directory_collisions(self):
        dup = "src/main/java/Manual.java"
        call = 'Registry.register(BuiltInRegistries.ITEM, "fixture:duplicate", item);'
        self.write(dup, MINECRAFT_IMPORTS + f"class Manual {{ void example() {{\n{call}\n{call}\n}} }}")
        recipe = "data/fixture/recipe/shared.json"
        for root in ("src/main/resources", "src/generated/main/resources"):
            self.write(f"{root}/{recipe}", "{}")
        case = "src/main/resources/assets/fixture/items/Case.json"
        parent = "src/main/resources/data/fixture/structure/blocked"
        folder = "src/main/resources/data/fixture/recipe/folder.json"
        self.write(case, "{}")
        self.write(parent, "not a directory")
        self.write(f"{folder}/manual.txt", "preserve")
        self.write("src/main/resources/data/fixture/recipe/owned.json", "{}")
        entries = [self.entry("item", "duplicate"), self.entry("recipe", "shared"),
                   self.entry("item", "case"), self.entry("structure", "blocked/nested"),
                   self.entry("recipe", "folder"), self.entry("recipe", "owned"),
                   self.entry("recipe", "owned", key="second-owner", kind="recipe_furnace")]
        report = self.compare(entries)
        self.assertEqual(report.get("conflict_keys"), sorted(e["key"] for e in entries))
        self.assertEqual(report["existing_keys"], [])
        self.assertEqual(report["pending_keys"], report["conflict_keys"])
        rows = {row["key"]: row for row in report["observations"]}
        for row in rows.values():
            self.assertEqual((row["status"], row["confidence"], row["verification"]),
                             ("conflict", "ambiguous", "not_run"))
        self.assertEqual([e["line"] for e in rows["item:duplicate"]["evidence"]], [5, 6])
        self.assertEqual({e["kind"] for e in rows["recipe:shared"]["evidence"]},
                         {"duplicate_host_resource"})
        for key, path in (("item:case", case), ("structure:blocked/nested", parent), ("recipe:folder", folder)):
            self.assertEqual(rows[key]["evidence"], [{"kind": "destination_path", "path": path}])
        for key, other in (("recipe:owned", "second-owner"), ("second-owner", "recipe:owned")):
            self.assertIn({"kind": "duplicate_source_id", "key": other, "owner_count": 2}, rows[key]["evidence"])

    def test_ignores_private_cache_and_unrelated_content_and_does_not_open_resources(self):
        ignored_paths = (
            "build.gradle", "gradle.properties", ".gradle/Generated.java", "subproject/src/main/java/Sub.java",
            "src/main/java/.private/Hidden.java", "src/main/java/cache/Cached.java",
            "src/main/java/secrets/Keys.java", "src/main/java/library.jar", "src/main/js/evil.js",
            "src/test/java/TestOnly.java", "src/main/resources/assets/fixture/private/items/hidden.json",
            "src/main/resources/assets/fixture/items/visible.json", "src/main/resources/assets/fixture/junk.bin",
        )
        for path in ignored_paths:
            self.write(path, 'Registry.register(BuiltInRegistries.ITEM, "fixture:hidden", item);')
        original = Path.open

        def guarded_open(path, *args, **kwargs):
            if path.relative_to(self.host).as_posix() in ignored_paths:
                self.fail(f"unexpected read: {path.name}")
            return original(path, *args, **kwargs)

        entries = [self.entry("item", "hidden"), self.entry("item", "visible")]
        before = self.snapshot()
        with patch.object(Path, "open", guarded_open):
            report = compare_inventory({"nodes": entries}, self.host)
        self.assertEqual(report.get("existing_keys"), ["item:visible"])
        self.assertEqual(report["pending_keys"], ["item:hidden"])
        self.assertEqual(self.snapshot(), before)

    def test_call_requires_production_location_and_unshadowed_minecraft_names(self):
        cases = {
            "game_test": ("src/gametest/java/Checks.java", MINECRAFT_IMPORTS, ""),
            "other_set": ("src/unknown/java/Extra.java", MINECRAFT_IMPORTS, ""),
            "fake": ("src/main/java/Fake.java", "", "class Registry {} class BuiltInRegistries {}"),
            "local": ("src/main/java/Local.java", MINECRAFT_IMPORTS, "var Registry = replacement;"),
            "nested": ("src/main/java/Nested.java", MINECRAFT_IMPORTS, "class BuiltInRegistries {}"),
            "identifier": ("src/main/java/Shadowed.java", MINECRAFT_IMPORTS, "class Identifier {}"),
            "real": ("src/client/java/Client.java", MINECRAFT_IMPORTS, ""),
        }
        for name, (path, imports, shadow) in cases.items():
            self.write(path, imports + f'''class Code {{
    void register() {{
        {shadow}
        Registry.register(BuiltInRegistries.ITEM, Identifier.fromNamespaceAndPath("fixture", "{name}"), item);
    }}
}}''')
        qualified = "src/main/java/Qualified.java"
        self.write(qualified, '''class Qualified {
    void register() {
        net.minecraft.core.Registry.register(net.minecraft.core.registries.BuiltInRegistries.ITEM,
            net.minecraft.resources.Identifier.parse("fixture:qualified"), item);
    }
}''')
        entries = [self.entry("item", name) for name in (*cases, "qualified")]
        report = self.compare(entries)
        self.assertEqual(report["existing_keys"], ["item:qualified", "item:real"])
        self.assertEqual(report["conflict_keys"], [])
        self.assertEqual(report["pending_keys"], sorted(set(e["key"] for e in entries) - set(report["existing_keys"])))
        for row in report["observations"]:
            name = row["id"].partition(":")[2]
            if name in ("real", "qualified"):
                path, line = (qualified, 3) if name == "qualified" else (cases[name][0], 7)
                expected = ("apparent_registration", "static_call", [{"kind": "registration_call", "path": path, "line": line}])
            else:
                expected = ("uncertain_candidate", "textual_only", [{"kind": "java_literal", "path": cases[name][0]}])
            self.assertEqual((row["status"], row["confidence"], row["evidence"]), expected)
            self.assertEqual(row["verification"], "not_run")

    def test_embedded_loot_compares_exact_expected_paths_against_convert_and_hand_authored_hosts(self):
        expected = "data/enamelworks/loot_table/blocks/tile.json"
        row = self.entry("loot_table", "bedrock_alias")
        row.update(id="enamelworks:bedrock_alias", path="loot_tables/blocks/bedrock_alias.json",
                   emission="embedded", resource_locations=[expected])
        addon = advanced_fixture.build(self.host.parent / "addon")
        converted = self.host.parent / "converted"
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["convert", str(addon), str(converted)])
        self.assertEqual((code, err.getvalue()), (0, ""))
        self.assertEqual(out.getvalue(), json.dumps(json.loads(out.getvalue()), indent=2, sort_keys=True) + "\n")
        generated_path = f"src/generated/main/resources/{expected}"
        original = (converted / generated_path).read_bytes()
        self.assertTrue(original)

        def observation(status, confidence, evidence, *, node=row, host=None):
            report = self.compare([node], host=host)
            result, = report["observations"]
            self.assertEqual((result["status"], result["confidence"], result["verification"], result["evidence"]),
                             (status, confidence, "not_run", evidence))
            self.assertEqual(report["existing_keys"], [node["key"]] if status == "present_resource" else [])
            self.assertEqual(report["pending_keys"], [] if status == "present_resource" else [node["key"]])
            self.assertEqual(report["conflict_keys"], [node["key"]] if status == "conflict" else [])

        observation("present_resource", "path_only", [{"kind": "resource_path", "path": generated_path}], host=converted)
        self.assertEqual((converted / generated_path).read_bytes(), original)
        leaf = f"src/main/resources/{expected}"
        guess = "src/main/resources/data/enamelworks/loot_table/bedrock_alias.json"
        self.write(guess, "{}")
        observation("missing_or_unobserved", "none", [])
        test_resource = f"src/gametest/resources/{expected}"
        self.write(test_resource, "{}")
        observation("uncertain_candidate", "path_only", [{"kind": "non_production_resource", "path": test_resource}])
        directory_host = self.host.parent / "directory-collision"
        manifest = "src/main/resources/fabric.mod.json"
        (directory_host / manifest).parent.mkdir(parents=True)
        (directory_host / manifest).write_bytes((self.host / manifest).read_bytes())
        (directory_host / leaf).mkdir(parents=True)
        observation("conflict", "ambiguous", [{"kind": "destination_path", "path": leaf}], host=directory_host)
        self.assertTrue((directory_host / leaf).is_dir())
        self.write(leaf, "{}")
        observation("present_resource", "path_only", [{"kind": "resource_path", "path": leaf}])
        observation("missing_or_unobserved", "none", [], node={**row, "resource_locations": []})
        observation("missing_or_unobserved", "none", [], node={k: v for k, v in row.items() if k != "resource_locations"})
        second = "data/enamelworks/loot_table/blocks/second.json"
        multiple = {**row, "resource_locations": [second, expected]}
        observation("uncertain_candidate", "path_only", [{"kind": "resource_path", "path": leaf}], node=multiple)
        second_leaf = f"src/main/resources/{second}"
        self.write(second_leaf, "{}")
        observation("present_resource", "path_only", [{"kind": "resource_path", "path": path}
                                                      for path in (second_leaf, leaf)], node=multiple)
        self.write(generated_path, "{}")
        observation("conflict", "ambiguous", [{"kind": "duplicate_host_resource", "path": path}
                                               for path in (generated_path, leaf)])

    def test_unicode_escapes_do_not_turn_comment_text_into_registration_evidence(self):
        self.write("src/main/java/Escapes.java", r'''
class Escapes {
    void example() {
        \u002f\u002f Registry.register(BuiltInRegistries.ITEM, "fixture:chip", chip);
    }
}
''')
        report = self.compare([self.entry("item", "chip")])
        row, = report["observations"]
        self.assertEqual((row["status"], row["confidence"], row["verification"], row["evidence"]),
                         ("missing_or_unobserved", "none", "not_run", []))
        self.assertEqual((report["existing_keys"], report["conflict_keys"], report["pending_keys"]),
                         ([], [], ["item:chip"]))

    def test_rejects_unsafe_root_linked_evidence_and_oversized_java(self):
        entry = self.entry("item", "chip")
        traversal = self.host / ".." / "host"
        self.compare([entry], host=traversal, error=f"unsafe Fabric project path: {str(traversal)!r}")
        original = self.host.parent / "original.java"
        original.write_text("// not owned by the host", encoding="utf-8")
        java = "src/main/java/Alias.java"
        path = self.host / java
        path.parent.mkdir(parents=True)
        os.link(original, path)
        self.compare([entry], error=f"unsafe Fabric project path: {java!r}")
        self.assertEqual(original.read_text(encoding="utf-8"), "// not owned by the host")
        path.unlink()
        large = "src/main/java/Huge.java"
        self.write(large, b" " * (1024 * 1024 + 1))
        self.compare([entry], error=f"Fabric project scan file exceeds 1 MiB: {large!r}")
