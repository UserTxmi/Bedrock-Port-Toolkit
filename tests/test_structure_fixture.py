import io
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from uuid import UUID


def read_structure(data):
    """Read the fixture's NBT tags independently of the writer and product codec."""
    stream = io.BytesIO(data)

    def number(fmt):
        return struct.unpack("<" + fmt, stream.read(struct.calcsize("<" + fmt)))[0]

    def string():
        return stream.read(number("H")).decode("utf-8")

    def payload(tag):
        if tag == 1:
            return ("byte", number("b"))
        if tag == 3:
            return number("i")
        if tag == 8:
            return string()
        if tag == 9:
            element = number("B")
            return [payload(element) for _ in range(number("i"))]
        if tag == 10:
            fields = {}
            while child := number("B"):
                name = string()
                fields[name] = payload(child)
            return fields
        raise ValueError(f"unexpected NBT tag {tag}")

    if (number("B"), string()) != (10, ""):
        raise ValueError("expected an unnamed root compound")
    result = payload(10)
    if stream.read(1):
        raise ValueError("unexpected data after root compound")
    return result


class StructureFixtureTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)

    def cli(self, module, *args):
        return subprocess.run([sys.executable, "-B", "-m", module, *map(str, args)],
                              text=True, encoding="utf-8", capture_output=True)

    def build(self, parent):
        result = self.cli("tests.structure_fixture", parent)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
        self.assertEqual(sorted(path.name for path in parent.iterdir()), ["structure-lab"])
        return parent / "structure-lab"

    def snapshot(self, root):
        return {path.relative_to(root).as_posix(): path.read_bytes()
                for path in root.rglob("*") if path.is_file()}

    def test_cli_builds_the_same_pack_at_independent_destinations(self):
        first = self.build(self.root / "first")
        files = self.snapshot(first)
        self.assertEqual(files, self.snapshot(self.build(self.root / "second")))
        self.assertEqual(set(files), {
            "manifest.json",
            "structures/structure_lab/axis_sample.mcstructure",
            "structures/structure_lab/nested/stone_sample.mcstructure",
            "structures/structure_lab/missing_dependency.mcstructure",
            "structures/structure_lab/malformed.mcstructure",
        })
        manifest = json.loads(files["manifest.json"])
        self.assertEqual(manifest["format_version"], 2)
        self.assertEqual(manifest["header"]["name"], "Structure Lab")
        self.assertEqual(manifest["header"]["version"], [1, 0, 0])
        self.assertEqual(manifest["header"]["min_engine_version"], [1, 21, 80])
        module, = manifest["modules"]
        self.assertEqual((module["type"], module["version"]), ("data", [1, 0, 0]))
        self.assertNotEqual(UUID(manifest["header"]["uuid"]), UUID(module["uuid"]))

        for args in ((), (first.parent, "extra")):
            with self.subTest(args=args):
                rejected = self.cli("tests.structure_fixture", *args)
                self.assertEqual((rejected.returncode, rejected.stdout, rejected.stderr),
                                 (1, "", "usage: python -m tests.structure_fixture OUTPUT\n"))
                self.assertEqual(self.snapshot(first), files)

    def test_structure_bytes_match_the_authored_source(self):
        structures = self.build(self.root / "fixture") / "structures/structure_lab"

        def expected(size, indices, palette):
            return {"format_version": 1, "size": size, "structure_world_origin": [0, 0, 0],
                    "structure": {"block_indices": [indices, [-1] * len(indices)], "entities": [],
                                  "palette": {"default": {"block_palette": palette,
                                                          "block_position_data": {}}}}}

        stone = {"name": "minecraft:stone", "states": {}, "version": 18168865}
        air = {"name": "minecraft:air", "states": {}, "version": 18168865}
        bone = {"name": "minecraft:bone_block", "states": {"deprecated": ("byte", 0), "pillar_axis": "x"},
                "version": 18168865}
        missing = {"name": "structure_lab:missing_block", "states": {}, "version": 18168865}
        for path, oracle in {
            "axis_sample": expected([3, 2, 4], [
                 0,  1, -1, -1,   -1, -1, -1, -1,
                -1, -1, -1,  0,   -1, -1, -1, -1,
                -1, -1, -1, -1,   -1,  2, -1, -1,
            ], [stone, air, bone]),
            "nested/stone_sample": expected([1, 1, 2], [-1, 0], [stone]),
            "missing_dependency": expected([1, 1, 1], [0], [missing]),
        }.items():
            with self.subTest(path=path):
                self.assertEqual(read_structure((structures / f"{path}.mcstructure").read_bytes()), oracle)
        self.assertFalse((structures.parent.parent / "blocks").exists())
        self.assertEqual((structures / "malformed.mcstructure").read_bytes(), b"\x0a\x00\x00\x03")

    def test_pack_can_be_inspected_and_converted_without_crashing(self):
        source = self.build(self.root / "fixture")
        before = self.snapshot(source)
        destination = self.root / "java"
        reports = {}
        for command, args in (("inspect", (source,)), ("convert", (source, destination))):
            with self.subTest(command=command):
                result = self.cli("bedrock_port", command, *args)
                self.assertEqual((result.returncode, result.stderr), (0, ""))
                report = json.loads(result.stdout)
                self.assertEqual(result.stdout, json.dumps(report, indent=2, sort_keys=True) + "\n")
                reports[command] = report
        self.assertEqual(reports.get("convert", {}).get("inventory"), reports.get("inspect"))
        self.assertTrue((destination / "build.gradle").is_file())
        self.assertEqual(self.snapshot(source), before)
