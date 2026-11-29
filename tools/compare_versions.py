"""Compare Bedrock Port conversion reports from two private, local source trees."""
import argparse
from collections import Counter
import json
from pathlib import Path
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

from bedrock_port.reader import InputError, read_addon, read_json


_CATEGORIES = ("automatic", "manual", "unsupported")
_ABSENT = ("unsupported", False)
# Explicitly select the checkout instead of relying on cwd-based lookup or site packages.
_CHECKOUT_CLI = """
from importlib.util import find_spec
from pathlib import Path
from runpy import run_module
import sys

checkout = Path(sys.argv.pop(1))
sys.path.insert(0, str(checkout))
for name, filename in (("bedrock_port", "__init__.py"), ("bedrock_port.__main__", "__main__.py")):
    spec = find_spec(name)
    expected = checkout / "bedrock_port" / filename
    if spec is None or spec.origin is None or Path(spec.origin).resolve() != expected:
        sys.exit("bedrock_port CLI must be loaded from the selected checkout")
run_module("bedrock_port.__main__", run_name="__main__", alter_sys=True)
"""


def _structure_sources(source):
    # Use the same pack-qualified source paths as the CLI, including nested packs.
    structures = set()
    for pack in read_addon(source):
        if pack.kind == "data":
            prefix = "" if pack.source == "." else pack.source + ("" if pack.source.endswith("!") else "/")
            structures.update((pack.uuid, prefix + path) for path in pack.files
                              if path.startswith("structures/") and path.lower().endswith(".mcstructure"))
    return structures


def _report_entries(report):
    try:
        rows, emitted = report["inventory"]["entries"], report["emitted"]
    except (KeyError, TypeError):
        raise ValueError("invalid convert report shape") from None
    if not isinstance(rows, list) or not isinstance(emitted, list):
        raise ValueError("invalid convert report shape")

    entries, planned = {}, Counter()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("invalid inventory entry")
        pack_uuid, source = row.get("pack_uuid"), row.get("source")
        category, status = row.get("compatibility"), row.get("status")
        if (not isinstance(pack_uuid, str) or not pack_uuid or not isinstance(source, str) or not source
                or category not in _CATEGORIES or status not in ("planned", "unsupported")):
            raise ValueError("invalid inventory entry")
        unit = pack_uuid, source
        if unit in entries:
            raise ValueError("duplicate inventory source")
        generated = status == "planned"
        if (category == "automatic" and not generated) or (category == "unsupported" and generated):
            raise ValueError("inconsistent inventory compatibility and status")
        entries[unit] = category, generated
        if generated:
            planned[_emission_key(row)] += 1
    if planned != Counter(_emission_key(row) for row in emitted):
        raise ValueError("emitted records do not match planned entries")
    return entries


def _emission_key(row):
    if (not isinstance(row, dict) or not isinstance(row.get("type"), str)
            or (row.get("id") is not None and not isinstance(row["id"], str))):
        raise ValueError("invalid emission record")
    return row["type"], row.get("id")


def _convert(checkout, source):
    with TemporaryDirectory(prefix="bedrock-port-compare-") as scratch:
        command = [sys.executable, "-I", "-S", "-B", "-c", _CHECKOUT_CLI, str(checkout),
                   "convert", str(source), str(Path(scratch) / "project")]
        start = perf_counter()
        try:
            result = subprocess.run(command, cwd=checkout, capture_output=True, stdin=subprocess.DEVNULL)
        except OSError:
            raise ValueError("could not launch convert") from None
        elapsed = perf_counter() - start
        if result.returncode:
            # Child diagnostics and raw reports may contain private source details.
            raise ValueError(f"convert exited with code {result.returncode}")
        try:
            report = read_json(result.stdout)
        except InputError:
            raise ValueError("invalid convert JSON report") from None
        return _report_entries(report), elapsed


def _metrics(entries, units):
    rows = [entries.get(unit, _ABSENT) for unit in units]
    counts = Counter(category for category, _ in rows)
    total = len(rows)
    return {**{category: counts[category] for category in _CATEGORIES}, "total": total,
            "emitted": sum(emitted for _, emitted in rows),
            "automatic_coverage_percent": 100 * counts["automatic"] / total if total else None}


def _delta(baseline, candidate):
    coverage = "automatic_coverage_percent"
    return {**{key: candidate[key] - baseline[key] for key in (*_CATEGORIES, "total", "emitted")},
            "automatic_coverage_percentage_points": (
                candidate[coverage] - baseline[coverage] if baseline[coverage] is not None else None)}


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Compare local Bedrock Port versions on the same add-on without keeping generated projects.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""From the toolkit checkout containing this tool, run for example:
  python -B -m tools.compare_versions ADDON --baseline OLD_DIR --baseline-id v0.2.0 --candidate NEW_DIR --candidate-id COMMIT --runs 3

Supply separate trusted source trees (e.g. an extracted v0.2.0 git archive and
candidate checkout) and keep them and the input unchanged for the whole run.
Version IDs are labels supplied by the caller; use exact revisions where possible.
The JSON invocation is an argv list to replay from this tool's checkout.

Both versions use the same content units: the union of inventory entries and
all data-pack structures/*.mcstructure files (including subdirectories), keyed
by pack UUID and source path. Missing units count as unsupported. Each version
reports counts for all_content
and the structures subset, plus automatic coverage (%) or null for an empty
scope. Emitted counts include partial conversions and imply neither verified
placement/fidelity nor world generation. Timing is the median wall-clock time
of the full convert subprocess, not a build or Minecraft run. Delta values are
candidate minus baseline; coverage deltas are in percentage points.""",
    )
    parser.add_argument("input", type=Path, help="read-only unpacked add-on or ZIP-based archive")
    parser.add_argument("--baseline", required=True, type=Path, help="baseline source directory")
    parser.add_argument("--baseline-id", required=True, help="baseline revision label")
    parser.add_argument("--candidate", required=True, type=Path, help="candidate source directory")
    parser.add_argument("--candidate-id", required=True, help="candidate revision label")
    parser.add_argument("--runs", type=int, default=3, help="number of conversions per version (default: 3)")
    args = parser.parse_args(argv)
    if args.runs < 1:
        parser.error("--runs must be positive")

    sides = ("baseline", "candidate")
    identifiers = {side: getattr(args, f"{side}_id") for side in sides}
    try:
        # Keep the final input path component intact so the reader can reject links.
        source = args.input.absolute()
        checkouts = {side: getattr(args, side).resolve() for side in sides}
        if checkouts["baseline"] == checkouts["candidate"]:
            raise ValueError("baseline and candidate source directories must be distinct")
        for side, checkout in checkouts.items():
            if not (checkout / "bedrock_port" / "__main__.py").is_file():
                raise ValueError(f"{side} directory does not contain the bedrock_port CLI")
        structures = _structure_sources(source)
        entries, times = {}, {side: [] for side in sides}
        for run in range(1, args.runs + 1):
            for side, checkout in checkouts.items():
                try:
                    inventory, elapsed = _convert(checkout, source)
                    if side in entries and entries[side] != inventory:
                        raise ValueError("conversion metrics changed between runs")
                except (ValueError, OSError) as exc:
                    raise ValueError(f"{side} run {run}: {exc}") from None
                entries[side] = inventory
                times[side].append(elapsed)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    scopes = {"all_content": structures | entries["baseline"].keys() | entries["candidate"].keys(),
              "structures": structures}
    invocation = [sys.executable, "-B", "-m", "tools.compare_versions", str(source)]
    for side in sides:
        invocation.extend((f"--{side}", str(checkouts[side]), f"--{side}-id", identifiers[side]))
    invocation.extend(("--runs", str(args.runs)))
    result = {"invocation": invocation, "runs": args.runs}
    for side in sides:
        result[side] = {"id": identifiers[side], "median_conversion_seconds": median(times[side]),
                        **{scope: _metrics(entries[side], units) for scope, units in scopes.items()}}
    baseline, candidate = result["baseline"], result["candidate"]
    result["delta"] = {"median_conversion_seconds": (candidate["median_conversion_seconds"]
                                                      - baseline["median_conversion_seconds"]),
                       **{scope: _delta(baseline[scope], candidate[scope]) for scope in scopes}}
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
