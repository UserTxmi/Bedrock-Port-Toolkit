"""Generate the original Ore Lab Bedrock fixture and prepare its probe control.

Run from the checkout root, using fresh output paths (and stop on any failure):

    python -B -m tests.world_fixture build output/ore-input
    python -B -m bedrock_port convert output/ore-input/ore-lab output/ore-candidate
    python -B -m tests.world_fixture prepare output/ore-candidate output/ore-control
    python -B -m tests.worldgen_probe run output/ore-candidate output/ore-control output/ore-evidence --cache DISPOSABLE_GRADLE_HOME --gradle GRADLE_EXECUTABLE
    python -B -m tests.worldgen_probe check output/ore-evidence

Set JAVA_HOME to Java 25. Replace GRADLE_EXECUTABLE with the Gradle 9.8.2
executable (gradle.bat on Windows) and DISPOSABLE_GRADLE_HOME with a prewarmed,
separate Gradle home as described in worldgen_probe_assets/README.md.

Use the converter's fresh, unchanged output as the candidate. Retain its
conversion report as emission evidence: expect both ore_lab:emerald_vein and
ore_lab:emerald_rule. Prepare requires both native registry files and copies
the project files consumed by the probe, removing exactly the Ore Lab Fabric
biome attachment from the control only. The converter ownership ledger is
not a probe input; do not regenerate into the control. Nothing places blocks
or features directly. A hand-authored Java project can smoke-test the probe,
but is not evidence that the Bedrock converter emits or integrates worldgen.

The rule makes eight attempts per eligible chunk, with origins at Y=-30..-18
and vein size eight. The probe samples emerald blocks at Y=-32..-16 in normal
Overworld chunks x=32..35, z=32..35, seed 62231. Retain both logs for Java
build/load evidence and both JSON reports for natural generation evidence:
expect at least one marker in the candidate and zero in the control. This
sample does not prove exact positions, distribution parity, or other families.
"""
import argparse
import json
from pathlib import Path
import re
import stat
import sys

from bedrock_port.ownership import GENERATED
from bedrock_port.reader import _linked


_INITIALIZER = f"{GENERATED}/java/bedrockport/generated/GeneratedMod.java"
_WORLDGEN = f"{GENERATED}/resources/data/ore_lab/worldgen"
_REQUIRED = ("build.gradle", "settings.gradle", _INITIALIZER,
             f"{_WORLDGEN}/feature/emerald_vein.json", f"{_WORLDGEN}/placed_feature/emerald_rule.json")
_ADD_FEATURE = re.compile(rb"\bBiomeModifications\.addFeature\s*\(")
_ATTACHMENT = (
    b'BiomeModifications.addFeature(BiomeSelectors.foundInOverworld().and('
    b'BiomeSelectors.tag(TagKey.create(Registries.BIOME, Identifier.parse("minecraft:is_overworld")))), '
    b'GenerationStep.Decoration.UNDERGROUND_ORES, '
    b'ResourceKey.create(Registries.PLACED_FEATURE, Identifier.parse("ore_lab:emerald_rule")));'
)


def build(output):
    pack = output / "ore-lab"
    if pack.exists() or pack.is_symlink():
        raise ValueError("Bedrock pack already exists")
    manifest = {
        "format_version": 2,
        "header": {"name": "Ore Lab", "description": "Original Bedrock ore conversion fixture",
                   "uuid": "30ea8aea-11fb-4bc3-8b73-06ffdbfa1140", "version": [1, 0, 0],
                   "min_engine_version": [1, 21, 80]},
        "modules": [{"type": "data", "uuid": "f72ba7a3-b2fb-4a3d-976f-56618a4e0796", "version": [1, 0, 0]}],
    }
    feature = {"format_version": "1.13.0", "minecraft:ore_feature": {
        "description": {"identifier": "ore_lab:emerald_vein"}, "count": 8,
        "replace_rules": [{"places_block": "minecraft:emerald_block",
                           "may_replace": ["minecraft:stone", "minecraft:deepslate"]}],
    }}
    rule = {"format_version": "1.21.60", "minecraft:feature_rules": {
        "description": {"identifier": "ore_lab:emerald_rule", "places_feature": "ore_lab:emerald_vein"},
        "conditions": {"placement_pass": "underground_pass",
                       "minecraft:biome_filter": {"test": "has_biome_tag", "value": "overworld"}},
        "distribution": {"iterations": 8, "coordinate_eval_order": "xzy",
                         "x": {"distribution": "uniform", "extent": [0, 15]},
                         "y": {"distribution": "uniform", "extent": [-30, -18]},
                         "z": {"distribution": "uniform", "extent": [0, 15]}},
    }}
    pack.mkdir(parents=True)
    for name, data in (("manifest.json", manifest), ("features/emerald_vein.json", feature),
                       ("feature_rules/emerald_rule.json", rule)):
        path = pack / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes((json.dumps(data, indent=2) + "\n").encode("utf-8"))


def _probe_files(project):
    """Snapshot the Gradle scripts and source tree that the probe consumes."""
    files = {}

    def collect(path, *, directory=False):
        relative = path.relative_to(project).as_posix()
        try:
            info = path.lstat()
        except FileNotFoundError as error:
            raise ValueError(f"missing converter output: {relative}") from error
        if _linked(info):
            raise ValueError(f"unsafe probe project path: {relative}")
        if stat.S_ISDIR(info.st_mode) and (directory or relative.startswith("src/")):
            for child in path.iterdir():
                collect(child)
        elif stat.S_ISREG(info.st_mode) and not directory:
            files[relative] = path.read_bytes()
        else:
            raise ValueError(f"unsafe probe project path: {relative}")

    for name in ("build.gradle", "settings.gradle", "src"):
        collect(project / name, directory=name == "src")
    return files


def prepare(candidate, control):
    if control.exists() or control.is_symlink():
        raise ValueError("control directory already exists")
    candidate, control = candidate.resolve(), control.resolve()
    if candidate.is_relative_to(control) or control.is_relative_to(candidate):
        raise ValueError("candidate and control must be separate directory trees")
    expected = _probe_files(candidate)
    for name in _REQUIRED:
        if name not in expected:
            raise ValueError(f"missing converter output: {name}")
    source = expected[_INITIALIZER]
    if [line.strip() for line in source.splitlines() if _ADD_FEATURE.search(line)] != [_ATTACHMENT]:
        raise ValueError("expected exactly one generated Ore Lab biome attachment")
    # Remove only the statement, preserving all surrounding bytes (including line endings).
    expected[_INITIALIZER] = source.replace(_ATTACHMENT, b"", 1)

    control.mkdir(parents=True)
    for name, data in expected.items():
        path = control / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(data)
    if _probe_files(control) != expected:
        raise ValueError("control differs from the candidate beyond the Ore Lab biome attachment")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0], epilog=__doc__.split("\n\n", 1)[1],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    modes = parser.add_subparsers(dest="mode", required=True)
    build_mode = modes.add_parser("build", help="write the original Bedrock behavior pack")
    build_mode.add_argument("output", type=Path, help="parent directory for the new ore-lab pack")
    prepare_mode = modes.add_parser("prepare", help="copy a matched control from actual converter output")
    prepare_mode.add_argument("candidate", type=Path, help="fresh, unchanged Ore Lab converter output")
    prepare_mode.add_argument("control", type=Path, help="new directory for the control project")
    args = parser.parse_args()
    try:
        if args.mode == "build":
            build(args.output)
        else:
            prepare(args.candidate, args.control)
    except (OSError, ValueError) as error:
        sys.exit(f"world fixture: {error}")


if __name__ == "__main__":
    main()
