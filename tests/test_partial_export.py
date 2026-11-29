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
        safe, _ = self.pack(100)
        safe["manifest.json"]["dependencies"] = [{"module_name": "@minecraft/server", "version": "2.0.0"}]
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
        # Make the custom block genuinely resolvable in the linked pack's declarative diagnosis.
        for name in ("items/minerals/chip.json", "blocks/tile.json", "recipes/tile.json"):
            del safe[name], wrong_version[name], clean[name]
        self.archive({"Safe": safe, "Wrong": wrong_version, "Studio": resources,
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
        self.assertEqual(report["selected"], [{
            "type": "structure", "id": "lab:nested/stone", "source": "Safe.mcpack!structures/lab/nested/stone.mcstructure",
            "pack_uuid": _uuid(100), "source_sha256": hashlib.sha256(self.stone).hexdigest(), "output": _PATH,
            "data": {"source_size": [1, 1, 2], "size": [2, 1, 1], "rotation": 90, "nbt": "encoded",
                     "fidelity": "not_verified", "worldgen": "out_of_scope",
                     "dependencies": [{"id": "minecraft:stone", "java_id": "minecraft:stone", "status": "automatic"}]},
        }])
        rejected = {row["source"]: row["reason"] for row in report["rejected"]}
        self.assertEqual(set(rejected), {row["source"] for row in inventory["entries"]} - {report["selected"][0]["source"]})
        for path, reason in {
            "Safe.mcpack!structures/lab/missing.mcstructure": "block_palette[1]: lab:script_created: non-vanilla block dependency",
            "Safe.mcpack!structures/lab/unknown.mcstructure": "block_palette[0]: minecraft:unknown_block: no verified vanilla block rule",
            "Safe.mcpack!structures/lab/malformed.mcstructure": "truncated NBT",
            "Safe.mcpack!structures/lab/collides.mcstructure": "conflicting Java structure output: lab:collides",
            "Wrong.mcpack!structures/lab/wrong_version.mcstructure": f"unresolved pack dependency: {_uuid(202)} @ 2.0.0",
            "Mixed.mcpack!structures/lab/linked.mcstructure": "manifest UUID dependencies are outside the standalone export scope",
            "Mixed.mcpack!structures/lab/mixed.mcstructure": "manifest UUID dependencies are outside the standalone export scope",
            "Clean.mcpack!structures/lab/clean.mcstructure": "source pack has no recognized script blocker",
            "Safe.mcpack!features/ore.json": "only standalone behavior-pack structures are exported",
            "Safe.mcpack!scripts/main.js": "only standalone behavior-pack structures are exported",
        }.items():
            with self.subTest(path=path):
                self.assertEqual(rejected[path], reason)
        rows = {row["id"]: row for row in inventory["entries"]}
        self.assertEqual(rows["lab:mixed"]["individual_eligibility"]["status"], "eligible")
        files = self.snapshot(self.output)
        self.assertEqual(set(files), {_PATH})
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

        self.cli("export-structures", self.output)
        before = self.snapshot(self.output)
        self.cli("export-structures", self.output, error="structure export requires a new output directory")
        self.cli("convert", self.output, error=f"unowned output file: {_PATH!r}")
        self.assertEqual(self.snapshot(self.output), before)
        self.cli("export-structures", self.root, error="input and output must not overlap")
