"""Public conversion gate for an exact dependency version across nested packs."""

from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tests.fixtures import _pack, _png, _zip


_REQUESTED = "1.0.0+fixture.2"
_NEAR = "1.0.0+fixture.1"


def _manifest_v3(manifest, version):
    manifest["format_version"] = 3
    manifest["header"].update(version=version, min_engine_version="1.20.0")
    manifest["modules"][0]["version"] = "1.0.0"


def _nested(files):
    stream = BytesIO()
    _zip(files, stream)
    return stream.getvalue()


class PackResolutionTests(unittest.TestCase):
    def test_convert_nested_pairs_checks_exact_semver_before_emitting(self):
        inputs = {}
        companions = {}
        for namespace, number, color in (("linked", 903, (22, 100, 34)), ("other", 913, (140, 100, 34))):
            bp, rp = _pack(namespace, namespace, number, extra=False)
            _manifest_v3(bp["manifest.json"], "1.0.0")
            _manifest_v3(rp["manifest.json"], _REQUESTED)
            bp["manifest.json"]["dependencies"][0]["version"] = _REQUESTED
            rp["textures/art/chip.png"] = _png(color)
            inputs[f"Bundle/{namespace}/Logic.mcpack"] = _nested(bp)
            companions[namespace] = rp
        other_uuid = companions["other"]["manifest.json"]["header"]["uuid"]

        with TemporaryDirectory() as scratch:
            root = Path(scratch)
            linked_outputs = []
            for name, version, expected in (("near", _NEAR, {"linked"}), ("exact", _REQUESTED, {"linked", "other"})):
                with self.subTest(version=version):
                    rp = deepcopy(companions["other"])
                    rp["manifest.json"]["header"]["version"] = version
                    source = root / f"{name}.mcaddon"
                    _zip(inputs | {"Bundle/linked/Art.mcpack": _nested(companions["linked"]),
                                   "Bundle/other/Art.mcpack": _nested(rp)}, source)
                    original = source.read_bytes()
                    target = root / name
                    result = subprocess.run(
                        [sys.executable, "-B", "-m", "bedrock_port", "convert", str(source), str(target)],
                        capture_output=True, text=True, encoding="utf-8",
                    )
                    self.assertEqual((result.returncode, result.stderr), (0, ""))
                    self.assertEqual(source.read_bytes(), original)
                    report = json.loads(result.stdout)
                    packs = {row["source"]: row for row in report["inventory"]["packs"]}
                    self.assertEqual(packs["Bundle/other/Art.mcpack!"]["version"], version)
                    reason = f"unresolved pack dependency: {other_uuid} @ {_REQUESTED}"
                    self.assertEqual(packs["Bundle/other/Logic.mcpack!"]["issues"],
                                     [reason] if name == "near" else [])
                    affected = [row for row in report["inventory"]["entries"]
                                if row["source"].startswith("Bundle/other/Logic.mcpack!")]
                    self.assertEqual(len(affected), 3)
                    self.assertEqual({(r["status"], r.get("reason")) for r in affected},
                                     {("unsupported", reason)} if name == "near" else {("planned", None)})
                    self.assertEqual({row["id"] for row in report["emitted"]},
                                     {f"{ns}:{item}" for ns in expected for item in ("chip", "tile", "tile_recipe")})
                    resources = target / "src/generated/main/resources"
                    for namespace in companions:
                        texture = resources / f"assets/{namespace}/textures/item/chip.png"
                        recipe = resources / f"data/{namespace}/recipe/tile_recipe.json"
                        if namespace in expected:
                            self.assertEqual(texture.read_bytes(), companions[namespace]["textures/art/chip.png"])
                            self.assertTrue(recipe.is_file())
                            if namespace == "linked":
                                linked_outputs.append((texture.read_bytes(), recipe.read_bytes()))
                        else:
                            self.assertFalse((resources / f"assets/{namespace}").exists())
                            self.assertFalse((resources / f"data/{namespace}").exists())
            self.assertEqual(len(linked_outputs), 2)
            self.assertEqual(linked_outputs[0], linked_outputs[1])
