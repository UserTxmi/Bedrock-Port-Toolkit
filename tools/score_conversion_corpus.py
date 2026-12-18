"""Measure ordinary convert on a fixed collection of original repository fixtures.

Run python -B -m tools.score_conversion_corpus from a trusted checkout. No Gradle,
Minecraft, network, plugins or add-on scripts are run. See score_conversion_corpus.md.
"""
import argparse
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from tests.behavior_probe import build as build_hinge
from tests.fixtures import build as build_basics
from tools.compare_versions import _report_entries


ROOT = Path(__file__).resolve().parents[1]
RESOURCES = Path("src/generated/main/resources")


@dataclass(frozen=True)
class Target:
    # Path in convert's inventory namespace. Corpus paths are known independently.
    source: str
    artifact: str | None = None
    field: tuple = ()
    value: object = None


BP = "Bundles/Gameplay.mcpack!"
TARGETS = {
    "clay_lab": (
        Target("Logic/blocks/tile.json", "assets/claylab/blockstates/tile.json",
               ("variants", "", "model"), "claylab:block/tile"),
        Target("Logic/recipes/tile.json", "data/claylab/recipe/tile_recipe.json",
               ("result", "id"), "claylab:tile"),
    ),
    "pixel_kiln": (
        Target(BP + "recipes/bright.json", "data/pixelkiln/recipe/bright_recipe.json",
               ("ingredients",), ["pixelkiln:chip"]),
        Target(BP + "blocks/marked.json", "assets/pixelkiln/blockstates/marked.json",
               ("variants", "", "model"), "pixelkiln:block/marked"),
        Target(BP + "recipes/marked.json", "data/pixelkiln/recipe/marked_recipe.json",
               ("result", "id"), "pixelkiln:tile"),
    ),
    "grove_circuit": (
        Target("feature_rules/circuit_rule.json", "data/grove_circuit/worldgen/placed_feature/circuit_rule.json",
               ("feature",), "grove_circuit:circuit"),
        Target("features/anchor.json", "data/grove_circuit/worldgen/feature/anchor.json",
               ("features", 0, "feature", "targets", 0, "state", "properties", "facing"), "north"),
    ),
    "dune_survey": (
        Target("features/emerald_vein.json", "data/dune_survey/worldgen/feature/emerald_vein.json",
               ("type",), "minecraft:ore"),
    ),
    # No artifact witness for these paths: an item model, scaffold or Java source
    # by itself must never be counted as a working callback, mob, or geometry.
    "hinge": (Target("bp/entities/hinge.json"), Target("rp/entity/hinge.entity.json")),
    "moon_biscuit": (Target("items/moon_biscuit.json"), Target("scripts/consumption.js")),
    "star_cracker": (Target("scripts/main.js"),),
    "model_plate": (Target("models/blocks/plate.json"),),
}


def fingerprint(path):
    """Hash relative filenames and bytes without incorporating scratch paths."""
    if path.is_file():
        return sha256(path.read_bytes()).hexdigest()
    files = [(p.relative_to(path).as_posix(), sha256(p.read_bytes()).hexdigest())
             for p in sorted(path.rglob("*")) if p.is_file()]
    return sha256(json.dumps(files, separators=(",", ":")).encode()).hexdigest()


def witness(output, target):
    if target.artifact is None:
        return "not_instrumented"
    path = output / RESOURCES / target.artifact
    if not path.is_file():
        return "missing"
    try:
        value = json.loads(path.read_bytes())
        for key in target.field:
            value = value[key]
    except (KeyError, IndexError, TypeError, UnicodeError, ValueError):
        return "mismatch"
    return "matched" if type(value) is type(target.value) and value == target.value else "mismatch"


def grade(report, output, targets):
    # Reuse the comparator's report contract, including agreement between the
    # plan and emitted records. Do not manufacture a second definition of emission.
    entries = _report_entries(report)
    categories = Counter(cat for cat, _ in entries.values())
    observed = []
    for target in targets:
        hits = [v for (_, name), v in entries.items() if name == target.source]
        if len(hits) > 1:
            raise ValueError(f"ambiguous authored source: {target.source}")
        cat, emitted = hits[0] if hits else (None, False)
        status = witness(output, target)
        observed.append({"source": target.source, "inventory_detected": bool(hits),
                         "compatibility": cat, "reported_emitted": emitted,
                         "field_witness": status, "witness_counted": emitted and status == "matched"})
    return {"inventory_entries": len(entries), "compatibility": dict(sorted(categories.items())),
            "reported_emitted": sum(emitted for _, emitted in entries.values()),
            "named_targets": observed}


def corpus(scratch):
    clay, kiln = build_basics(scratch)
    hinge = scratch / "hinge"
    build_hinge(hinge)
    tests = ROOT / "tests"
    return {"clay_lab": clay, "pixel_kiln": kiln, "hinge": hinge,
            "grove_circuit": tests / "graph_probe_assets/fixture",
            "dune_survey": tests / "worldgen_extra_assets/fixture",
            "moon_biscuit": tests / "callback_probe_assets/fixture",
            "star_cracker": tests / "mechanic_probe_assets/fixture",
            "model_plate": tests / "family_benchmark_assets/visual"}


def score():
    rows = {}
    with TemporaryDirectory(prefix="bpt-score-") as directory:
        scratch = Path(directory).resolve()
        sources = corpus(scratch)
        if sources.keys() != TARGETS.keys():
            raise ValueError("corpus and target membership disagree")
        for name, source in sorted(sources.items()):
            output = scratch / f"out-{name}"
            run = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", "convert",
                                  str(source), str(output)], cwd=ROOT, capture_output=True)
            if run.returncode:
                raise ValueError(f"ordinary convert failed: {name} (exit {run.returncode})")
            rows[name] = {**grade(json.loads(run.stdout), output, TARGETS[name]),
                          "input_sha256": fingerprint(source)}
    all_targets = [t for r in rows.values() for t in r["named_targets"]]
    return {"schema": 1, "scope": "authored fixtures; ordinary convert only",
            "converter_package_sha256": python_digest(ROOT / "bedrock_port"),
            "validation_this_run": {"fabric_build": "not_run", "java_gameplay": "not_run",
                                    "bedrock_parity": "not_tested"},
            "fixtures": rows, "totals": {
                "fixtures": len(rows), "inventory_entries": sum(r["inventory_entries"] for r in rows.values()),
                "reported_emitted": sum(r["reported_emitted"] for r in rows.values()),
                "named_targets": len(all_targets),
                "named_detected": sum(t["inventory_detected"] for t in all_targets),
                "named_instrumented": sum(t["field_witness"] != "not_instrumented" for t in all_targets),
                "named_field_witnesses": sum(t["witness_counted"] for t in all_targets)}}


def python_digest(package):
    names = [(p.relative_to(package).as_posix(), sha256(p.read_bytes()).hexdigest())
             for p in sorted(package.rglob("*.py"))]
    return sha256(json.dumps(names, separators=(",", ":")).encode()).hexdigest()


if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()
    try:
        print(json.dumps(score(), indent=2, sort_keys=True))
    except (ValueError, OSError) as exc:
        sys.exit(f"score_conversion_corpus: {exc}")
