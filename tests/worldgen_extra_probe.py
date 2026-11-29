"""Run or check the Dune Survey oracle; see tests/worldgen_extra_assets/README.md."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import sys
from zipfile import ZipFile

from tests.world_fixture import _ADD_FEATURE, _INITIALIZER, _probe_files
from tests.worldgen_probe import _ASSETS as _ORE_ASSETS, _gradle
from tools.verify_build import verify_jar


_ASSETS = Path(__file__).with_name("worldgen_extra_assets").resolve()
_SAMPLE = dict(version="26.3", dimension="minecraft:overworld", noise="minecraft:overworld",
               seed=62231, min_y=-64, max_y=319)
# Recheck the sites selected by the native biome-only search at seed 62231.
_SITES = {"minecraft:desert": (88, -200), "minecraft:plains": (-16, 32)}
_COORDS = {(x, z): biome for biome, (x0, z0) in _SITES.items()
           for x in (x0, x0 + 1) for z in (z0, z0 + 1)}
_WORLDGEN = tuple(f"data/dune_survey/worldgen/{kind}/{name}.json" for kind, name in (
    ("feature", "surface_beacon"), ("feature", "emerald_vein"),
    ("placed_feature", "beacon_rule"), ("placed_feature", "emerald_rule"),
))
_BEACON = (
    b'BiomeModifications.addFeature(BiomeSelectors.foundInOverworld().and('
    b'BiomeSelectors.includeByKey(ResourceKey.create(Registries.BIOME, Identifier.parse("minecraft:desert")))), '
    b'GenerationStep.Decoration.VEGETAL_DECORATION, '
    b'ResourceKey.create(Registries.PLACED_FEATURE, Identifier.parse("dune_survey:beacon_rule")));'
)
_EMERALD = (
    b'BiomeModifications.addFeature(BiomeSelectors.foundInOverworld().and('
    b'BiomeSelectors.tag(TagKey.create(Registries.BIOME, Identifier.parse("minecraft:is_overworld")))), '
    b'GenerationStep.Decoration.UNDERGROUND_ORES, '
    b'ResourceKey.create(Registries.PLACED_FEATURE, Identifier.parse("dune_survey:emerald_rule")));'
)


def _read_report(path):
    try:
        report = json.loads(path.read_bytes())
    except ValueError as error:
        raise ValueError(f"{path.name}: invalid JSON") from error
    if not isinstance(report, dict):
        raise ValueError(f"{path.name}: invalid JSON")
    for field, value in _SAMPLE.items():
        if type(report.get(field)) is not type(value) or report[field] != value:
            raise ValueError(f"{path.name}: unexpected {field}")
    chunks = report.get("chunks")
    if not isinstance(chunks, list) or len(chunks) != len(_COORDS):
        raise ValueError("invalid full chunk sample")
    result = {}
    for chunk in chunks:
        if (not isinstance(chunk, dict) or chunk.get("full") is not True
                or any(type(chunk.get(key)) is not int for key in ("x", "z", "decoration"))
                or not 0 <= chunk["decoration"] <= 256):
            raise ValueError("invalid full chunk sample")
        key = (chunk["x"], chunk["z"])
        if key in result or key not in _COORDS or chunk.get("biome") != _COORDS[key]:
            raise ValueError("invalid full chunk sample")
        eligible = chunk.get("eligible_columns")
        if type(eligible) is not int or not 0 < eligible <= 256 or chunk["decoration"] > eligible:
            raise ValueError("invalid eligible columns")
        ore = chunk.get("ore")
        if (not isinstance(ore, list) or len(ore) != _SAMPLE["max_y"] - _SAMPLE["min_y"] + 1
                or any(type(n) is not int or not 0 <= n <= 256 for n in ore)):
            raise ValueError("invalid ore histogram")
        terrain = chunk.get("terrain")
        if not isinstance(terrain, str) or not re.fullmatch(r"[0-9a-f]{64}", terrain):
            raise ValueError("invalid terrain digest")
        result[key] = chunk
    return result


def check(output):
    candidate, control = (_read_report(output / f"{label}.json") for label in ("candidate", "control"))
    if candidate.keys() != control.keys() or any(
        any(chunk[key] != control[coords][key] for key in ("biome", "terrain", "eligible_columns"))
        for coords, chunk in candidate.items()
    ):
        raise ValueError("candidate/control terrain differs")
    desert, plains = (sum(chunk["decoration"] for chunk in candidate.values() if chunk["biome"] == biome)
                      for biome in _SITES)
    if not desert:
        raise ValueError("no desert decoration")
    if plains:
        raise ValueError("decoration in excluded biome")
    if any(chunk["decoration"] for chunk in control.values()):
        raise ValueError("control contains decoration")
    if any(any(chunk["ore"]) for chunk in control.values()):
        raise ValueError("control contains ore")
    hist = {y: count for y, count in enumerate(map(sum, zip(*(c["ore"] for c in candidate.values()))),
                                               start=_SAMPLE["min_y"]) if count}
    # Size 8: vertical endpoint offsets [-2, 0], ellipsoid radius <= 1.
    # Allow ±5 from the placed origin range [-30, -18] conservatively.
    if any(not -35 <= y <= -13 for y in hist):
        raise ValueError("ore outside conservative height bounds")
    if sum(-30 <= y <= -18 for y in hist) < 2:
        raise ValueError("ore did not occupy multiple origin heights")
    bins = ",".join(f"{y}:{n}" for y, n in hist.items())
    print(f"worldgen extra probe: desert={desert}; plains=0; control=0; "
          f"ore={sum(hist.values())} at Y={bins}; control ore=0")


def run(candidate, output, gradle, cache):
    roots = [candidate, output, cache]
    if any(a.is_relative_to(b) or b.is_relative_to(a)
           for i, a in enumerate(roots) for b in roots[i + 1:]):
        raise ValueError("candidate, output and cache must be separate directory trees")
    if not (cache / "caches").is_dir():
        raise ValueError("--cache must be a prewarmed disposable Gradle user home")
    executable = shutil.which(gradle)
    if executable is None:
        raise ValueError(f"Gradle executable not found: {gradle}")
    files = _probe_files(candidate)
    for name in (_INITIALIZER, *(f"src/generated/main/resources/{name}" for name in _WORLDGEN)):
        if name not in files:
            raise ValueError(f"missing converter output: {name}")
    initializer = files[_INITIALIZER]
    if [line.strip() for line in initializer.splitlines() if _ADD_FEATURE.search(line)] != [_BEACON, _EMERALD]:
        raise ValueError("expected exactly the two generated Dune Survey biome attachments")
    output.mkdir(parents=True)
    env = dict(os.environ, GRADLE_USER_HOME=str(cache), WORLDGEN_PROBE_ASSETS=str(_ORE_ASSETS.resolve()),
               WORLDGEN_EXTRA_PROBE_ASSETS=str(_ASSETS), WORLDGEN_PROBE_MARKER="minecraft:emerald_block")
    for label in ("candidate", "control"):
        project = output / label
        expected = files if label == "candidate" else files | {
            _INITIALIZER: initializer.replace(_BEACON, b"", 1).replace(_EMERALD, b"", 1),
        }
        for name, data in expected.items():
            path = project / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as target:
                target.write(data)
        log = output / f"{label}.log"
        command = [str(Path(executable).resolve()), "--offline", "--no-daemon", "--max-workers=2",
                   "--console=plain", "-p", str(project), "-I", str(_ORE_ASSETS / "overlay.gradle"),
                   "-I", str(_ASSETS / "overlay.gradle"),
                   "-Dorg.gradle.jvmargs=-Xmx1g", "-Pfabric.loom.disableObfuscation=true",
                   "-Porg.gradle.java.installations.auto-download=false",
                   "-Porg.gradle.java.installations.auto-detect=false", "jar", "runWorldgenProbe"]
        _gradle(command, log, env)
        verify_jar(project)
        with ZipFile(project / "build/libs/bedrock-port-generated-1.0.0.jar") as jar:
            if any(name.startswith("bedrockport/worldgenprobe/") for name in jar.namelist()):
                raise ValueError(f"{label}: production JAR contains the probe")
            for name in _WORLDGEN:
                if name not in jar.namelist() or jar.read(name) != files[f"src/generated/main/resources/{name}"]:
                    raise ValueError(f"{label}: altered or missing JAR resource {name}")
        report = project / "probe-run" / "sample.json"
        if not report.is_file():
            raise ValueError(f"{label}: server produced no evidence; see {log}")
        shutil.copy2(report, output / f"{label}.json")
    check(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    run_mode = modes.add_parser("run", help="sample an unchanged Dune Survey conversion and matched control")
    run_mode.add_argument("candidate", type=Path, help="fresh converter output for the bundled fixture")
    run_mode.add_argument("output", type=Path, help="new directory for disposable projects, worlds and reports")
    run_mode.add_argument("--cache", type=Path, required=True, help="prewarmed disposable Gradle user home")
    run_mode.add_argument("--gradle", default="gradle", help="Gradle 9.8.2 executable")
    modes.add_parser("check", help="validate the retained Java reports without running the worlds").add_argument(
        "output", type=Path, help="directory containing candidate.json and control.json")
    args = parser.parse_args()
    try:
        if args.mode == "run":
            run(args.candidate.resolve(), args.output.resolve(), args.gradle, args.cache.resolve())
        else:
            check(args.output)
    except (OSError, ValueError) as error:
        sys.exit(f"worldgen extra probe: {error}")


if __name__ == "__main__":
    main()
