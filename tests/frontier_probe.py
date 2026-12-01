"""Build, run or check the original Frontier Survey probe (frontier_probe_assets/README.md)."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import sys
from zipfile import BadZipFile, ZipFile

from tests.structure_fixture import encode_structure
from tests.world_fixture import _ADD_FEATURE, _INITIALIZER, _probe_files
from tests.worldgen_probe import _ASSETS as _BOOTSTRAP, _gradle
from tools.verify_build import verify_jar


_ASSETS = Path(__file__).with_name("frontier_probe_assets")
_NS = "frontier_survey:"
_INCLUDED, _EXCLUDED = "frontier_test:included", "frontier_test:excluded"
_OVERWORLD = "minecraft:overworld"
_BIOMES = {_INCLUDED: _NS + "saltflat", _EXCLUDED: _NS + "drybank"}
_MARKERS = {"emerald": "emerald_block", "tuff": "chiseled_tuff_bricks"}
_RULES = [_NS + name + "_rule" for name in _MARKERS]
_VARIANTS = ("fixed", "random", "omitted", "issue12")
_REJECTED = {"first": "first_pass", "before_surface": "before_surface_pass",
             "final": "final_pass", "pre_z": "surface_pass"}
_UNDERGROUND_Y = (-40, -36)
_SAMPLE = dict(version="26.3", noise=_OVERWORLD, seed=62231, min_y=-64, max_y=319)
_COORDS = {(dim, x, z) for dim in (_OVERWORLD, *_BIOMES) for x in (-16, -15) for z in (32, 33)}
_GENERATED = "src/generated/main/"
_DATA = "data/frontier_survey/"
_MODIFIERS = tuple(f"{_DATA}fabric/biome_modifier/{name}_rule.json" for name in _MARKERS)
_NBT = f"{_DATA}structure/sundial.nbt"
_RUNTIME = "bedrockport/generated/BedrockTemplateFeature"
_ATTACHMENT = (
    b'BiomeModifications.addFeature(BiomeSelectors.foundInOverworld().and('
    b'BiomeSelectors.tag(TagKey.create(Registries.BIOME, Identifier.parse("minecraft:is_overworld")))), '
    b'GenerationStep.Decoration.VEGETAL_DECORATION, '
    b'ResourceKey.create(Registries.PLACED_FEATURE, Identifier.parse("frontier_survey:sundial_rule")));'
)


def _definition(kind, name, **fields):
    return {"format_version": "1.21.110", f"minecraft:{kind}": {
        "description": {"identifier": _NS + name}, **fields}}


def _rule(name, tag, attempts):
    axis = {"distribution": "uniform", "extent": [0, 15]}
    rule = _definition("feature_rules", name + "_rule",
        conditions={"placement_pass": "surface_pass", "minecraft:biome_filter": {
            "test": "has_biome_tag", "operator": "equals", "value": tag}},
        distribution={"iterations": attempts, "x": axis, "z": axis, "y": "q.heightmap(v.worldx, v.worldz)"})
    rule["minecraft:feature_rules"]["description"]["places_feature"] = _NS + name
    return rule


def build(pack, variant="fixed"):
    if pack.exists() or pack.is_symlink():
        raise ValueError("Bedrock pack already exists")
    documents = {"manifest.json": {
        "format_version": 2,
        "header": {"name": "Frontier Survey", "description": "Original registry and natural template fixtures",
                   "uuid": "20c50ddf-95ef-4804-ac84-826f709eb059", "version": [1, 0, 0],
                   "min_engine_version": [1, 21, 110]},
        "modules": [{"type": "data", "uuid": "a479b580-ce35-434a-a0eb-1d1364e413d4", "version": [1, 0, 0]}],
    }}
    for biome in ("saltflat", "drybank"):
        documents[f"biomes/{biome}.json"] = _definition("biome", biome, components={
            "minecraft:climate": {"temperature": 0.65, "downfall": 0.35},
            "minecraft:tags": {"tags": [_NS + biome]},
        })
    for name, block in _MARKERS.items():
        documents[f"features/{name}.json"] = _definition("single_block_feature", name, **{
            "places_block": "minecraft:" + block, "may_replace": ["minecraft:air"],
            "enforce_placement_rules": False, "enforce_survivability_rules": False,
        })
        rule = _rule(name, _NS + "saltflat", 12)
        if variant != "fixed" and name == "tuff":
            documents[f"features/{name}.json"]["minecraft:single_block_feature"]["may_replace"] = ["minecraft:deepslate"]
            body = rule["minecraft:feature_rules"]
            body["conditions"]["placement_pass"] = "underground_pass"
            body["distribution"].update(coordinate_eval_order="xyz",
                y={"distribution": "uniform", "extent": list(_UNDERGROUND_Y)})
        documents[f"feature_rules/{name}_rule.json"] = rule
    if variant == "issue12":
        documents["features/diamond.json"] = _definition("single_block_feature", "diamond", **{
            "places_block": "minecraft:diamond_block", "may_replace": ["minecraft:air"],
            "enforce_placement_rules": False, "enforce_survivability_rules": False,
        })
        for name, stage in _REJECTED.items():
            rule = _rule(name, _NS + "saltflat", 12)
            body = rule["minecraft:feature_rules"]
            body["description"]["places_feature"] = _NS + "diamond"
            body["conditions"]["placement_pass"] = stage
            if name == "pre_z":
                body["distribution"].update(coordinate_eval_order="xyz",
                    y="query.heightmap((v.worldx??0), (v.worldz??0)) +0")
            documents[f"feature_rules/{name}_rule.json"] = rule
    facing = {} if variant == "omitted" else {"facing_direction": "west" if variant == "fixed" else "random"}
    documents["features/sundial.json"] = _definition("structure_template_feature", "sundial",
        structure_name=_NS + "sundial", **facing, constraints={"grounded": {}, "unburied": {},
            "block_intersection": {"block_allowlist": ["minecraft:air"]}})
    documents["feature_rules/sundial_rule.json"] = _rule("sundial", "overworld", 24)
    pack.mkdir(parents=True)
    for name, document in documents.items():
        path = pack / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes((json.dumps(document, indent=2) + "\n").encode())
    template = pack / "structures/frontier_survey/sundial.mcstructure"
    template.parent.mkdir(parents=True)
    template.write_bytes(encode_structure((2, 2, 3), [
        ("minecraft:crying_obsidian", {}), ("minecraft:bone_block", {"deprecated": False, "pillar_axis": "x"}),
        ("minecraft:carved_pumpkin", {"minecraft:cardinal_direction": "south"}), ("minecraft:stone", {}),
    ], {(x, 0, z): 3 for x in range(2) for z in range(3)}
       | {(0, 0, 0): 0, (0, 1, 0): 1, (1, 0, 2): 2}))


def _source(candidate, variant="fixed"):
    files = _probe_files(candidate)
    resources = [*_MODIFIERS, _NBT, *(_DATA + "worldgen/" + name for name in (
        "biome/saltflat.json", "biome/drybank.json", "feature/emerald.json", "feature/tuff.json",
        "feature/sundial.json", "placed_feature/emerald_rule.json", "placed_feature/tuff_rule.json",
        "placed_feature/sundial_rule.json"))]
    if variant == "issue12":
        resources.append(_DATA + "worldgen/feature/diamond.json")
        if any(f"{_GENERATED}resources/{_DATA}{folder}/{name}_rule.json" in files
               for name in _REJECTED for folder in ("worldgen/placed_feature", "fabric/biome_modifier")):
            raise ValueError("unexpected emission for a rejected issue #12 rule")
    for name in (_INITIALIZER, f"{_GENERATED}java/{_RUNTIME}.java", *(
                 f"{_GENERATED}resources/{p}" for p in resources)):
        if name not in files:
            raise ValueError(f"missing converter output: {name}")
    initializer = files[_INITIALIZER]
    if [line.strip() for line in initializer.splitlines() if _ADD_FEATURE.search(line)] != [_ATTACHMENT]:
        raise ValueError("expected exactly the generated sundial biome attachment")
    if initializer.count(b"BedrockTemplateFeature.register();") != 1:
        raise ValueError("expected one template runtime registration")
    for resource, rule in zip(_MODIFIERS, _RULES):
        step = "underground_ores" if variant != "fixed" and rule == _NS + "tuff_rule" else "vegetal_decoration"
        if json.loads(files[f"{_GENERATED}resources/{resource}"]) != {
            "type": "fabric:add_features", "biomes": [_BIOMES[_INCLUDED]], "features": [rule], "step": step,
        }:
            raise ValueError(f"unexpected exact custom attachment: {rule}")
    worldgen = f"{_GENERATED}resources/{_DATA}worldgen/"
    if json.loads(files[worldgen + "feature/sundial.json"]) != {
        "type": "bedrock_port_generated:template_placement", "template": _NS + "sundial",
        "rotation": "clockwise_90" if variant == "fixed" else "random",
        "size": [2, 2, 3], "grounded": True, "unburied": True, "block_allowlist": ["minecraft:air"],
    }:
        raise ValueError("unexpected sundial template configuration")
    if variant != "fixed":
        low, high = _UNDERGROUND_Y
        if json.loads(files[worldgen + "placed_feature/tuff_rule.json"]) != {
            "feature": _NS + "tuff", "placement": [
                {"type": "minecraft:count", "count": 12}, {"type": "minecraft:in_square"},
                {"type": "minecraft:height_range", "height": {"type": "minecraft:uniform",
                    "min_inclusive": {"absolute": low}, "max_inclusive": {"absolute": high}}},
                {"type": "minecraft:biome"},
            ],
        }:
            raise ValueError("unexpected underground xyz placement")
    return files, resources


def _position(value):
    return isinstance(value, list) and len(value) == 3 and all(type(v) is int for v in value)


def _geometry(facing):
    # Locate the labeled anchor and pivot the authored X/Z coordinates by hand.
    transforms = {"south": lambda x, z: (x, z), "west": lambda x, z: (2 - z, x),
                  "north": lambda x, z: (1 - x, 2 - z), "east": lambda x, z: (z, 1 - x)}
    transform = transforms[facing]
    ax, az = transform(0, 0)
    pumpkin_x, pumpkin_z = transform(1, 2)
    width, depth = (3, 2) if facing in ("west", "east") else (2, 3)
    cells = ["stone" if y == 0 else "air" for x in range(width) for y in range(2) for z in range(depth)]
    for (x, y, z), block in (((ax, 0, az), "crying_obsidian"), ((ax, 1, az), f"bone_block[axis={'z' if width == 3 else 'x'}]"),
                             ((pumpkin_x, 0, pumpkin_z), f"carved_pumpkin[facing={facing}]")):
        cells[(x * 2 + y) * depth + z] = block
    return ax, az, cells


def _read_report(path, active, variant="fixed"):
    report = json.loads(path.read_bytes())
    if not isinstance(report, dict):
        raise ValueError(f"{path.name}: invalid report")
    for field, value in _SAMPLE.items():
        if type(report.get(field)) is not type(value) or report[field] != value:
            raise ValueError(f"{path.name}: unexpected {field}")
    if report.get("attached") != {_BIOMES[_INCLUDED]: _RULES if active else [], _BIOMES[_EXCLUDED]: []}:
        raise ValueError("unexpected registry attachments")
    chunks = report.get("chunks")
    if not isinstance(chunks, list) or len(chunks) != len(_COORDS):
        raise ValueError("invalid FULL chunk sample")
    pending, terrain, corners, orientations = set(_COORDS), {}, set(), set()
    totals = dict.fromkeys(_MARKERS, 0)
    for chunk in chunks:
        if (not isinstance(chunk, dict) or chunk.get("full") is not True
                or not isinstance(chunk.get("dimension"), str)
                or any(type(chunk.get(k)) is not int for k in ("x", "z", *_MARKERS))
                or any(not 0 <= chunk[k] <= 256 for k in _MARKERS)):
            raise ValueError("invalid FULL chunk sample")
        dim, x, z = key = (chunk["dimension"], chunk["x"], chunk["z"])
        biomes, digest = chunk.get("biomes"), chunk.get("terrain")
        if (key not in pending or chunk.get("source") != ("multi_noise" if dim == _OVERWORLD else "fixed")
                or not isinstance(biomes, list) or not biomes
                or any(not isinstance(b, str) or not re.fullmatch(r"[a-z0-9_.-]+:[a-z0-9_./-]+", b) for b in biomes)
                or (dim in _BIOMES and biomes != [_BIOMES[dim]])
                or (dim == _OVERWORLD and any(b.startswith(_NS) for b in biomes))
                or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)):
            raise ValueError("invalid FULL chunk sample")
        pending.remove(key)
        terrain[key] = digest, biomes
        structures = chunk.get("structures")
        if not isinstance(structures, list):
            raise ValueError("invalid sundial footprint")
        if not active and (structures or any(chunk[k] for k in _MARKERS)):
            raise ValueError("control contains markers")
        if variant == "issue12" and (type(chunk.get("diamond")) is not int or chunk["diamond"] != 0):
            raise ValueError("unexpected issue #12 rejection marker")
        if dim != _INCLUDED and any(chunk[k] for k in _MARKERS):
            raise ValueError("custom marker outside included biome")
        for name in _MARKERS:
            totals[name] += chunk[name]
        if variant != "fixed":
            heights = chunk.get("tuff_heights")
            low, high = _UNDERGROUND_Y
            if (not isinstance(heights, list) or len(heights) != chunk["tuff"]
                    or any(type(y) is not int or not low <= y <= high for y in heights)):
                raise ValueError("underground marker outside xyz height range")
        for structure in structures:
            if not isinstance(structure, dict) or not _position(structure.get("corner")):
                raise ValueError("invalid sundial footprint")
            bx, y, bz = corner = tuple(structure["corner"])
            facing = "west" if variant == "fixed" else structure.get("facing")
            if facing not in ("south", "west", "north", "east"):
                raise ValueError("invalid sundial footprint")
            ax, az, cells = _geometry(facing)
            if (dim != _OVERWORLD or corner in corners or (bx + ax) // 16 != x or (bz + az) // 16 != z
                    or not _SAMPLE["min_y"] < y < _SAMPLE["max_y"]
                    or structure.get("cells") != cells or structure.get("support") != [True] * 6
                    or any(v is not True for v in structure["support"])):
                raise ValueError("invalid sundial footprint")
            orientations.add(facing)
            corners.add(corner)
    return terrain, totals, len(corners), orientations


def check(output, variant="fixed"):
    terrain, totals, count, orientations = _read_report(output / "candidate.json", True, variant)
    control, _, _, _ = _read_report(output / "control.json", False, variant)
    if terrain != control:
        raise ValueError("candidate/control base terrain or biomes differ")
    if not all(totals.values()):
        raise ValueError("both custom markers must occur")
    if count < 2:
        raise ValueError("need multiple natural sundials")
    if variant != "fixed" and len(orientations) < 2:
        raise ValueError("need multiple natural sundial orientations")
    sampled = " ".join(f"{name}={value}" for name, value in totals.items())
    facing = ",".join(sorted(orientations)) if variant != "fixed" else "west"
    print(f"frontier probe: {len(_COORDS)} FULL chunks per run; included {sampled}; "
          f"excluded and control markers=0; grounded {facing}-facing sundials={count}")


def run(candidate, output, gradle, cache, variant="fixed"):
    roots = (candidate, output, cache)
    if any(a.is_relative_to(b) or b.is_relative_to(a)
           for i, a in enumerate(roots) for b in roots[i + 1:]):
        raise ValueError("candidate, output and cache must be separate directory trees")
    if not (cache / "caches").is_dir():
        raise ValueError("--cache must be a prewarmed disposable Gradle user home")
    executable = shutil.which(gradle)
    if executable is None:
        raise ValueError(f"Gradle executable not found: {gradle}")
    files, resources = _source(candidate, variant)
    control = files | {_INITIALIZER: files[_INITIALIZER].replace(_ATTACHMENT, b"", 1)}
    for name in _MODIFIERS:
        del control[f"{_GENERATED}resources/{name}"]
    output.mkdir(parents=True)
    for label, expected in (("candidate", files), ("control", control)):
        project = output / label
        for name, data in expected.items():
            path = project / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as target:
                target.write(data)
        if _probe_files(project) != expected:
            raise ValueError(f"{label}: project copy differs from expected snapshot")
    env = dict(os.environ, GRADLE_USER_HOME=str(cache), WORLDGEN_PROBE_ASSETS=str(_BOOTSTRAP.resolve()),
               WORLDGEN_FRONTIER_PROBE_ASSETS=str(_ASSETS.resolve()), WORLDGEN_PROBE_MARKER="minecraft:crying_obsidian",
               WORLDGEN_FRONTIER_VARIANT=variant)
    for label, expected in (("candidate", files), ("control", control)):
        project = output / label
        command = [str(Path(executable).resolve()), "--offline", "--no-daemon", "--max-workers=2", "--console=plain",
                   "-p", str(project), "-I", str(_BOOTSTRAP.resolve() / "overlay.gradle"), "-I", str(_ASSETS / "overlay.gradle"),
                   "-Dorg.gradle.jvmargs=-Xmx1g", "-Pfabric.loom.disableObfuscation=true",
                   "-Porg.gradle.java.installations.auto-download=false", "-Porg.gradle.java.installations.auto-detect=false",
                   "jar", "runWorldgenProbe"]
        _gradle(command, output / f"{label}.log", env)
        verify_jar(project)
        with ZipFile(project / "build/libs/bedrock-port-generated-1.0.0.jar") as jar:
            names = jar.namelist()
            if any(n.startswith(("bedrockport/worldgenprobe/", "data/frontier_test/")) for n in names):
                raise ValueError(f"{label}: production JAR contains the test overlay")
            if f"{_RUNTIME}.class" not in names:
                raise ValueError(f"{label}: production JAR lacks template runtime")
            for name in resources:
                data = expected.get(f"{_GENERATED}resources/{name}")
                if (name in names if data is None else names.count(name) != 1 or jar.read(name) != data):
                    raise ValueError(f"{label}: unexpected JAR resource {name}")
        shutil.copy2(project / "probe-run/sample.json", output / f"{label}.json")
    check(output, variant)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    build_mode = modes.add_parser("build", help="write the original Bedrock pack")
    build_mode.add_argument("pack", type=Path)
    source_mode = modes.add_parser("source", help="check unchanged converter output")
    source_mode.add_argument("candidate", type=Path)
    native = modes.add_parser("run", help="sample natural generation in fresh candidate and control worlds")
    native.add_argument("candidate", type=Path, help="trusted, unchanged Frontier Survey converter output")
    native.add_argument("output", type=Path, help="new directory for disposable projects, worlds and evidence")
    native.add_argument("--cache", type=Path, required=True, help="prewarmed disposable Gradle user home")
    native.add_argument("--gradle", default="gradle", help="Gradle 9.8.2 executable")
    check_mode = modes.add_parser("check", help="recheck retained native reports without Minecraft")
    check_mode.add_argument("output", type=Path)
    for mode in (build_mode, source_mode, native, check_mode):
        mode.add_argument("--variant", choices=_VARIANTS, default="fixed",
                          help="fixed, explicit random, omitted orientation, or issue #12 matched witness")
    args = parser.parse_args()
    try:
        if args.mode == "build":
            build(args.pack, args.variant)
        elif args.mode == "source":
            _source(args.candidate, args.variant)
            print("frontier probe: source contract verified")
        elif args.mode == "run":
            run(args.candidate.resolve(), args.output.resolve(), args.gradle, args.cache.resolve(), args.variant)
        else:
            check(args.output, args.variant)
    except (OSError, ValueError, BadZipFile) as error:
        sys.exit(f"frontier probe: {error}")


if __name__ == "__main__":
    main()
