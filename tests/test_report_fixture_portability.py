"""Verify conservative attribution in the opt-in portability report."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tests.fixtures import build as build_port_fixtures
from tests.structure_fixture import build as build_structure_fixture
from tools.report_fixture_portability import build_report


def _finding(identifier, reason, *, kind="recipe_shaped", uuid="pack"):
    source = f"definitions/{identifier}.json"
    node = {"id": identifier, "key": f"{uuid}/{identifier}", "source": source, "kind": kind,
            "status": "blocked", "pack_uuid": uuid, "emission": "not_planned"}
    row = {"id": identifier, "source": source, "type": kind, "pack_uuid": uuid, "reason": reason,
           "status": "unsupported", "compatibility": "manual"}
    return row, node


def _edge(provider, dependent, **changes):
    return {"prerequisite": provider["key"], "dependent": dependent["key"], "necessity": "required",
            "phase": "implementation", "certainty": "proven",
            "evidence": {"kind": "source_reference", "value": provider["id"], "field": "key.X"},
            **changes}


def _report(pairs, edges=()):
    return build_report({"entries": [x[0] for x in pairs]},
                        {"nodes": [x[1] for x in pairs], "edges": list(edges), "requirements": []},
                        {"held": {}})


def _by_id(report):
    return {finding["id"]: finding for finding in report["findings"]}


class FixturePortabilityTests(unittest.TestCase):
    def cli(self, input_path):
        return subprocess.run([sys.executable, "-B", "-m", "tools.report_fixture_portability", str(input_path)],
                              text=True, encoding="utf-8", capture_output=True, check=False)

    def test_pixel_kiln_counts_unique_converter_findings_and_preserves_proof(self):
        with TemporaryDirectory() as scratch:
            _, pixel = build_port_fixtures(scratch)
            source = pixel.read_bytes()
            command = self.cli(pixel)
            self.assertEqual((command.returncode, command.stderr), (0, ""))
            report = json.loads(command.stdout)
            self.assertEqual(self.cli(pixel).stdout, command.stdout)
            self.assertEqual(pixel.read_bytes(), source)
        self.assertEqual(report["counts"], {"legacy_no_emission_entries": 4, "direct": 2,
                                           "dependent": 2, "unknown": 0})
        self.assertEqual(report["validation"], {"static": "inspected", "generated": "not_run",
                                                "native": "not_run", "parity": "not_verified"})
        rows = _by_id(report)
        self.assertEqual(rows["pixelkiln:marked"]["converter_reason"], "unsupported components: tag:marked")
        self.assertEqual(rows["pixelkiln:bright"]["converter_reason"], "unsupported components: minecraft:glint")
        self.assertEqual(rows["pixelkiln:marked"]["required_requirements"][0]["target"], "tag:marked")
        self.assertIsNone(rows["pixelkiln:bright"]["plan_hold"])
        for desc, upstream, field in (("bright_recipe", "bright", "result"), ("marked_recipe", "marked", "key.M")):
            dependency = rows[f"pixelkiln:{desc}"]["dependency"]
            expected = rows[f"pixelkiln:{upstream}"]["node_key"]
            self.assertEqual(dependency, {"evidence_fields": [field], "prerequisite_node_key": expected,
                                           "referenced_id": f"pixelkiln:{upstream}", "root_node_key": expected})
        self.assertEqual(report["unified_not_planned_without_unique_finding"], 6)

    def test_structure_lab_keeps_actual_negative_reasons(self):
        with TemporaryDirectory() as scratch:
            structure = build_structure_fixture(scratch)
            before = {p.relative_to(structure): p.read_bytes() for p in structure.rglob("*") if p.is_file()}
            command = self.cli(structure)
            self.assertEqual((command.returncode, command.stderr), (0, ""))
            after = {p.relative_to(structure): p.read_bytes() for p in structure.rglob("*") if p.is_file()}
            self.assertEqual(before, after)
            report = json.loads(command.stdout)
        self.assertEqual(report["counts"], {"legacy_no_emission_entries": 2, "direct": 2,
                                           "dependent": 0, "unknown": 0})
        rows = _by_id(report)
        self.assertEqual(rows["structure_lab:malformed"]["converter_reason"], "truncated NBT")
        missing = rows["structure_lab:missing_dependency"]
        self.assertEqual(missing["attribution_basis"], "missing_declaration")
        self.assertEqual(missing["converter_reason"], "block_palette[0]: structure_lab:missing_block: no block definition")
        self.assertEqual(missing["required_requirements"][0]["target"], "structure_lab:missing_block")
        self.assertNotIn("dependency", missing)

    def test_optional_uncertain_validation_and_wrong_id_edges_do_not_prove_arrastre(self):
        root = _finding("probe:root", "unsupported components: minecraft:glint", kind="item")
        target = _finding("probe:recipe", "unresolved recipe item: probe:root")
        for variant in (None, {"necessity": "optional"}, {"phase": "validation"}, {"certainty": "uncertain"},
                        {"evidence": {"kind": "source_reference", "value": "probe:root_suffix"}},
                        {"evidence": {"kind": "atlas_binding", "value": "probe:root"}}):
            with self.subTest(variant=variant):
                edges = [] if variant is None else [_edge(root[1], target[1], **variant)]
                self.assertEqual(_by_id(_report([root, target], edges))["probe:recipe"]["attribution"], "unknown")
        other = _finding("probe:root", "unsupported components: x:y", kind="item", uuid="other")
        edges = [_edge(root[1], target[1]), _edge(other[1], target[1])]
        self.assertEqual(_by_id(_report([root, target, other], edges))["probe:recipe"]["attribution"], "unknown")
        other[1]["emission"] = "planned"  # An apparent alternative must not be ignored.
        self.assertEqual(_by_id(_report([root, target, other], edges))["probe:recipe"]["attribution"], "unknown")

    def test_duplicate_join_keys_do_not_create_or_attribute_findings(self):
        a = _finding("probe:root", "unsupported components: minecraft:glint", kind="item")
        b = _finding("probe:recipe", "unresolved recipe item: probe:root")
        duplicate = deepcopy(a[1])
        duplicate["key"] += "/occurrence=2"
        report = _report([a, b, (a[0], duplicate)], [_edge(a[1], b[1])])
        self.assertEqual(report["counts"], {"legacy_no_emission_entries": 3, "direct": 0,
                                           "dependent": 0, "unknown": 3})
        self.assertIsNone(report["findings"][0]["node_key"])
        # Duplicate graph node but only one legacy finding also stays unknown.
        report = build_report({"entries": [a[0], b[0]]},
                              {"nodes": [a[1], b[1], duplicate], "edges": [_edge(a[1], b[1])],
                               "requirements": []}, {"held": {}})
        self.assertEqual(report["counts"]["unknown"], 2)

    def test_connected_chain_and_unrooted_cycle_stay_distinct(self):
        a = _finding("probe:a", "unsupported components: minecraft:glint", kind="item")
        b = _finding("probe:b", "unresolved item: probe:a", kind="item")
        c = _finding("probe:c", "unresolved recipe item: probe:b")
        d = _finding("probe:d", "unresolved item: probe:e")
        e = _finding("probe:e", "unresolved item: probe:d")
        pairs = [a, b, c, d, e]
        edges = [_edge(left[1], right[1]) for left, right in ((a, b), (a, b), (b, c), (d, e), (e, d))]
        report = _report(pairs, edges)
        self.assertEqual(report["counts"], {"legacy_no_emission_entries": 5, "direct": 1,
                                           "dependent": 2, "unknown": 2})
        rows = _by_id(report)
        self.assertEqual(rows["probe:c"]["dependency"]["root_node_key"], a[1]["key"])
        self.assertEqual(rows["probe:c"]["dependency"]["prerequisite_node_key"], b[1]["key"])
        self.assertEqual(rows["probe:b"]["dependency"]["evidence_fields"], ["key.X"])

    def test_invalid_input_does_not_emit_a_success_receipt(self):
        with TemporaryDirectory() as scratch:
            command = self.cli(Path(scratch) / "missing.mcaddon")
        self.assertEqual(command.returncode, 2)
        self.assertEqual(command.stdout, "")
        self.assertTrue(command.stderr)


if __name__ == "__main__":
    unittest.main()
