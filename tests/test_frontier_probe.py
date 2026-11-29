"""Public source/run evidence contracts for the original Frontier Survey probe."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


PREFIX = "frontier probe: "
DIMS = {"minecraft:overworld": "multi_noise", "frontier_test:included": "fixed",
        "frontier_test:excluded": "fixed"}
BIOMES = {"frontier_test:included": "frontier_survey:saltflat", "frontier_test:excluded": "frontier_survey:drybank"}
RULES = ["frontier_survey:emerald_rule", "frontier_survey:tuff_rule"]


def cli(*args):
    p = subprocess.run([sys.executable, "-B", "-m", "tests.frontier_probe", *map(str, args)],
                       capture_output=True, text=True, timeout=30)
    return p.returncode, p.stdout, p.stderr


def report(active):
    chunks = [dict(dimension=dim, source=source, x=x, z=z, full=True, terrain="0" * 64,
                   biomes=[BIOMES.get(dim, "minecraft:plains")], emerald=0, tuff=0, structures=[])
              for dim, source in DIMS.items() for x in (-16, -15) for z in (32, 33)]
    if active:
        for i in (0, 1):
            # State sampling order: X, then Y, then Z. West rotates a 2x2x3
            # template into this 3x2x2 footprint (including omitted cells).
            chunks[i]["structures"] = [dict(corner=[-252, 70, (32 + i) * 16 + 4],
                cells=["stone", "carved_pumpkin[facing=west]", "air", "air", "stone", "stone", "air", "air",
                       "crying_obsidian", "stone", "bone_block[axis=z]", "air"], support=[True] * 6)]
        for chunk in chunks[4:8]:
            chunk.update(emerald=2, tuff=3)
    return dict(version="26.3", noise="minecraft:overworld", seed=62231, min_y=-64, max_y=319,
                attached={"frontier_survey:saltflat": RULES if active else [], "frontier_survey:drybank": []}, chunks=chunks)


class FrontierProbeTests(unittest.TestCase):
    def test_build_original_fixture_and_reject_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "pack"
            self.assertEqual(cli("build", root), (0, "", ""))
            files = {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}
            self.assertEqual(set(files), {"manifest.json", "biomes/drybank.json", "biomes/saltflat.json",
                "features/emerald.json", "features/tuff.json", "features/sundial.json",
                "feature_rules/emerald_rule.json", "feature_rules/tuff_rule.json", "feature_rules/sundial_rule.json",
                "structures/frontier_survey/sundial.mcstructure"})
            self.assertEqual(files["structures/frontier_survey/sundial.mcstructure"][:3], b"\x0a\x00\x00")
            self.assertEqual(cli("build", root), (1, "", PREFIX + "Bedrock pack already exists\n"))
            self.assertEqual({p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}, files)

    def test_source_inspects_actual_converter_output_and_rejects_changed_selector(self):
        with tempfile.TemporaryDirectory() as directory:
            pack, project = (Path(directory) / name for name in ("source", "project"))
            self.assertEqual(cli("build", pack), (0, "", ""))
            converted = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", "convert", str(pack), str(project)],
                                       capture_output=True, text=True, timeout=30)
            self.assertEqual((converted.returncode, converted.stderr), (0, ""))
            self.assertEqual(json.loads(converted.stdout)["counts"], {"planned": 9, "emitted": 9, "unsupported": 0})
            self.assertEqual(cli("source", project), (0, PREFIX + "source contract verified\n", ""))
            modifier, = (p for p in project.rglob("emerald_rule.json") if p.parent.name == "biome_modifier")
            template, = project.rglob("sundial.json")
            for path, fields, error in (
                (modifier, {"biomes": ["frontier_survey:saltflat", "frontier_survey:drybank"]},
                 "unexpected exact custom attachment: frontier_survey:emerald_rule"),
                (template, {"rotation": "none"}, "unexpected sundial template configuration"),
            ):
                with self.subTest(error=error):
                    original = path.read_bytes()
                    path.write_text(json.dumps(json.loads(original) | fields), encoding="utf-8")
                    snapshot = {p: p.read_bytes() for p in project.rglob("*") if p.is_file()}
                    self.assertEqual(cli("source", project), (1, "", PREFIX + error + "\n"))
                    self.assertEqual({p: p.read_bytes() for p in project.rglob("*") if p.is_file()}, snapshot)
                    path.write_bytes(original)

    def test_check_requires_registry_scope_geometry_and_matched_fresh_chunks(self):
        def case(label, expected, mutate):
            with self.subTest(label=label):
                evidence = copy.deepcopy([report(True), report(False)])
                mutate(*evidence)
                with tempfile.TemporaryDirectory() as directory:
                    root = Path(directory)
                    snapshot = {root / f"{name}.json": json.dumps(data).encode() for name, data in
                                zip(("candidate", "control"), evidence)}
                    for p, data in snapshot.items():
                        p.write_bytes(data)
                    self.assertEqual(cli("check", root), expected)
                    self.assertEqual({p: p.read_bytes() for p in root.iterdir()}, snapshot)

        def invalid(label, message, mutate):
            case(label, (1, "", PREFIX + message + "\n"), mutate)

        case("valid", (0, PREFIX + "12 FULL chunks per run; included emerald=8 tuff=12; "
                          "excluded and control markers=0; grounded west-facing sundials=2\n", ""), lambda c, k: None)
        invalid("missing dynamic biome", "unexpected registry attachments", lambda c, k: c["attached"].pop("frontier_survey:drybank"))
        invalid("not both exact rules", "unexpected registry attachments", lambda c, k: c["attached"]["frontier_survey:saltflat"].pop())
        invalid("wrong biome source", "invalid FULL chunk sample", lambda c, k: c["chunks"][4].update(source="multi_noise"))
        invalid("wrong fixed biome", "invalid FULL chunk sample", lambda c, k: c["chunks"][4].update(biomes=["minecraft:plains"]))
        invalid("partial chunk", "invalid FULL chunk sample", lambda c, k: c["chunks"][0].update(full=False))
        invalid("outside region", "invalid FULL chunk sample", lambda c, k: c["chunks"][0].update(x=0))
        invalid("mismatched noise", "candidate/control base terrain or biomes differ", lambda c, k: k["chunks"][0].update(terrain="1" * 64))
        invalid("excluded leak", "custom marker outside included biome", lambda c, k: c["chunks"][8].update(emerald=1))
        invalid("default leak", "custom marker outside included biome", lambda c, k: c["chunks"][0].update(tuff=1))
        invalid("incomplete decoration", "both custom markers must occur", lambda c, k: [p.update(emerald=0) for p in c["chunks"]])
        invalid("active control", "control contains markers", lambda c, k: k["chunks"][4].update(emerald=1))
        invalid("ambient template", "control contains markers", lambda c, k: k["chunks"][0].update(structures=c["chunks"][0]["structures"]))
        invalid("one placement", "need multiple natural sundials", lambda c, k: c["chunks"][1].update(structures=[]))
        invalid("unrotated state", "invalid sundial footprint", lambda c, k: c["chunks"][0]["structures"][0]["cells"].__setitem__(10, "bone_block[axis=x]"))
        invalid("wrong offset", "invalid sundial footprint", lambda c, k: c["chunks"][0]["structures"][0]["cells"].reverse())
        invalid("unsupported column", "invalid sundial footprint", lambda c, k: c["chunks"][0]["structures"][0]["support"].__setitem__(5, False))
        invalid("template in fixed dimension", "invalid sundial footprint", lambda c, k: c["chunks"][4].update(structures=c["chunks"][0]["structures"]))
