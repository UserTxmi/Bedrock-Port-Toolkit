"""Replay the authored recipe and #19 family assignments on sealed toolkit revisions."""
import argparse
from collections import Counter
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
import xml.etree.ElementTree as ET
from zipfile import BadZipFile, ZipFile


BASELINE = "76720f51d5034585e406e46946aa987d0fa420f8"  # v0.7.5, peeled
ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "tests/family_benchmark_assets"
NS, FOREIGN = "recipe_metadata_probe", "recipe_metadata_foreign"
INPUT, OUTPUT = f"{NS}:input", f"{NS}:output"
BLACK, RED = "minecraft:black_dye", "minecraft:red_dye"
SHAPED = ("single", "alternatives", "control")
SHAPELESS = ((NS, "grouped", "probe", 1), (NS, "grouped_peer", "probe", 2),
             (NS, "ungrouped", "", 1), (FOREIGN, "grouped", "probe", 1))
UNLOCK = {"single": [INPUT], "alternatives": [INPUT, BLACK]}
MOD = "bedrock_port_gametest"
ORACLE = f"{MOD}:recipe_metadata_oracle"
MUTATION_CASE = f"{ORACLE}/group_and_result"
RECIPE_XML = Path("build/test-results/gameTest/results.xml")
JAR = Path("build/libs/bedrock-port-generated-1.0.0.jar")
GAME_LOAD = re.compile(rb"\[(\d\d):(\d\d):(\d\d)\].*Loading Minecraft 26\.3 with Fabric Loader 0\.20\.1")
GAME_START = re.compile(rb"\[(\d\d):(\d\d):(\d\d)\].*\(FabricGameTestRunner\) Starting test server")
RESOURCES = Path("src/generated/main/resources")
MODEL_ID = "geometry.benchmark_plate"
MODEL_PATH = "models/blocks/plate.json"
MODEL_PACK = "00000000-0000-4000-8000-000000000882"
MODEL_ENTRY = "minecraft:geometry[0]"
GUI_ENTRY = f"{MODEL_ENTRY}.item_display_transforms.gui"
GUI_REASON = "GUI item display transforms are not translated"
GUI = {"fit_to_frame": False, "translation": [0, 0.25, 0]}
MANIFEST = "family-export-manifest.json"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def write_json(path, document):
    path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def read_json(path):
    return json.loads(path.read_bytes())


def require(condition, message):
    if not condition:
        raise ValueError(message)


def linked(path):
    return path.is_symlink() or getattr(path, "is_junction", lambda: False)()


def tree(root):
    require(root.is_dir() and not linked(root), f"missing or linked directory: {root}")
    files = {}
    for path in sorted(root.rglob("*")):
        require(not linked(path), f"linked fixture or output: {path}")
        if path.is_file():
            files[path.relative_to(root).as_posix()] = digest(path.read_bytes())
    return files


def recipe_expectations():
    """Hand-written expectations for this finite assignment, not a recipe translator."""
    source, java = {}, {}
    for ns, kind, name, body, target in [
        *((NS, "shaped", name,
           {"pattern": ["AA"], "key": {"A": {"item": INPUT}}, "result": {"item": OUTPUT, "count": 1},
            **({"unlock": [{"item": item} for item in UNLOCK[name]]} if name in UNLOCK else {})},
           {"pattern": ["AA"], "key": {"A": INPUT}, "result": {"id": OUTPUT, "count": 1}})
          for name in SHAPED),
        *((ns, "shapeless", name,
           {"ingredients": [{"item": BLACK}] * count, "result": {"item": RED, "count": count},
            **({"group": group} if group else {})},
           {"ingredients": [BLACK] * count, "result": {"id": RED, "count": count},
            **({"group": group} if group else {})}) for ns, name, group, count in SHAPELESS),
    ]:
        pack = "logic" if ns == NS else "unrelated"
        source[f"{pack}/recipes/{name}.json"] = {"format_version": "1.21.0", f"minecraft:recipe_{kind}": {
            "description": {"identifier": f"{ns}:{name}"}, "tags": ["crafting_table"], **body}}
        java[f"data/{ns}/recipe/{name}.json"] = {"type": f"minecraft:crafting_{kind}", **target}
    for name, items in UNLOCK.items():
        java[f"data/{NS}/advancement/recipes/{name}.json"] = {
            "parent": "minecraft:recipes/root", "criteria": {"has_item": {"trigger": "minecraft:inventory_changed",
                "conditions": {"items": [{"items": items}]}}}, "requirements": [["has_item"]],
            "rewards": {"recipes": [f"{NS}:{name}"]}}
    return source, java


def recipe_source(root):
    source, _ = recipe_expectations()
    files = tree(root)
    require({path for path in files if "/recipes/" in path} == set(source), "source recipe membership differs")
    for path, expected in source.items():
        require(read_json(root / path) == expected, f"source declaration differs: {path}")
    return files


def recipe_artifacts(names, read, *, mutated=False):
    _, expected = recipe_expectations()
    if mutated:
        expected[f"data/{NS}/recipe/grouped.json"]["group"] = "wrong_group"
    relevant = [name for name in names if name.startswith("data/") and name.endswith(".json")
                and len(name.split("/")) > 3 and name.split("/")[2] in ("recipe", "advancement")]
    require(Counter(relevant) == Counter(expected.keys()), "recipe/advancement artifact membership differs")
    for path, document in expected.items():
        require(json.loads(read(path)) == document, f"artifact content differs: {path}")
    return len(relevant)


def recipe_resources(root, *, mutated=False):
    return recipe_artifacts(tree(root), lambda path: (root / path).read_bytes(), mutated=mutated)


def recipe_xml(report, *, mutated=False):
    expected = {*(f"{ORACLE}/{name}" for name in
                  ("unrelated", "custom_alternative_only", "vanilla_alternative_only", "group_and_result")),
                *(f"{MOD}:recipe_shaped/{NS}/{name}" for name in SHAPED),
                *(f"{MOD}:recipe_shapeless/{ns}/{name}" for ns, name, _, _ in SHAPELESS),
                *(f"{MOD}:item/{NS}/{name}" for name in ("input", "output"))}
    root = ET.parse(report).getroot()
    cases = root.findall("testcase") + root.findall("testsuite/testcase")
    require(root.tag in {"testsuite", "testsuites"} and
            Counter(case.get("name") for case in cases) == Counter(expected), "native GameTest membership differs")
    failures = {case.get("name"): [child for child in case if child.tag in {"failure", "error", "skipped"}]
                for case in cases}
    for name, problems in sorted(failures.items()):
        if not (mutated and name == MUTATION_CASE):
            require(not problems, f"native GameTest did not pass: {name}")
    if mutated:
        failed = failures[MUTATION_CASE]
        require(failed, "native mutation survived")
        text = "".join(failed[0].itertext()) + failed[0].get("message", "")
        require(len(failed) == 1 and failed[0].tag == "failure" and
                "Wrong loaded group for" in text and f"{NS}:grouped" in text,
                "native mutation did not produce the expected group assertion")
    return len(cases)


def model_source(root):
    files = tree(root)
    require(files.keys() == {"manifest.json", MODEL_PATH}, "source model membership differs")
    require(read_json(root / "manifest.json")["header"]["uuid"] == MODEL_PACK, "source model pack identity differs")
    require(read_json(root / MODEL_PATH) == {"format_version": "1.26.0", "minecraft:geometry": [{
        "description": {"identifier": MODEL_ID, "texture_width": 32, "texture_height": 16},
        "bones": [{"name": "plate", "pivot": [1, 2, 0], "cubes": [{"origin": [-3, 1, -2],
            "size": [6, 2, 4], "uv": {"north": {"uv": [12, 8], "uv_size": [-6, -2]}}}]}],
        "item_display_transforms": {"gui": GUI},
    }]}, f"source declaration differs: {MODEL_PATH}")
    return files


def model_artifacts(root, *, grouped=False):
    filename = f"{MODEL_ID}.json"
    files = tree(root)
    require(files.keys() == ({filename, MANIFEST} if grouped else {filename}), "model artifact membership differs")
    require(read_json(root / filename) == {"id": MODEL_ID, "units": {"axes": "Java model space",
        "length": "model pixels (16 per block)", "rotation": "degrees (X then Y then Z)", "visible_bounds": "blocks"}, "data": {
        "texture_width": 32, "texture_height": 16, "bones": [{"name": "plate", "parent": None,
            "pivot": [-1, -2, 0], "rotation": [0, 0, 0], "cubes": [{"origin": [-2, -1, -2], "size": [6, 2, 4],
                "pivot": [0, 0, 0], "rotation": [0, 0, 0], "inflate": 0, "uv_mode": "faces",
                "faces": {"north": [12, 8, 6, 6]}}]}]}}, f"artifact content differs: {filename}")
    return files


def node_identity(row):
    return row["id"], row["pack_uuid"], row["source"]


def account_recipe(report, *, candidate):
    source, _ = recipe_expectations()
    expected = set()
    for path, document in source.items():
        pack, _ = path.split("/", 1)
        body = next(value for key, value in document.items() if key.startswith("minecraft:recipe_"))
        uuid = 870 if pack == "logic" else 874
        expected.add((body["description"]["identifier"], f"00000000-0000-4000-8000-{uuid:012d}", path))
    rows = report["primary" if candidate else "nodes"]
    require(Counter(map(node_identity, rows)) == Counter(expected), "recipe report membership or provenance differs")
    if candidate:
        source_only(report)
        require(report["status"] == "ok" and all(report["selection"].get(key) == value for key, value in
                {"family": "recipe", "ids": [], "unmatched_ids": []}.items()),
                "recipe dossier selection differs")
        targets = {row["key"]: row["id"] for row in report["related"] if "id" in row}
        expected_links = [(f"recipes/{name}.json", purpose, "implementation", item) for name in SHAPED
                          for purpose, item in (("recipe_ingredient", INPUT), ("recipe_result", OUTPUT))]
        expected_links.extend((f"recipes/{name}.json", "recipe_unlock", "validation", INPUT) for name in UNLOCK)
        actual_links = [(row["locator"]["path"], row["purpose"], row["phase"], targets.get(row["to"]))
                        for row in report["links"]]
        require(Counter(actual_links) == Counter(expected_links), "recipe dossier proven relationships differ")
        unlocks = [(fact["locator"]["path"], fact["value"], fact["evidence"], fact["resolution"])
                   for fact in report["facts"] if fact["subject"] == "recipe_unlock"]
        expected_unlocks = [(f"recipes/{name}.json", item, "source_declaration", "not_evaluated")
                            for name, items in UNLOCK.items() for item in items]
        require(Counter(unlocks) == Counter(expected_unlocks), "recipe dossier unlock declarations differ")
        external = [(row["locator"]["path"], row["target"], row["resolution"], row["phase"])
                    for row in report["unresolved"] if row.get("purpose") == "recipe_unlock"]
        require(external == [("recipes/alternatives.json", BLACK, "external", "validation")],
                "recipe dossier unlock resolution differs")
    return {"declarations": len(expected), "proven_relationships_reported": len(report["links" if candidate else "edges"])}


def source_only(report):
    require(tuple(report["coverage"][field] for field in ("runtime", "export", "parity")) ==
            ("not_observed", "not_performed", "not_verified"), "dossier exceeds source-only evidence")


def account_model(report):
    source_only(report)
    require(report["status"] == "ok" and all(report["selection"].get(key) == value for key, value in
            {"family": "model", "ids": [MODEL_ID], "unmatched_ids": []}.items()),
            "model dossier selection differs")
    rows = report["primary"]
    require(len(rows) == 1 and node_identity(rows[0]) == (MODEL_ID, MODEL_PACK, MODEL_PATH), "model dossier provenance differs")
    sizes = [(row["locator"]["source"], row["value"], row["resolution"]) for row in report["facts"]
             if row["subject"] == "cube_size"]
    require(sizes == [(MODEL_PATH, [6, 2, 4], "not_evaluated")] and not report["links"], "model dossier evidence differs")
    return {"declarations": 1, "proven_relationships_reported": 0}


def grouped_model(report, root, source_files):
    files = model_artifacts(root, grouped=True)
    require(read_json(root / MANIFEST) == report, "model manifest differs from stdout")
    require((report["family"], report["status"], report["requested"], report["unmatched"], report["runtime_validation"],
             report["parity"]) == ("model", "partial", [MODEL_ID], [], "not_run", "not_verified"),
            "model export status or scope differs")
    require(report["scope"] == "standalone_normalized_geometry" and report["integration"] == "not_applied",
            "model manifest exceeds artifact-only scope")
    filename = f"{MODEL_ID}.json"
    groups = report["groups"]
    require(len(groups) == 1, "model export group membership differs")
    group = groups[0]
    require(node_identity(group) == (MODEL_ID, MODEL_PACK, MODEL_PATH) and
            group["source_sha256"] == source_files[MODEL_PATH] and group["entry"] == MODEL_ENTRY
            and group["status"] == "manual" and bool(group["key"]), "model export provenance differs")
    require(group["resources"] == [{"entry": MODEL_ENTRY, "status": "preserved", "output": filename,
                                    "sha256": files[filename]},
                                   {"entry": GUI_ENTRY, "status": "manual", "reason": GUI_REASON}],
            "model export failed to separate the artifact and GUI omission")
    return files


class Stages:
    def __init__(self, receipts, record):
        self.receipts = receipts
        self.record = record
        receipts.mkdir()
        record["stages"] = []

    def stage(self, name, category, operation, **details):
        row = dict(name=name, category=category, **details)
        self.record["stages"].append(row)
        start = perf_counter()
        try:
            result = operation(row)
            row["status"] = "passed"
            return result
        except (OSError, ValueError, KeyError, TypeError, ET.ParseError, BadZipFile, subprocess.SubprocessError) as error:
            row.update(status="failed", blocker=str(error))
            raise ValueError(f"{name}: {error}") from error
        finally:
            row["wall_seconds"] = perf_counter() - start

    def check(self, name, category, func, *args, **kwargs):
        return self.stage(name, category, lambda _: func(*args, **kwargs))

    def command(self, name, category, command, *, cwd=ROOT, env=None, exit_codes=(0,)):
        argv = list(map(str, command))

        def execute(row):
            with (self.receipts / f"{name}.stdout").open("wb") as out, (self.receipts / f"{name}.stderr").open("wb") as err:
                result = subprocess.run(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=err)
            row["exit_code"] = result.returncode
            require(exit_codes is None or result.returncode in exit_codes, f"command exit {result.returncode}; see {name} logs")
            return (self.receipts / f"{name}.stdout").read_bytes()

        return self.stage(name, category, execute, argv=argv, cwd=str(cwd))


def python_module(module, *args):
    return [sys.executable, "-B", "-m", module, *args]


def toolkit(stages, checkout, name, category, *args):
    # cwd plus a clean PYTHONPATH selects the unpacked revision's package.
    env = {key: value for key, value in os.environ.items() if key.upper() not in {"PYTHONPATH", "PYTHONSAFEPATH"}}
    command = [sys.executable, "-E", "-S", "-B", "-m", "bedrock_port", *args]
    return json.loads(stages.command(name, category, command, cwd=checkout, env=env))


def archive_revision(stages, revision, output):
    commit = stages.command(f"verify-{revision}", "setup", ["git", "rev-parse", "--verify", f"{revision}^{{commit}}"])
    require(commit.decode().strip() == revision, "revision must be a full commit SHA")

    def unpack(row):
        # Archive only the trusted Git package paths, not the caller's working tree.
        command = ["git", "archive", "--format=zip", revision, "bedrock_port"]
        row.update(argv=command, cwd=str(ROOT))
        result = subprocess.run(command, cwd=ROOT, capture_output=True, stdin=subprocess.DEVNULL)
        row["exit_code"] = result.returncode
        require(result.returncode == 0, result.stderr.decode(errors="replace").strip())
        with ZipFile(BytesIO(result.stdout)) as archive:
            require(all(name.startswith("bedrock_port/") and ".." not in Path(name).parts
                        for name in archive.namelist()), "unexpected paths in revision archive")
            archive.extractall(output)
        return tree(output)
    return stages.stage(f"archive-{revision}", "setup", unpack)


def startup_interval(output):
    load = GAME_LOAD.search(output)
    start = GAME_START.search(output, load.end()) if load else None
    require(start is not None, "missing Minecraft 26.3 / Fabric Loader 0.20.1 test-server startup markers")

    def seconds(match):
        hours, minutes, seconds = map(int, match.groups())
        return hours * 3600 + minutes * 60 + seconds

    return (seconds(start) - seconds(load)) % 86400


def native_recipe(stages, args, arm, project, scratch, start):
    from tools.verify_build import verify_jar

    java = Path(os.environ["JAVA_HOME"]) / "bin" / ("java.exe" if os.name == "nt" else "java") if "JAVA_HOME" in os.environ else "java"
    stages.command("java-version", "setup", [java, "-version"])
    require(b'version "25.' in (stages.receipts / "java-version.stderr").read_bytes(), "native endpoint requires Java 25")
    home = scratch / "gradle-home"
    env = {**os.environ, "GRADLE_USER_HOME": str(home)}
    if args.cache is not None:
        def seed_cache():
            caches = args.cache / "caches"
            require(caches.is_dir() and not linked(caches), "cache seed must contain an ordinary caches/ directory")
            for path in caches.rglob("*"):
                require(not linked(path), "cache seed must not contain linked entries")
            shutil.copytree(caches, home / "caches", ignore=shutil.ignore_patterns("*.lock"))

        stages.check("seed-cache", "setup", seed_cache)
    gradle_version = stages.command("gradle-version", "setup", [args.gradle, "--version"], env=env)
    require(b"Gradle 9.8.2" in gradle_version.splitlines() and
            any(line.split()[2].startswith(b"25.") for line in gradle_version.splitlines()
                if line.startswith(b"Launcher JVM:") and len(line.split()) > 2),
            "native endpoint requires Gradle 9.8.2 with a Java 25 launcher")
    require(args.cache is not None, "native endpoint requires --cache containing a prewarmed caches/ tree")
    mutated = scratch / "mutation"

    def change_group():
        relative = f"data/{NS}/recipe/grouped.json"
        before = tree(mutated)
        path = mutated / RESOURCES / relative
        document = read_json(path)
        document["group"] = "wrong_group"
        write_json(path, document)
        after = tree(mutated)
        require(before.keys() == after.keys() and [p for p in before if before[p] != after[p]] ==
                [(RESOURCES / relative).as_posix()], "negative control must change only the recipe group")
        return recipe_resources(mutated / RESOURCES, mutated=True)

    def exercise(project_path, overlay, *, negative):
        label = "mutation" if negative else "native"
        category = "negative_control" if negative else "testing"
        stages.command(f"{label}-overlay", category,
                       python_module("tests.recipe_metadata_probe", "prepare", project_path, overlay))
        command = [args.gradle, "--offline", "--no-daemon", "--max-workers=2", "--console=plain", "-p", project_path,
                   "-I", overlay / "overlay.gradle", "-Dorg.gradle.jvmargs=-Xmx1g", "-Pfabric.loom.disableObfuscation=true",
                   "-Porg.gradle.java.installations.auto-download=false", "-Porg.gradle.java.installations.auto-detect=false",
                   "build", "runGameTest"]
        output = stages.command(f"{label}-gametest", category, command, env=env, exit_codes=None)
        exit_code = stages.record["stages"][-1]["exit_code"]
        xml = stages.receipts / f"{label}.xml"
        if (project_path / RECIPE_XML).is_file():
            stages.check(f"{label}-retain-report", category, shutil.copyfile, project_path / RECIPE_XML, xml)
        require(negative or exit_code == 0, f"{label}: Gradle exited {exit_code}; see logs and any retained XML")
        require(xml.is_file(), f"{label}: native GameTest XML is missing")
        startup_seconds = stages.check(f"{label}-startup-markers", category, startup_interval, output)
        cases = stages.check(f"{label}-verify-report", category, recipe_xml, xml, mutated=negative)
        def check_jar():
            verify_jar(project_path)
            with ZipFile(project_path / JAR) as jar:
                require(not any(name.startswith("bedrockport/oracle/") for name in jar.namelist()),
                        "oracle leaked into production JAR")
                return recipe_artifacts(jar.namelist(), jar.read, mutated=negative)

        members = stages.check(f"{label}-verify-jar", category, check_jar)
        arm[f"{label}_receipt"] = {"named_cases": cases, "recipe_and_advancement_members": members,
                                   "fabric_load_to_test_server_log_seconds": startup_seconds,
                                   "production_jar_sha256": digest((project_path / JAR).read_bytes())}

    stages.check("copy-mutation-project", "negative_control", shutil.copytree, project, mutated)
    native_start = perf_counter()
    exercise(project, scratch / "overlay", negative=False)
    arm["recipe_wall_to_verified_native_seconds"] = perf_counter() - start
    arm["native_validation_seconds"] = perf_counter() - native_start
    stages.check("change-group", "negative_control", change_group)
    exercise(mutated, scratch / "mutation-overlay", negative=True)


def recipe_arm(stages, args, arm, checkout, scratch, source, files, candidate):
    def unchanged():
        require(tree(source) == files, "recipe source changed during the arm")
    start = perf_counter()
    project = scratch / "project"
    command = ["family-report", source, "--family", "recipe"] if candidate else [
        "inspect", source, "--unified", "--details", "--family", "recipe"]
    report = toolkit(stages, checkout, "recipe-lookup", "working", *command)
    arm["recipe_evidence"] = stages.check("recipe-evidence", "validation", account_recipe, report, candidate=candidate)
    stages.check("check-source-after-lookup", "validation", unchanged)
    toolkit(stages, checkout, "convert", "working", "convert", source, project)
    stages.check("check-source-after-convert", "validation", unchanged)
    arm["recipe_artifacts"] = stages.check("recipe-artifacts", "validation", recipe_resources, project / RESOURCES)
    require(not (project / "build").exists() and not (project / "run").exists(), "expected a fresh project")
    native_recipe(stages, args, arm, project, scratch, start)
    stages.check("check-source-after-runtime", "validation", unchanged)


def model_arm(stages, arm, checkout, scratch, source, files, candidate):
    start = perf_counter()
    output = scratch / "model-output"
    if not candidate:
        probe = scratch / "model-probe-output"
        report = toolkit(stages, checkout, "model-lookup", "working", "export-models", source, probe, "--id", MODEL_ID)
        stages.check("model-evidence", "validation", baseline_model_lookup, report, probe, files)
        arm["model_evidence"] = {"declarations": 1, "unsupported_gui_declarations": 1}
    else:
        report = toolkit(stages, checkout, "model-lookup", "working", "family-report", source, "--family", "model", "--id", MODEL_ID)
        arm["model_evidence"] = stages.check("model-evidence", "validation", account_model, report)
    require(tree(source) == files, "model source changed during lookup")
    if candidate:
        report = toolkit(stages, checkout, "model-export", "working", "export-family", source, output,
                         "--family", "model", "--id", MODEL_ID)
        actual = stages.check("model-artifacts", "validation", grouped_model, report, output, files)
    else:
        prepared = scratch / "model-prepared-source"
        before = stages.check("model-manual-equivalent-preparation", "working", prepare_baseline_model,
                              source, prepared, files, stages.receipts)
        report = toolkit(stages, checkout, "model-export", "working", "export-models", prepared, output, "--id", MODEL_ID)
        actual = stages.check("model-artifacts", "validation", baseline_model_artifacts, report, output, before)
        require(tree(prepared) == before, "baseline export changed the prepared copy")
    require(tree(source) == files, "original model source changed during the arm")
    arm["model_wall_to_verified_artifact_seconds"] = perf_counter() - start
    stages.check("model-negative-control", "negative_control", model_negative_control, output, scratch / "bad-model",
                 grouped=candidate)
    arm["model_artifacts"] = {"normalized_geometry": 1, "manifest": int(MANIFEST in actual),
                              "manual_gui_omissions": 1, "files": actual}
    arm["model_endpoint"] = "artifact-only; no rendering or GUI-transform behavior tested"


def model_negative_control(output, mutated, *, grouped):
    shutil.copytree(output, mutated)
    filename = f"{MODEL_ID}.json"
    path = mutated / filename
    document = read_json(path)
    face = document["data"]["bones"][0]["cubes"][0]["faces"]["north"]
    face[:] = face[2:] + face[:2]
    write_json(path, document)
    try:
        model_artifacts(mutated, grouped=grouped)
    except ValueError as error:
        require(str(error) == f"artifact content differs: {filename}", f"unexpected model mutation failure: {error}")
    else:
        raise ValueError("model UV mutation survived")


def model_origin(files):
    return {"id": MODEL_ID, "pack_uuid": MODEL_PACK, "source": MODEL_PATH, "entry": MODEL_ENTRY,
            "source_sha256": files[MODEL_PATH]}


def baseline_model_lookup(report, probe, files):
    expected = dict(model_origin(files), reason=f"{MODEL_ENTRY}: unsupported field 'item_display_transforms'")
    require(report["status"] == "no_artifacts" and report["selected"] == [] and report["rejected"] == [expected]
            and not probe.exists(), "baseline must report the GUI transform as unsupported")


def prepare_baseline_model(source, prepared, files, receipts):
    shutil.copytree(source, prepared)
    path = prepared / MODEL_PATH
    document = read_json(path)
    omitted = document["minecraft:geometry"][0].pop("item_display_transforms")
    require(omitted == {"gui": GUI}, "baseline preparation removed an unexpected declaration")
    write_json(path, document)
    write_json(receipts / "model-omission.json", dict(model_origin(files), entry=GUI_ENTRY, reason=GUI_REASON))
    return tree(prepared)


def baseline_model_artifacts(report, output, source):
    filename = f"{MODEL_ID}.json"
    require(report["status"] == "partial" and report["rejected"] == [] and report["unmatched"] == [] and
            report["selected"] == [dict(model_origin(source), output=filename)], "baseline model export provenance differs")
    return model_artifacts(output)


def run(args):
    output = args.output.resolve()
    require(output.parent.is_dir(), "receipt parent must already exist")
    require(not output.exists(), "receipt destination already exists")
    require(not any((parent / marker).is_file() for parent in output.parents for marker in
                    ("fabric.mod.json", "src/main/resources/fabric.mod.json", RESOURCES / "fabric.mod.json")),
            "receipts must not be placed in a Fabric project")
    result = {"tool": tree(ASSETS), "benchmark_sha256": digest(Path(__file__).read_bytes()),
              "platform": platform.platform(), "python": sys.version, "gradle_cache_seed": str(args.cache),
              "java_home": os.environ.get("JAVA_HOME"), "invocation": python_module("tools.family_benchmark", *sys.argv[1:]),
              "operator": "one scripted process, no human work timed", "order": "baseline then candidate, serial",
              "cache_policy": "offline, fresh cache copy per recipe arm; positive before mutation, which reuses that arm cache",
              "toolchain": {"minecraft_java": "26.3", "fabric_loader": "0.20.1", "jdk_major": 25, "gradle": "9.8.2",
                            "gradle_max_workers": 2},
              "human_seconds": None, "summed_worker_seconds": None, "test_authoring_seconds": None,
              "test_authoring_operations_during_replay": 0, "arms": {}, "comparison": "not_completed",
              "limits": ["No Bedrock execution, parity, client GUI, animations, or other families",
                         "Existing shared test overlay staged once per project; not a measure of authoring from scratch",
                         "Run time is a single sample; OS/file caches are uncontrolled",
                         "Recipe GameTest worlds are fresh; seed not pinned because checks are independent of terrain"]}
    output.mkdir()
    setup = Stages(output / "setup", result)
    start = perf_counter()
    try:
        return replay(args, output, result, setup)
    except (ValueError, OSError, KeyError, TypeError, ET.ParseError) as error:
        result["blocker"] = str(error)
        raise
    finally:
        result["wall_seconds"] = perf_counter() - start
        write_json(output / "receipt.json", result)
        print(f"family benchmark: receipt at {output / 'receipt.json'}")


def replay(args, output, result, setup):
    with TemporaryDirectory(prefix="bedrock-port-family-") as directory:
        temp = Path(directory)
        result["scratch"] = str(temp)
        recipe, model = temp / "recipe", temp / "model"
        setup.command("build-recipe-fixture", "setup", python_module("tests.recipe_metadata_probe", "build", recipe))
        setup.check("copy-visual-fixture", "setup", shutil.copytree, ASSETS / "visual", model)
        result["input_hashes"] = {"recipe": setup.check("recipe-source", "setup", recipe_source, recipe),
                                  "model": setup.check("model-source", "setup", model_source, model)}
        for label, revision in (("baseline", BASELINE), ("candidate", args.candidate)):
            if revision is not None:
                run_arm(args, output, result, setup, temp, recipe, model, label, revision)
    result["scratch_removed"] = not temp.exists()
    completed = all(arm["status"] == "completed" for arm in result["arms"].values())
    if len(result["arms"]) == 2 and completed:
        result["comparison"] = "both_arms_completed"
    return 0 if completed else 1


def run_arm(args, output, result, setup, temp, recipe, model, label, revision):
    arm = result["arms"][label] = {"revision": revision, "checks": {}, "status": "incomplete"}
    checkout = temp / f"{label}-toolkit"
    try:
        arm["toolkit_files"] = archive_revision(setup, revision, checkout)
    except ValueError as error:
        arm["blocker"] = str(error)
        return
    work = temp / label
    work.mkdir()
    stages = Stages(output / label, arm)
    arm_start = perf_counter()
    for family, function, source in (("recipe", recipe_arm, recipe), ("model", model_arm, model)):
        family_work = work / family
        family_work.mkdir()
        files = result["input_hashes"][family]
        wall = perf_counter()
        first = len(arm["stages"])
        check = arm["checks"][family] = {"status": "incomplete"}
        try:
            require(tree(source) == files, f"{family} source differs from shared setup")
            extra = (args,) if family == "recipe" else ()
            function(stages, *extra, arm, checkout, family_work, source, files, label == "candidate")
            check["status"] = "passed"
        except (ValueError, OSError, KeyError, TypeError, ET.ParseError) as error:
            check["blocker"] = str(error)
        finally:
            try:
                require(stages.check(f"{family}-final-source-snapshot", "validation", tree, source) == files,
                        f"{family} source changed during the arm")
            except ValueError as error:
                check.update(status="incomplete", source_blocker=str(error))
            rows = arm["stages"][first:]
            totals = Counter()
            for row in rows:
                totals[row["category"]] += row["wall_seconds"]
            check.update(wall_seconds=perf_counter() - wall, stage_seconds=dict(totals),
                         subprocesses=sum("argv" in row for row in rows),
                         lookup_commands=sum("argv" in row and row["name"].endswith("-lookup") for row in rows),
                         conversion_or_export_commands=sum(row["name"] in {"convert", "model-export"} for row in rows),
                         resource_preparation_operations=sum(row["name"] == "model-manual-equivalent-preparation" for row in rows),
                         oracle_overlay_operations=sum(row["name"].endswith("-overlay") for row in rows),
                         minecraft_runs=sum(row["name"].endswith("-gametest") for row in rows))
    arm["wall_seconds"] = perf_counter() - arm_start
    if all(check["status"] == "passed" for check in arm["checks"].values()):
        arm["status"] = "completed"



def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    check = commands.add_parser("check", help="check retained evidence without writing files or starting Minecraft")
    checks = {"recipe-source": recipe_source, "recipe-artifacts": recipe_resources, "recipe-runtime": recipe_xml,
              "recipe-mutation": lambda path: recipe_xml(path, mutated=True), "model-source": model_source,
              "model-artifacts": model_artifacts}
    check.add_argument("kind", choices=checks)
    check.add_argument("path", type=Path)
    runner = commands.add_parser("run", help="record a baseline or matched replay in a fresh receipt directory")
    runner.add_argument("output", type=Path)
    runner.add_argument("--candidate", help="full candidate commit SHA in this Git repository; omit for baseline only")
    runner.add_argument("--gradle", default="gradle", help="standalone Gradle 9.8.2 launcher (gradle.bat on Windows)")
    runner.add_argument("--cache", type=lambda value: Path(value).resolve(),
                        help="trusted prewarmed Gradle home; copies only caches/ to a disposable home")
    args = parser.parse_args(argv)
    try:
        if args.action == "check":
            checks[args.kind](args.path)
            print(f"family benchmark: {args.kind} verified")
            return 0
        if args.candidate is not None:
            require(len(args.candidate) == 40 and set(args.candidate) <= set("0123456789abcdef") and
                    args.candidate != BASELINE, "candidate must be a different full commit SHA")
        return run(args)
    except (OSError, ValueError, KeyError, TypeError, ET.ParseError) as error:
        print(f"family benchmark: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
