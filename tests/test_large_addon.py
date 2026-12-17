import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

from tests.fixtures import _bytes, _pack


_ASSET_COUNT = 31_100
_DEFAULT_LIMIT = 65_536


def _write_pack(directory, files):
    for relative, value in files.items():
        path = directory / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(_bytes(value))


def _write_archive(destination, pack_paths, *, base):
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as output:
        for path in pack_paths:
            output.write(path, path.relative_to(base).as_posix())


def _large_addon(root):
    behavior, resources = _pack("large", "Large", 400, extra=True)
    scripts, _ = _pack("scripted", "Scripted", 500, extra=False)
    manifest = scripts["manifest.json"]
    manifest["modules"].append({"type": "script", "language": "javascript",
                                "entry": "scripts/main.js", "version": [1, 0, 0],
                                "uuid": "00000000-0000-4000-8000-000000000506"})
    manifest["dependencies"] = [{"module_name": "@minecraft/server", "version": "1.10.0"}]
    directory = root / "addon"
    png = resources["textures/art/chip.png"]
    resources.update({f"textures/bulk/{index:05d}.png": png for index in range(_ASSET_COUNT)})
    _write_pack(directory / "Logic", behavior)
    _write_pack(directory / "Art", resources)
    _write_pack(directory / "Scripts", {"manifest.json": manifest, "scripts/main.js": b"export {};\n"})
    archives = root / "packs"
    archives.mkdir()
    for pack in ("Art", "Logic", "Scripts"):
        source = directory / pack
        _write_archive(archives / f"{pack}.mcpack", (p for p in source.rglob("*") if p.is_file()), base=source)
    flat, nested = root / "flat.mcaddon", root / "nested.mcaddon"
    _write_archive(flat, (p for p in directory.rglob("*") if p.is_file()), base=directory)
    _write_archive(nested, sorted(archives.iterdir()), base=archives)
    return directory, flat, nested


class LargeAddonTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)

    def inspect(self, path):
        return subprocess.run([sys.executable, "-B", "-m", "bedrock_port", "inspect", str(path)],
                              text=True, encoding="utf-8", capture_output=True)

    def report(self, path):
        result = self.inspect(path)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        report = json.loads(result.stdout)
        self.assertEqual(result.stdout, json.dumps(report, indent=2, sort_keys=True) + "\n")
        return report

    def test_inspect_large_directory_and_archives(self):
        directory, flat, nested = _large_addon(self.root)
        reports = {}
        for path in (directory, flat, nested):
            with self.subTest(layout=path.name):
                reports[path] = self.report(path)
        if len(reports) != 3:
            return  # The failing layouts are already identified by the subtests.
        expected = reports[directory]
        self.assertEqual(reports[flat], expected)
        nested_report = reports[nested]
        self.assertEqual([pack["source"] for pack in nested_report["packs"]],
                         ["Art.mcpack!", "Logic.mcpack!", "Scripts.mcpack!"])
        self.assertEqual(nested_report, {
            **expected,
            "packs": [{**pack, "source": pack["source"] + ".mcpack!"} for pack in expected["packs"]],
            "entries": [{**entry, "source": entry["source"].replace("/", ".mcpack!", 1)}
                        for entry in expected["entries"]],
        })
        self.assertEqual(expected["compatibility_totals"], {"automatic": 5, "manual": 0, "unsupported": 3})
        entries = {entry["id"]: entry for entry in expected["entries"] if entry["id"] is not None}
        self.assertEqual((entries["large:chip"]["status"], entries["large:chip"]["compatibility"]),
                         ("planned", "automatic"))
        self.assertEqual((entries["large:bright"]["status"], entries["large:bright"]["compatibility"]),
                         ("planned", "automatic"))
        self.assertIs(entries["large:bright"]["data"]["glint"], True)
        self.assertEqual(entries["large:bright_recipe"]["status"], "planned")
        self.assertEqual(entries["large:marked"]["reason"], "unsupported components: tag:marked")
        self.assertEqual(entries["large:marked_recipe"]["reason"], "unresolved recipe item: large:marked")
        script = next(entry for entry in expected["entries"] if entry["source"] == "Scripts/scripts/main.js")
        self.assertEqual((script["status"], script["reason"]), ("unsupported", "unsupported data content: scripts"))
        packs = {pack["source"]: pack for pack in expected["packs"]}
        self.assertEqual(packs["Logic"]["dependencies"], [packs["Art"]["uuid"]])
        self.assertEqual(packs["Scripts"]["issues"], ["unsupported manifest module: script",
                                                    "unsupported module dependency: @minecraft/server"])

    def test_entry_limit_counts_directories_and_nested_members_in_one_budget(self):
        _, resources = _pack("boundary", "Boundary", 600, extra=False)
        # The top-level ZIP counts the explicit directory and the .mcpack itself.
        fillers = _DEFAULT_LIMIT - 2 - len(resources)
        inner = self.root / "art.mcpack"
        outer = self.root / "boundary.mcaddon"
        with zipfile.ZipFile(inner, "w") as output:
            for path, value in resources.items():
                output.writestr(path, _bytes(value))
            for index in range(fillers):
                output.writestr(f"textures/bulk/{index:05d}.png", b"")
        with zipfile.ZipFile(outer, "w", compression=zipfile.ZIP_DEFLATED) as output:
            output.writestr("packs/", b"")
            output.write(inner, "packs/art.mcpack")
        report = self.report(outer)
        self.assertEqual(report["entries"], [])
        self.assertEqual([pack["source"] for pack in report["packs"]], ["packs/art.mcpack!"])
        with zipfile.ZipFile(outer, "a") as output:
            output.writestr("extra/", b"")
        original = outer.read_bytes()
        result = self.inspect(outer)
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (1, "", "error: input exceeds 65536 entries (including directories and nested archives)\n"))
        self.assertEqual(outer.read_bytes(), original)
        self.assertEqual(sorted(path.name for path in self.root.iterdir()), ["art.mcpack", "boundary.mcaddon"])
