"""Public CLI contracts for Grove Circuit conversion and native evidence."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


_ASSETS = Path(__file__).with_name("graph_probe_assets")
_MARKERS = ("stem", "leaf", "anchor", "choice_a", "choice_b", "fallthrough")


def cli(*args):
    result = subprocess.run([sys.executable, "-B", "-m", *args], capture_output=True, text=True)
    return result.returncode, result.stdout, result.stderr


def report(candidate):
    chunks = [dict(x=x, z=z, full=True, terrain="a" * 64,
                   markers={name: [] for name in _MARKERS})
              for x in (-16, -15) for z in (32, 33)]
    if candidate:
        chunks[0]["markers"] = dict(
            stem=[[-248, y, 520] for y in range(70, 78)],
            leaf=[[-249, 77, 520], [-247, 77, 520]],
            anchor=[[-248, 83, 520], [-242, 83, 520]],
            choice_a=[[-248, 84, 520]], choice_b=[[-242, 84, 520]], fallthrough=[])
    return dict(version="26.3", dimension="minecraft:overworld", noise="minecraft:overworld",
                seed=62231, min_y=-64, max_y=319, chunks=chunks)


class GraphProbeTests(unittest.TestCase):
    def test_check_requires_matched_chunks_and_independent_tree_and_graph_evidence(self):
        def set_field(pair, label, key, value):
            pair[label]["chunks"][0][key] = value

        def markers(pair, label=0):
            return pair[label]["chunks"][0]["markers"]

        cases = (
            ("matched natural sample", lambda p: None, None),
            ("wrong seed", lambda p: p[1].update(seed=62232), "control.json: unexpected seed"),
            ("wrong noise", lambda p: p[0].update(noise="minecraft:large_biomes"),
             "candidate.json: unexpected noise"),
            ("terrain differs", lambda p: set_field(p, 1, "terrain", "b" * 64),
             "candidate/control base terrain differs"),
            ("partial chunk", lambda p: set_field(p, 0, "full", False), "candidate.json: invalid full chunk sample"),
            ("duplicate chunk", lambda p: set_field(p, 1, "z", 33), "control.json: invalid full chunk sample"),
            ("ambient marker", lambda p: markers(p, 1)["leaf"].append([-249, 77, 520]),
             "control contains leaf"),
            ("duplicate observation", lambda p: markers(p)["leaf"].append([-249, 77, 520]),
             "candidate.json: invalid marker position"),
            ("substituted coordinates", lambda p: markers(p)["leaf"].append([-250, 77, 511]),
             "candidate.json: invalid marker position"),
            ("broken trunk", lambda p: markers(p)["stem"].pop(4), "no eight-block trunk with nearby crown"),
            ("unrelated foliage", lambda p: markers(p)["leaf"].__setitem__(1, [-241, 77, 520]),
             "no eight-block trunk with nearby crown"),
            ("missing weighted branch", lambda p: markers(p)["choice_b"].clear(), "candidate has no choice_b"),
            ("unrelated scatter", lambda p: markers(p)["choice_b"][0].__setitem__(1, 85),
             "choice marker is not one block above an anchor"),
            ("anchor at wrong tree offset", lambda p: (markers(p)["anchor"][0].__setitem__(1, 82),
                                                      markers(p)["choice_a"][0].__setitem__(1, 83)),
             "no tree with a graph marker pair at its origin"),
            ("aggregate ran past success", lambda p: markers(p)["fallthrough"].append([-242, 84, 521]),
             "candidate contains early-out fallthrough"),
        )
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            for name, modify, message in cases:
                with self.subTest(name=name):
                    pair = copy.deepcopy([report(True), report(False)])
                    modify(pair)
                    snapshots = {output / f"{label}.json": json.dumps(sample).encode()
                                 for label, sample in zip(("candidate", "control"), pair)}
                    for path, data in snapshots.items():
                        path.write_bytes(data)
                    expected = (0, "graph probe: 4 chunks per world; stem=8; leaf=2; anchor=2; choice_a=1; "
                                   "choice_b=1; fallthrough=0; linked trees=1; controls=0\n", "")
                    if message:
                        expected = (1, "", f"graph probe: {message}\n")
                    self.assertEqual(cli("tests.graph_probe", "check", directory), expected)
                    self.assertEqual({p: p.read_bytes() for p in snapshots}, snapshots)
                    self.assertEqual(set(output.iterdir()), set(snapshots))

    def test_original_fixture_converts_and_satisfies_probe_source_contract(self):
        with tempfile.TemporaryDirectory() as directory:
            candidate = Path(directory) / "candidate"
            code, stdout, stderr = cli("bedrock_port", "convert", str(_ASSETS / "fixture"), str(candidate))
            self.assertEqual((code, stderr), (0, ""))
            conversion = json.loads(stdout)
            self.assertEqual(conversion["counts"], {"planned": 13, "emitted": 13, "unsupported": 0})
            self.assertIn({"type": "feature_rule", "id": "grove_circuit:circuit_rule"},
                          [{key: entry[key] for key in ("type", "id")} for entry in conversion["emitted"]])
            self.assertEqual(cli("tests.graph_probe", "source", str(candidate)),
                             (0, "graph probe: source contract verified\n", ""))
            initializer = candidate / "src/generated/main/java/bedrockport/generated/GeneratedMod.java"
            original = initializer.read_bytes()
            modified = original.replace(b'grove_circuit:circuit_rule', b'grove_circuit:wrong_rule')
            self.assertNotEqual(modified, original)
            initializer.write_bytes(modified)
            self.assertEqual(cli("tests.graph_probe", "source", str(candidate)),
                             (1, "", "graph probe: expected exactly one Grove Circuit biome attachment\n"))
            self.assertEqual(initializer.read_bytes(), modified)
