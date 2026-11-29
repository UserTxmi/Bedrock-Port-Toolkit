"""Run the Grove Circuit matched natural-generation probe (see graph_probe_assets/README.md)."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import sys
from zipfile import BadZipFile, ZipFile

from tests.world_fixture import _ADD_FEATURE, _INITIALIZER, _probe_files
from tests.worldgen_probe import _ASSETS as _BOOTSTRAP, _gradle
from tools.verify_build import verify_jar


_ASSETS = Path(__file__).with_name("graph_probe_assets").resolve()
_SAMPLE = dict(version="26.3", dimension="minecraft:overworld", noise="minecraft:overworld",
               seed=62231, min_y=-64, max_y=319)
_COORDS = {(x, z) for x in (-16, -15) for z in (32, 33)}
_POSITIVE = ("stem", "leaf", "anchor", "choice_a", "choice_b")
_MARKERS = (*_POSITIVE, "fallthrough")
_RESOURCES = "src/generated/main/resources/"
_WORLDGEN = "data/grove_circuit/worldgen"
_FEATURES = ("tree", "anchor", "choice_a", "choice_b", "fallthrough", "raise_anchor", "raise_choice",
             "reject", "raise_fallthrough", "weighted", "stop", "circuit")
_JSON = (*(f"{_WORLDGEN}/feature/{name}.json" for name in _FEATURES),
         f"{_WORLDGEN}/placed_feature/circuit_rule.json")
_RUNTIME = "bedrockport/generated/BedrockAggregateFeature"
_ATTACHMENT = (
    b'BiomeModifications.addFeature(BiomeSelectors.foundInOverworld().and('
    b'BiomeSelectors.tag(TagKey.create(Registries.BIOME, Identifier.parse("minecraft:is_overworld")))), '
    b'GenerationStep.Decoration.VEGETAL_DECORATION, '
    b'ResourceKey.create(Registries.PLACED_FEATURE, Identifier.parse("grove_circuit:circuit_rule")));'
)


def _source(candidate):
    files = _probe_files(candidate)
    for name in (_INITIALIZER, f"src/generated/main/java/{_RUNTIME}.java", *(f"{_RESOURCES}{p}" for p in _JSON)):
        if name not in files:
            raise ValueError(f"missing converter output: {name}")
    initializer = files[_INITIALIZER]
    if [line.strip() for line in initializer.splitlines() if _ADD_FEATURE.search(line)] != [_ATTACHMENT]:
        raise ValueError("expected exactly one Grove Circuit biome attachment")
    if initializer.count(b"BedrockAggregateFeature.register();") != 1:
        raise ValueError("expected one aggregate runtime registration")

    # Check the emission necessary for this experiment separately from running Minecraft.
    # Verify the third child was emitted. An absent fallthrough marker does not
    # show whether the zero-attempt second child ran.
    def ref(name):
        return f"grove_circuit:{name}"

    def placed(name, *modifiers):
        return {"feature": ref(name), "placement": list(modifiers)}

    expected = {
        "circuit": {"type": "minecraft:overlay", "features": [placed(k) for k in ("tree", "raise_anchor", "stop")]},
        "stop": {"type": "bedrock_port_generated:aggregate", "early_out": "first_failure",
                 "features": [ref(k) for k in ("raise_choice", "reject", "raise_fallthrough")]},
        "weighted": {"type": "minecraft:weighted_random_selector", "features": [
            {"data": placed(k), "weight": w} for k, w in (("choice_a", 2), ("choice_b", 3))]},
    }
    for name, child, dy, count in (("raise_anchor", "anchor", 13, 1), ("raise_choice", "weighted", 14, 1),
                                   ("reject", "weighted", 14, 0), ("raise_fallthrough", "fallthrough", 14, 1)):
        expected[name] = {"type": "minecraft:overlay", "features": [placed(
            child, {"type": "minecraft:count", "count": count}, {"type": "minecraft:offset", "x": 0, "y": dy, "z": 0},
        )]}
    for name, config in expected.items():
        if json.loads(files[f"{_RESOURCES}{_WORLDGEN}/feature/{name}.json"]) != config:
            raise ValueError(f"unexpected Grove Circuit composition: {name}")
    terminal = json.loads(files[f"{_RESOURCES}{_WORLDGEN}/feature/fallthrough.json"])
    expected_terminal = {"type": "minecraft:sequence", "features": [{
        "feature": {"type": "minecraft:replace_single_block", "targets": [
            {"target": {"predicate_type": "minecraft:always_true"}, "state": "minecraft:chiseled_tuff"},
        ]},
        "placement": [{"type": "minecraft:block_predicate_filter", "predicate": {
            "type": "minecraft:matching_blocks", "blocks": ["minecraft:crying_obsidian", "minecraft:emerald_block"],
        }}],
    }]}
    if terminal != expected_terminal:
        raise ValueError("unexpected Grove Circuit fallthrough predicate or output")
    rule = json.loads(files[f"{_RESOURCES}{_JSON[-1]}"])
    if rule != {"feature": ref("circuit"), "placement": [
        {"type": "minecraft:count", "count": 96}, {"type": "minecraft:in_square"},
        {"type": "minecraft:heightmap", "heightmap": "WORLD_SURFACE_WG"}, {"type": "minecraft:biome"},
    ]}:
        raise ValueError("unexpected Grove Circuit placement rule")
    return files


def _read_report(path):
    report = json.loads(path.read_bytes())
    if not isinstance(report, dict):
        raise ValueError(f"{path.name}: invalid report")
    for key, value in _SAMPLE.items():
        if type(report.get(key)) is not type(value) or report[key] != value:
            raise ValueError(f"{path.name}: unexpected {key}")
    pending = set(_COORDS)
    terrain, seen = {}, set()
    markers = {name: set() for name in _MARKERS}
    chunks = report.get("chunks")
    if not isinstance(chunks, list) or len(chunks) != len(pending):
        raise ValueError(f"{path.name}: invalid full chunk sample")
    for chunk in chunks:
        if (not isinstance(chunk, dict) or chunk.get("full") is not True
                or any(type(chunk.get(k)) is not int for k in ("x", "z"))
                or (chunk["x"], chunk["z"]) not in pending):
            raise ValueError(f"{path.name}: invalid full chunk sample")
        x, z = coords = chunk["x"], chunk["z"]
        pending.remove(coords)
        digest = chunk.get("terrain")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError(f"{path.name}: invalid terrain digest")
        terrain[coords] = digest
        observed = chunk.get("markers")
        if not isinstance(observed, dict) or observed.keys() != markers.keys():
            raise ValueError(f"{path.name}: invalid marker set")
        for name, positions in observed.items():
            if not isinstance(positions, list):
                raise ValueError(f"{path.name}: invalid marker set")
            for pos in positions:
                if (not isinstance(pos, list) or len(pos) != 3 or any(type(v) is not int for v in pos)
                        or pos[0] // 16 != x or pos[2] // 16 != z
                        or not _SAMPLE["min_y"] <= pos[1] <= _SAMPLE["max_y"] or tuple(pos) in seen):
                    raise ValueError(f"{path.name}: invalid marker position")
                markers[name].add(tuple(pos))
                seen.add(tuple(pos))
    return terrain, markers


def check(output):
    terrain, markers = _read_report(output / "candidate.json")
    control_terrain, control = _read_report(output / "control.json")
    if terrain != control_terrain:
        raise ValueError("candidate/control base terrain differs")
    for name in _MARKERS:
        if control[name]:
            raise ValueError(f"control contains {name}")
    for name in _POSITIVE:
        if not markers[name]:
            raise ValueError(f"candidate has no {name}")
    if markers["fallthrough"]:
        raise ValueError("candidate contains early-out fallthrough")
    choices = markers["choice_a"] | markers["choice_b"]
    if any((x, y - 1, z) not in markers["anchor"] for x, y, z in choices):
        raise ValueError("choice marker is not one block above an anchor")

    stems, leaves = markers["stem"], markers["leaf"]
    trees = set()
    for x, y, z in stems:
        if ((x, y - 1, z) in stems or (x, y + 8, z) in stems
                or not all((x, y + dy, z) in stems for dy in range(1, 8))):
            continue
        # Witness an off-axis crown on two horizontal sides near the top of a complete trunk.
        offsets = {(dx, dz) for dx in range(-3, 4) for dz in range(-3, 4) if (dx, dz) != (0, 0)
                   if any((x + dx, y + dy, z + dz) in leaves for dy in range(6, 10))}
        if any(((-dx, -dz) in offsets) for dx, dz in offsets):
            trees.add((x, y, z))
    if not trees:
        raise ValueError("no eight-block trunk with nearby crown")
    linked = sum((x, y + 14, z) in choices for x, y, z in trees)
    if not linked:
        raise ValueError("no tree with a graph marker pair at its origin")
    counts = "; ".join(f"{name}={len(markers[name])}" for name in _MARKERS)
    print(f"graph probe: {len(_COORDS)} chunks per world; {counts}; linked trees={linked}; controls=0")


def run(candidate, output, gradle, cache):
    roots = (candidate, output, cache)
    if any(a.is_relative_to(b) or b.is_relative_to(a) for i, a in enumerate(roots) for b in roots[i + 1:]):
        raise ValueError("candidate, output and cache must be separate directory trees")
    if not (cache / "caches").is_dir():
        raise ValueError("--cache must be a prewarmed disposable Gradle user home")
    executable = shutil.which(gradle)
    if executable is None:
        raise ValueError(f"Gradle executable not found: {gradle}")
    files = _source(candidate)
    control = files | {_INITIALIZER: files[_INITIALIZER].replace(_ATTACHMENT, b"", 1)}
    output.mkdir(parents=True)
    # Materialize and compare both source snapshots before Gradle can run either.
    for label, expected in (("candidate", files), ("control", control)):
        project = output / label
        for name, data in expected.items():
            path = project / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as target:
                target.write(data)
        if _probe_files(project) != expected:
            raise ValueError(f"{label}: source copy differs from expected snapshot")
    env = dict(os.environ, GRADLE_USER_HOME=str(cache), WORLDGEN_PROBE_ASSETS=str(_BOOTSTRAP.resolve()),
               WORLDGEN_GRAPH_PROBE_ASSETS=str(_ASSETS), WORLDGEN_PROBE_MARKER="minecraft:emerald_block")
    for label in ("candidate", "control"):
        project = output / label
        log = output / f"{label}.log"
        command = [str(Path(executable).resolve()), "--offline", "--no-daemon", "--max-workers=2",
                   "--console=plain", "-p", str(project), "-I", str(_BOOTSTRAP.resolve() / "overlay.gradle"),
                   "-I", str(_ASSETS / "overlay.gradle"), "-Dorg.gradle.jvmargs=-Xmx1g",
                   "-Pfabric.loom.disableObfuscation=true", "-Porg.gradle.java.installations.auto-download=false",
                   "-Porg.gradle.java.installations.auto-detect=false", "jar", "runWorldgenProbe"]
        _gradle(command, log, env)
        verify_jar(project)
        with ZipFile(project / "build/libs/bedrock-port-generated-1.0.0.jar") as jar:
            names = jar.namelist()
            if any(name.startswith("bedrockport/worldgenprobe/") for name in names):
                raise ValueError(f"{label}: production JAR contains the probe")
            if f"{_RUNTIME}.class" not in names:
                raise ValueError(f"{label}: production JAR lacks the aggregate runtime")
            for name in _JSON:
                if names.count(name) != 1 or jar.read(name) != files[f"{_RESOURCES}{name}"]:
                    raise ValueError(f"{label}: altered or missing JAR resource {name}")
        report = project / "probe-run" / "sample.json"
        if not report.is_file():
            raise ValueError(f"{label}: server produced no evidence; see {log}")
        shutil.copy2(report, output / f"{label}.json")
    check(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("source", help="check unchanged Grove Circuit converter output without Gradle").add_argument(
        "candidate", type=Path, help="fresh converter output for the bundled fixture")
    sample = modes.add_parser("run", help="sample fresh normal Overworlds from the conversion and matched control")
    sample.add_argument("candidate", type=Path, help="fresh converter output for the bundled fixture")
    sample.add_argument("output", type=Path, help="new directory for disposable projects, worlds and reports")
    sample.add_argument("--cache", type=Path, required=True, help="prewarmed disposable Gradle user home")
    sample.add_argument("--gradle", default="gradle", help="Gradle 9.8.2 executable")
    modes.add_parser("check", help="validate retained reports without running Minecraft").add_argument(
        "output", type=Path, help="directory with candidate.json and control.json")
    args = parser.parse_args()
    try:
        if args.mode == "source":
            _source(args.candidate.resolve())
            print("graph probe: source contract verified")
        elif args.mode == "run":
            run(args.candidate.resolve(), args.output.resolve(), args.gradle, args.cache.resolve())
        else:
            check(args.output)
    except (OSError, ValueError, BadZipFile) as error:
        sys.exit(f"graph probe: {error}")


if __name__ == "__main__":
    main()
