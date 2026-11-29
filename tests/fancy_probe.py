"""Run the original branchless fancy-trunk variant of Grove Circuit.

From the checkout root (Java 25 in JAVA_HOME, disposable warmed Gradle home):
    python -B -m tests.fancy_probe build "$scratch/input"
    python -B -m bedrock_port convert "$scratch/input" "$scratch/candidate" > "$scratch/conversion.json"
    python -B -m tests.fancy_probe source "$scratch/candidate"
    python -B -m tests.fancy_probe run "$scratch/candidate" "$scratch/evidence" --cache "$cache" --gradle "$gradle"
    python -B -m tests.graph_probe check "$scratch/evidence"

See graph_probe_assets/README.md for the seed, sample and cache preparation.
The test pack uses a native tree with air providers to prepare eligible dirt
before trying the tree. The crown marker is not a functional leaf. The graph
sampler does not compare soil states, so soil preservation is checked only
as an emitted predicate and provider, not as a runtime no-write claim.
"""
import argparse
import json
from pathlib import Path
import shutil
import sys
from zipfile import BadZipFile, ZipFile

from tests import graph_probe


_JAVA_FEATURES = f"{graph_probe._RESOURCES}{graph_probe._WORLDGEN}/feature"
_JAVA_TREE = f"{_JAVA_FEATURES}/fancy_tree.json"
_VARIANT_RESOURCES = (_JAVA_TREE, f"{_JAVA_FEATURES}/prepare_soil.json")


def build(output):
    """Copy the original graph pack, substituting a newly authored Bedrock tree."""
    fixture = graph_probe._ASSETS / "fixture"
    # Copy shared graph assets only; never patch the existing pack or emitted Java.
    shutil.copytree(fixture, output, ignore=shutil.ignore_patterns("tree.json"))
    body = {
        "fancy_trunk": {
            "trunk_block": {"name": "minecraft:bone_block", "states": {"deprecated": 0, "pillar_axis": "y"}},
            "trunk_height": {"base": 8, "variance": 0, "scale": 1},
            "trunk_width": 1, "width_scale": 1, "foliage_altitude_factor": 0.6,
            "branches": {"density": 0, "slope": 0, "min_altitude_factor": 0},
        },
        "fancy_canopy": {"leaf_block": "minecraft:chiseled_tuff_bricks", "radius": 2, "height": 3},
        "base_block": ["minecraft:dirt", "minecraft:moss_block"],
        "may_grow_on": ["minecraft:grass_block", "minecraft:dirt"],
        "may_grow_through": ["minecraft:air"],
        "may_replace": ["minecraft:air"],
    }
    for name, kind, payload in (
        ("tree", "aggregate_feature", {"features": ["grove_circuit:prepare_soil", "grove_circuit:fancy_tree"],
                                       "early_out": "none"}),
        # Dirt is supported as a tree base provider, not as a single-block output.
        ("prepare_soil", "tree_feature", {
            "trunk": {"trunk_block": "minecraft:air", "trunk_height": 1},
            "fancy_canopy": {"leaf_block": "minecraft:air", "radius": 1, "height": 1},
            "base_block": ["minecraft:dirt"], "may_grow_on": ["minecraft:grass_block"],
            "may_replace": ["minecraft:air"],
        }),
        ("fancy_tree", "tree_feature", body),
    ):
        payload = {"description": {"identifier": f"grove_circuit:{name}"}, **payload}
        (output / "features" / f"{name}.json").write_text(
            json.dumps({"format_version": "1.21.80", f"minecraft:{kind}": payload}, indent=2) + "\n",
            encoding="utf-8",
        )


def source(candidate):
    files = graph_probe._source(candidate)
    if any(path not in files for path in _VARIANT_RESOURCES):
        raise ValueError("missing fancy tree or soil setup")
    if json.loads(files[f"{_JAVA_FEATURES}/tree.json"]) != {
        "type": "minecraft:overlay", "features": [
            {"feature": f"grove_circuit:{name}", "placement": []} for name in ("prepare_soil", "fancy_tree")
        ],
    }:
        raise ValueError("unexpected fancy tree or soil setup order")
    document = json.loads(files[_JAVA_TREE])
    try:
        child, = document["features"]
        tree = child["feature"]
        modifier, = child["placement"]
        ground, _ = modifier["predicate"]["predicates"]
        soil = tree.pop("below_trunk_provider")
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("unexpected fancy trunk or crown") from error
    if soil != {"type": "minecraft:rule_based", "rules": []} or ground != {
        "type": "minecraft:matching_blocks", "blocks": ["minecraft:dirt"], "offset": [0, -1, 0],
    }:
        raise ValueError("unexpected no-write soil provider or soil intersection")
    if document != {"type": "minecraft:sequence", "features": [{
        "feature": {
            "type": "minecraft:tree",
            "trunk_provider": {"id": "minecraft:bone_block", "properties": {"axis": "y"}},
            "foliage_provider": {"id": "minecraft:chiseled_tuff_bricks"},
            "trunk_placer": {"type": "minecraft:straight_trunk_placer", "base_height": 8,
                             "height_rand_a": 0, "height_rand_b": 0},
            "foliage_placer": {"type": "minecraft:fancy_foliage_placer", "height": 3, "radius": 2, "offset": 0},
            "minimum_size": {"type": "minecraft:two_layers_feature_size", "upper_size": 0},
            "decorators": [], "ignore_vines": False,
        },
        "placement": [{"type": "minecraft:block_predicate_filter", "predicate": {"type": "minecraft:all_of",
                       "predicates": [ground, {"type": "minecraft:volume_match", "min": [-3, 0, -3], "max": [3, 9, 3],
                                       "match": {"type": "minecraft:matching_blocks", "blocks": ["minecraft:air"]}}]}}],
    }]}:
        raise ValueError("unexpected fancy trunk or crown")
    return files


def main():
    description, _, instructions = __doc__.partition("\n\n")
    parser = argparse.ArgumentParser(description=description, epilog=instructions,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("build", help="write the branchless Bedrock variant").add_argument("output", type=Path)
    modes.add_parser("source", help="check the conversion without Gradle").add_argument("candidate", type=Path)
    run = modes.add_parser("run", help="sample fresh worlds from the conversion and matched control")
    run.add_argument("candidate", type=Path)
    run.add_argument("output", type=Path)
    run.add_argument("--cache", type=Path, required=True, help="prewarmed disposable Gradle user home")
    run.add_argument("--gradle", default="gradle", help="Gradle 9.8.2 executable")
    args = parser.parse_args()
    try:
        if args.mode == "build":
            build(args.output.resolve())
        else:
            candidate = args.candidate.resolve()
            files = source(candidate)
            print("fancy probe: source contract verified", flush=True)
            if args.mode == "run":
                output = args.output.resolve()
                graph_probe.run(candidate, output, args.gradle, args.cache.resolve())
                for label in ("candidate", "control"):
                    with ZipFile(output / label / "build/libs/bedrock-port-generated-1.0.0.jar") as jar:
                        for path in _VARIANT_RESOURCES:
                            name = path.removeprefix(graph_probe._RESOURCES)
                            if jar.namelist().count(name) != 1 or jar.read(name) != files[path]:
                                raise ValueError(f"{label}: altered or missing JAR resource {name}")
    except (OSError, ValueError, BadZipFile) as error:
        sys.exit(f"fancy probe: {error}")


if __name__ == "__main__":
    main()
