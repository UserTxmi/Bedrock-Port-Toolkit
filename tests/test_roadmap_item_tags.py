"""Counterfactual source fixtures; these tests do not establish Bedrock tag behavior."""
import io
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile, ZipInfo

from tests.fixtures import build

GAMEPLAY = "Bundles/Gameplay.mcpack"
MARKED_BLOCK = "blocks/marked.json"
MARKED_RECIPE = "recipes/marked.json"
MARKED = "pixelkiln:marked"
RECIPE = "pixelkiln:marked_recipe"
LEGACY_FLAG = "tag:marked"
NAMESPACED_FLAG = "tag:pixelkiln:marked"
RESOURCE_ROOT = "src/generated/main/resources"


def _contents(path):
    with ZipFile(path) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def _zip(stream_or_path, files):
    with ZipFile(stream_or_path, mode="w") as archive:
        for name, raw in sorted(files.items()):
            archive.writestr(ZipInfo(name), raw)


def _variant(original, output, replacement=None):
    """Copy both packs; change only the tagged block definition in Gameplay."""
    members = _contents(original)
    pack = _contents(io.BytesIO(members[GAMEPLAY]))
    marked = json.loads(pack[MARKED_BLOCK])
    components = marked["minecraft:block"]["components"]
    if components.pop(LEGACY_FLAG) != {}:
        raise ValueError("expected the original empty legacy flag")
    if replacement is not None:
        components[replacement] = {}
    pack[MARKED_BLOCK] = (json.dumps(marked, sort_keys=True) + "\n").encode()
    output_pack = io.BytesIO()
    _zip(output_pack, pack)
    members[GAMEPLAY] = output_pack.getvalue()
    _zip(output, members)
    return pack


class PixelKilnTagContrast(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        _, self.source = build(self.root)
        self.original = self.source.read_bytes()
        self.gameplay = _contents(io.BytesIO(_contents(self.source)[GAMEPLAY]))
        definition = json.loads(self.gameplay[MARKED_BLOCK])
        self.assertEqual(definition["format_version"], "1.26.0")
        self.assertEqual(definition["minecraft:block"]["components"][LEGACY_FLAG], {})
        recipe = json.loads(self.gameplay[MARKED_RECIPE])["minecraft:recipe_shaped"]
        self.assertEqual(recipe["key"], {"M": {"item": MARKED}})
        self.assertEqual(recipe["tags"], ["crafting_table"])

    def convert(self, source, destination):
        dest = self.root / destination
        result = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", "convert", str(source), str(dest)],
                                capture_output=True, encoding="utf-8")
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        data = json.loads(result.stdout)
        entries = {entry["id"]: entry for entry in data["inventory"]["entries"]}
        return entries, dest / RESOURCE_ROOT

    def assert_only_block_changed(self, path, pack):
        self.assertEqual(self.source.read_bytes(), self.original)
        self.assertEqual(_contents(self.source).keys(), _contents(path).keys())
        self.assertEqual(_contents(self.source)["Bundles/Studio.mcpack"], _contents(path)["Bundles/Studio.mcpack"])
        self.assertEqual(self.gameplay.keys(), pack.keys())
        self.assertEqual([p for p in pack if pack[p] != self.gameplay[p]], [MARKED_BLOCK])

    def test_without_legacy_flag_block_and_exact_ingredient_become_emittable(self):
        copy = self.root / "no-tag.mcaddon"
        pack = _variant(self.source, copy)
        baseline, before = self.convert(self.source, "before")
        candidate, after = self.convert(copy, "after")
        self.assert_only_block_changed(copy, pack)
        self.assertEqual(baseline[MARKED]["reason"], "unsupported components: tag:marked")
        self.assertEqual(baseline[RECIPE]["reason"], f"unresolved recipe item: {MARKED}")
        self.assertEqual((candidate[MARKED]["status"], candidate[RECIPE]["status"]), ("planned", "planned"))
        self.assertEqual({k: v for k, v in baseline.items() if k not in {MARKED, RECIPE}},
                         {k: v for k, v in candidate.items() if k not in {MARKED, RECIPE}})
        self.assertFalse((before / "assets/pixelkiln/blockstates/marked.json").exists())
        self.assertTrue((after / "assets/pixelkiln/blockstates/marked.json").is_file())
        self.assertTrue((after / "assets/pixelkiln/items/marked.json").is_file())
        path = "data/pixelkiln/recipe/marked_recipe.json"
        self.assertFalse((before / path).exists())
        self.assertEqual(json.loads((after / path).read_bytes()), {
            "type": "minecraft:crafting_shaped", "pattern": ["M"],
            "key": {"M": MARKED}, "result": {"id": "pixelkiln:tile", "count": 1},
        })

    def test_a_namespaced_legacy_flag_is_not_silently_discarded(self):
        copy = self.root / "namespaced.mcaddon"
        pack = _variant(self.source, copy, NAMESPACED_FLAG)
        self.assert_only_block_changed(copy, pack)
        entries, resources = self.convert(copy, "namespaced")
        self.assertEqual(entries[MARKED]["reason"], f"unsupported components: {NAMESPACED_FLAG}")
        self.assertEqual(entries[RECIPE]["reason"], f"unresolved recipe item: {MARKED}")
        self.assertFalse((resources / "assets/pixelkiln/blockstates/marked.json").exists())
        self.assertFalse((resources / "data/pixelkiln/recipe/marked_recipe.json").exists())
