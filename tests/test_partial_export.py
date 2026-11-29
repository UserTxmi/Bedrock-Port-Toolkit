"""Public CLI evidence for opt-in export of standalone structure artifacts."""
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tests.fixtures import _pack, _uuid, _zip
from tests.structure_fixture import encode_structure
from tests.test_structure_codec import _read_java


_SCRIPT = "unsupported manifest module: script"
_PATH = "src/generated/main/resources/data/lab/structure/nested/stone.nbt"
_STONE = ("minecraft:stone", {})


class PartialExportTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.source = self.root / "original.mcaddon"
        self.output = self.root / "artifacts"
        self.stone = encode_structure((1, 1, 2), [_STONE], {(0, 0, 1): 0})

    def archive(self, packs):
        members = {}
        for name, pack in packs.items():
            nested = io.BytesIO()
            _zip(pack, nested)
            members[f"{name}.mcpack"] = nested.getvalue()
        _zip(members, self.source)

    def pack(self, number, *, script=True):
        behavior, resources = _pack("lab", "Lab", number, extra=False)
        if script:
            behavior["manifest.json"]["modules"].append({
                "type": "script", "uuid": _uuid(number + 4), "version": [1, 0, 0], "entry": "scripts/main.js",
            })
            behavior["scripts/main.js"] = "// Original public fixture; never copied or run.\n"
        return behavior, resources

    def cli(self, command, *args, error=None):
        before = self.source.read_bytes()
        result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", command,
                                 str(self.source), *map(str, args)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(self.source.read_bytes(), before)
        if error is not None:
            self.assertEqual((result.returncode, result.stdout, result.stderr), (1, "", f"error: {error}\n"))
            return
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        report = json.loads(result.stdout)
        self.assertEqual(result.stdout, json.dumps(report, indent=2, sort_keys=True) + "\n")
        return report

    def snapshot(self, output):
        return {file.relative_to(output).as_posix(): file.read_bytes()
                for file in output.rglob("*") if file.is_file()}

    def test_only_closed_vanilla_templates_escape_whole_pack_blockers(self):
        safe, safe_resources = self.pack(100)
        safe["manifest.json"]["dependencies"].append({"module_name": "@minecraft/server", "version": "2.0.0"})
        safe_resources["manifest.json"]["dependencies"] = [{"uuid": _uuid(100), "version": [1, 0, 0]}]
        safe_resources["structures/lab/resource_only.mcstructure"] = self.stone
        safe["structures/lab/nested/stone.mcstructure"] = self.stone
        safe["structures/lab/missing.mcstructure"] = encode_structure(
            (1, 1, 2), [_STONE, ("lab:script_created", {})], {(0, 0, 1): 0})
        safe["structures/lab/unknown.mcstructure"] = encode_structure(
            (1, 1, 1), [("minecraft:unknown_block", {})], {(0, 0, 0): 0})
        safe["structures/lab/malformed.mcstructure"] = b"\x0a\x00\x00\x03"
        safe["structures/lab/collides.mcstructure"] = self.stone
        safe["features/ore.json"] = {"format_version": "1.13.0", "minecraft:ore_feature": {
            "description": {"identifier": "lab:ore"}, "count": 8,
            "replace_rules": [{"places_block": "minecraft:stone", "may_replace": ["minecraft:tuff"]}],
        }}
        wrong_version, resources = self.pack(200)
        wrong_version["manifest.json"]["dependencies"][0]["version"] = [2, 0, 0]
        wrong_version["structures/lab/wrong_version.mcstructure"] = self.stone
        wrong_version["structures/lab/collides.mcstructure"] = self.stone
        mixed, mixed_resources = self.pack(300)
        mixed["structures/lab/mixed.mcstructure"] = encode_structure(
            (1, 1, 2), [_STONE, ("lab:tile", {})], {(0, 0, 0): 0, (0, 0, 1): 1})
        mixed["structures/lab/linked.mcstructure"] = self.stone
        clean, _ = self.pack(400, script=False)
        del clean["manifest.json"]["dependencies"]
        clean["structures/lab/clean.mcstructure"] = self.stone
        # Keep the mixed palette's custom ID genuinely resolvable in the declarative diagnosis.
        for name in ("items/minerals/chip.json", "blocks/tile.json", "recipes/tile.json"):
            del safe[name], wrong_version[name], clean[name]
        self.archive({"Safe": safe, "SafeStudio": safe_resources, "Wrong": wrong_version, "Studio": resources,
                      "Mixed": mixed, "MixedStudio": mixed_resources, "Clean": clean})

        inventory = self.cli("inspect", "--rotation", 90)
        report = self.cli("export-structures", self.output, "--rotation", 90)
        self.assertEqual(report["inventory"], inventory)
        self.assertEqual({k: v for k, v in report.items() if k not in {"inventory", "selected", "rejected", "constraints"}}, {
            "mode": "structures_only", "status": "partial", "whole_addon": "not_converted",
            "script_side_effects": "unknown", "parity": "not_verified",
        })
        self.assertIn("No automatic placement, generated registries, entrypoints, scripts, or gameplay export.",
                      report["constraints"])
        safe_pack = next(p for p in inventory["packs"] if p["uuid"] == _uuid(100))
        self.assertEqual(safe_pack["whole_pack"], {"status": "blocked", "parity": "not_verified",
            "script_side_effects": "unknown", "script_blockers": [
                {"pack_uuid": _uuid(100), "reason": _SCRIPT},
                {"pack_uuid": _uuid(100), "reason": "unsupported module dependency: @minecraft/server"},
            ]})
        safe_endpoint = {"uuid": _uuid(100), "source": "Safe.mcpack!", "type": "data", "version": [1, 0, 0]}
        studio_endpoint = {"uuid": _uuid(102), "source": "SafeStudio.mcpack!", "type": "resources", "version": [1, 0, 0]}
        selected = {row["id"]: row for row in report["selected"]}
        self.assertEqual(set(selected), {"lab:nested/stone", "lab:linked"})
        self.assertEqual(selected["lab:nested/stone"], {
            "type": "structure", "id": "lab:nested/stone", "source": "Safe.mcpack!structures/lab/nested/stone.mcstructure",
            "pack_uuid": _uuid(100), "source_sha256": hashlib.sha256(self.stone).hexdigest(), "output": _PATH,
            "manifest_dependencies": [{"from": safe_endpoint, "to": studio_endpoint},
                                      {"from": studio_endpoint, "to": safe_endpoint}],
            "data": {"source_size": [1, 1, 2], "size": [2, 1, 1], "rotation": 90, "nbt": "encoded",
                     "fidelity": "not_verified", "worldgen": "out_of_scope",
                     "dependencies": [{"id": "minecraft:stone", "java_id": "minecraft:stone", "status": "automatic"}]},
        })
        self.assertEqual(selected["lab:linked"]["manifest_dependencies"], [{
            "from": {"uuid": _uuid(300), "source": "Mixed.mcpack!", "type": "data", "version": [1, 0, 0]},
            "to": {"uuid": _uuid(302), "source": "MixedStudio.mcpack!", "type": "resources", "version": [1, 0, 0]},
        }])
        rejected = {row["source"]: row["reason"] for row in report["rejected"]}
        self.assertEqual(set(rejected), {row["source"] for row in inventory["entries"]} -
                         {row["source"] for row in selected.values()})
        for path, reason in {
            "Safe.mcpack!structures/lab/missing.mcstructure": "block_palette[1]: lab:script_created: non-vanilla block dependency",
            "Safe.mcpack!structures/lab/unknown.mcstructure": "block_palette[0]: minecraft:unknown_block: no verified vanilla block rule",
            "Safe.mcpack!structures/lab/malformed.mcstructure": "truncated NBT",
            "Safe.mcpack!structures/lab/collides.mcstructure": "conflicting Java structure output: lab:collides",
            "Wrong.mcpack!structures/lab/wrong_version.mcstructure": f"unresolved pack dependency: {_uuid(202)} @ 2.0.0",
            "Mixed.mcpack!structures/lab/mixed.mcstructure": "block_palette[1]: lab:tile: non-vanilla block dependency",
            "SafeStudio.mcpack!structures/lab/resource_only.mcstructure": "only standalone behavior-pack structures are exported",
            "Clean.mcpack!structures/lab/clean.mcstructure": "source pack has no recognized script blocker",
            "Safe.mcpack!features/ore.json": "only standalone behavior-pack structures are exported",
            "Safe.mcpack!scripts/main.js": "only standalone behavior-pack structures are exported",
        }.items():
            with self.subTest(path=path):
                self.assertEqual(rejected[path], reason)
        rows = {row["id"]: row for row in inventory["entries"]}
        self.assertEqual(rows["lab:mixed"]["individual_eligibility"]["status"], "eligible")
        files = self.snapshot(self.output)
        self.assertEqual(set(files), {_PATH, "src/generated/main/resources/data/lab/structure/linked.nbt"})
        self.assertEqual(files[_PATH], files[selected["lab:linked"]["output"]])
        nbt = _read_java(files[_PATH])
        self.assertEqual((nbt["size"], nbt["palette"], nbt["blocks"], nbt["entities"]),
                         ([2, 1, 1], [{"id": "minecraft:stone"}], [{"pos": [0, 0, 0], "state": 0}], []))

    def test_unresolved_manifest_dependencies_never_create_an_output(self):
        pack, _ = self.pack(100)
        pack["manifest.json"]["dependencies"].extend([
            {"module_name": "@fixture/unknown", "version": "1.0.0"},
            {"module_name": "@minecraft/server", "version": "2.0.0"},
        ])
        pack["structures/lab/nested/stone.mcstructure"] = self.stone
        self.archive({"Gameplay": pack})
        report = self.cli("export-structures", self.output)
        self.assertEqual((report["status"], report["selected"], self.output.exists()), ("no_artifacts", [], False))
        template, = (row for row in report["rejected"] if row["type"] == "structure")
        self.assertEqual(template["reason"], f"unsupported module dependency: @fixture/unknown; "
                                             f"unresolved pack dependency: {_uuid(102)} @ 1.0.0")

    def test_companion_must_be_unique_pure_and_closed(self):
        def check(case, mutate, reason, *, invalid_input=False):
            with self.subTest(case=case):
                pack, companion = self.pack(100)
                pack["structures/lab/nested/stone.mcstructure"] = self.stone
                packs = {"Gameplay": pack, "Studio": companion}
                mutate(packs, companion["manifest.json"])
                self.archive(packs)
                if invalid_input:
                    self.cli("export-structures", self.output, error=reason)
                else:
                    report = self.cli("export-structures", self.output)
                    template, = (row for row in report["rejected"] if row["id"] == "lab:nested/stone")
                    self.assertEqual((report["status"], report["selected"], template["reason"]),
                                     ("no_artifacts", [], reason))
                self.assertFalse(self.output.exists())

        check("duplicate UUID", lambda packs, _: packs.update(Clone=packs["Studio"]),
              f"duplicate pack UUID: {_uuid(102)}", invalid_input=True)
        check("not a resource pack", lambda _, doc: doc["modules"][0].update(type="data"),
              f"Studio.mcpack!: expected a pure resource-pack companion for {_uuid(102)}")
        check("impure resource pack", lambda _, doc: doc["modules"].append({"type": "script"}),
              f"Studio.mcpack!: expected a pure resource-pack companion for {_uuid(102)} (unsupported manifest module: script)")
        check("unknown companion dependency", lambda _, doc: doc.update(dependencies=[
            {"module_name": "@fixture/unknown", "version": "1.0.0"},
        ]), "unsupported module dependency: @fixture/unknown")
        check("wrong backlink version", lambda _, doc: doc.update(dependencies=[
            {"uuid": _uuid(100), "version": [2, 0, 0]},
        ]), f"unresolved pack dependency: {_uuid(100)} @ 2.0.0")

        def transitive(packs, doc, version):
            _, third = self.pack(200)
            packs["Third"] = third
            doc["dependencies"] = [{"uuid": _uuid(202), "version": version}]

        check("wrong transitive version", lambda packs, doc: transitive(packs, doc, [2, 0, 0]),
              f"unresolved pack dependency: {_uuid(202)} @ 2.0.0")
        check("exact but not a backlink", lambda packs, doc: transitive(packs, doc, [1, 0, 0]),
              f"Studio.mcpack!: companion UUID dependencies must be empty or an exact backlink to {_uuid(100)}")

        def transitive_unknown(packs, doc):
            transitive(packs, doc, [1, 0, 0])
            packs["Third"]["manifest.json"]["dependencies"] = [
                {"module_name": "@fixture/transitive", "version": "1.0.0"},
            ]

        check("unknown dependency of a transitive target", transitive_unknown,
              "unsupported module dependency: @fixture/transitive")

        def extra_companion(packs, _):
            _, third = self.pack(200)
            packs["Third"] = third
            packs["Gameplay"]["manifest.json"]["dependencies"].append({"uuid": _uuid(202), "version": [1, 0, 0]})

        check("multiple exact companions", extra_companion,
              "Gameplay.mcpack!: expected at most one resource-pack companion UUID dependency")

    def test_default_and_partial_output_cannot_overwrite_each_other(self):
        pack, _ = self.pack(100)
        del pack["manifest.json"]["dependencies"]
        pack["structures/lab/nested/stone.mcstructure"] = self.stone
        self.archive({"Gameplay": pack})
        project = self.root / "fabric"
        normal = self.cli("convert", project)
        self.assertEqual(normal, {"inventory": self.cli("inspect"), "emitted": [],
                                  "counts": {"planned": 0, "emitted": 0, "unsupported": 5}})
        manual = project / "src/main/resources/keep.txt"
        manual.write_bytes(b"manual content\n")
        before = self.snapshot(project)
        self.cli("export-structures", project, error="structure export requires a new output directory")
        self.cli("export-structures", project / "nested", error="structure export must not be inside a generated project")
        self.assertEqual(self.snapshot(project), before)
        self.assertFalse((project / "nested").exists())
        self.assertEqual(self.cli("convert", project), normal)
        self.assertEqual(self.snapshot(project), before)

        standalone = self.cli("export-structures", self.output)
        selected, = standalone["selected"]
        self.assertEqual(selected["manifest_dependencies"], [])
        before = self.snapshot(self.output)
        self.cli("export-structures", self.output, error="structure export requires a new output directory")
        self.cli("convert", self.output, error=f"unowned output file: {_PATH!r}")
        self.assertEqual(self.snapshot(self.output), before)
        self.cli("export-structures", self.root, error="input and output must not overlap")
