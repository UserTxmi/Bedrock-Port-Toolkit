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

from bedrock_port.port_compare import compare_inventory
from bedrock_port.reader import InputError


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

    def snapshot(self):
        return {path.relative_to(self.host).as_posix(): path.read_bytes() if path.is_file() else None
                for path in self.host.rglob("*")}

    @staticmethod
    def entry(family, name, *, key=None, kind=None):
        return {"key": key or f"{family}:{name}", "family": family, "kind": kind or family,
                "id": f"fixture:{name}", "path": f"source/{key or name}.json".replace(":", "_"),
                "status": "manual"}

    def compare(self, entries, *, error=None, host=None):
        data = {"nodes": entries}
        before = self.snapshot(), deepcopy(data)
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
        self.assertEqual((self.snapshot(), data), before)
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
        self.write(java, '''class Manual {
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
        self.write(dup, f"class Manual {{ void example() {{\n{call}\n{call}\n}} }}")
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
        self.assertEqual([e["line"] for e in rows["item:duplicate"]["evidence"]], [2, 3])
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
