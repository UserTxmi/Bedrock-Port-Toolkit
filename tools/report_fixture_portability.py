"""Report conservative static non-emission causes for an authored Bedrock fixture.

Run from the repository root: python -B -m tools.report_fixture_portability INPUT
Only the three public read-only JSON commands are used. No projects or native
tests are run. Denominator: legacy inspect entries with status "unsupported",
including manual entries with no planned output; unified-only nodes are separate.
"""
import argparse
from collections import Counter, defaultdict, deque
import json
import subprocess
import sys


def _identity(row, kind_field):
    return row.get("pack_uuid"), row.get("source"), row.get(kind_field), row.get("id")


def _proven_implementation(relation):
    return (relation["necessity"], relation["certainty"], relation["phase"]) == (
        "required", "proven", "implementation")


def _item_reference(reason):
    # Match the complete, known converter diagnostic. Do not infer causality
    # from a mention of an ID or from an arbitrary graph neighbor.
    if not isinstance(reason, str):
        return None
    for prefix in ("unresolved item: ", "unresolved recipe item: "):
        if reason.startswith(prefix):
            return reason[len(prefix):] or None
    return None


def _direct_reason(legacy, requirements):
    reason = legacy.get("reason")
    if reason == "truncated NBT":
        return "invalid_structure_input"
    if isinstance(reason, str) and reason.startswith("unsupported components: "):
        return "unsupported_components"
    dependencies = {
        dependency["id"] for dependency in legacy.get("data", {}).get("dependencies", [])
        if dependency.get("status") == "missing" and isinstance(dependency.get("id"), str)
    }
    if any(r["resolution"] == "missing" and r["target"] in dependencies for r in requirements):
        return "missing_declaration"
    return None


def build_report(legacy, inventory, plan):
    """Reconcile same-input public JSON without making inference from display IDs."""
    nodes = inventory["nodes"]
    by_key = {node["key"]: node for node in nodes}
    by_identity = defaultdict(list)
    for node in nodes:
        by_identity[_identity(node, "kind")].append(node)

    direct_requirements = defaultdict(list)
    for requirement in inventory["requirements"]:
        if "dependent" in requirement and _proven_implementation(requirement):
            direct_requirements[requirement["dependent"]].append(requirement)

    # A source-reference edge corroborates a stated failing ID. A required
    # atlas edge or an advisory/validation edge cannot establish this.
    incoming = defaultdict(lambda: defaultdict(set))
    for edge in inventory["edges"]:
        evidence = edge["evidence"]
        if (_proven_implementation(edge) and evidence.get("kind") == "source_reference"
                and isinstance(evidence.get("value"), str)):
            field = evidence.get("field")
            incoming[edge["dependent"], evidence["value"]][edge["prerequisite"]].update(
                [field] if isinstance(field, str) else [])

    legacy_counts = Counter(_identity(row, "type") for row in legacy["entries"])
    excluded = [row for row in legacy["entries"] if row["status"] == "unsupported"]
    findings, matched, known_roots = [], {}, deque()
    for row in excluded:
        identity = _identity(row, "type")
        uuid, source, kind, identifier = identity
        finding = {
            "pack_uuid": uuid, "source": source, "type": kind, "id": identifier,
            "compatibility": row["compatibility"], "converter_reason": row.get("reason"),
            "attribution": "unknown", "attribution_basis": "no_unique_non_emitting_node",
            "node_key": None,
        }
        findings.append(finding)
        candidates = by_identity[identity]
        if legacy_counts[identity] != 1 or len(candidates) != 1:
            continue
        node = candidates[0]
        if node["emission"] != "not_planned":
            continue
        key = node["key"]
        requirements = direct_requirements[key]
        matched[key] = finding
        finding.update(node_key=key, unified_status=node["status"], unified_reason=node.get("reason"),
                       required_requirements=requirements, plan_hold=plan["held"].get(key),
                       attribution_basis="no_corroborated_cause")
        reason = _direct_reason(row, requirements)
        if reason:
            finding.update(attribution="direct", attribution_basis=reason)
            known_roots.append(key)

    # For a dependent failure, require the report to name the offending ID and
    # the graph to name exactly one provider. Filter uniqueness before checking
    # non-emission so that a second apparently viable provider cannot be hidden.
    pending = defaultdict(list)
    for key, finding in matched.items():
        target = _item_reference(finding["converter_reason"])
        if not target or finding["attribution"] != "unknown":
            continue
        providers = {provider: fields for provider, fields in incoming[key, target].items()
                     if provider in by_key and by_key[provider].get("id") == target}
        if len(providers) == 1:
            provider, fields = next(iter(providers.items()))
            if provider in matched and provider != key:
                pending[provider].append((key, target, sorted(fields)))

    # Propagate only from established roots. Cycles, disconnected chains and
    # chains with unknown causes stay unknown, with O(nodes + edges) work.
    while known_roots:
        provider = known_roots.popleft()
        root = matched[provider].get("dependency", {}).get("root_node_key", provider)
        for key, target, fields in pending[provider]:
            matched[key].update(
                attribution="dependent", attribution_basis="reported_id_with_proven_required_implementation_edge",
                dependency={"prerequisite_node_key": provider, "root_node_key": root,
                            "referenced_id": target, "evidence_fields": fields},
            )
            known_roots.append(key)

    counts = Counter(finding["attribution"] for finding in findings)
    emissions = Counter(node["emission"] for node in nodes)
    return {
        "schema_version": 1,
        "validation": {"static": "inspected", "generated": "not_run", "native": "not_run", "parity": "not_verified"},
        "counts": {"legacy_no_emission_entries": len(findings),
                   **{kind: counts[kind] for kind in ("direct", "dependent", "unknown")}},
        "unified_emission_counts": dict(emissions),
        "unified_not_planned_without_unique_finding": emissions["not_planned"] - len(matched),
        "findings": findings,
    }


def _json_command(*args):
    output = subprocess.run([sys.executable, "-B", "-m", "bedrock_port", *args],
                            capture_output=True, text=True, encoding="utf-8", check=False)
    if output.returncode:
        raise ValueError(output.stderr.strip() or f"{args[0]} exited {output.returncode}")
    document = json.loads(output.stdout)
    if not isinstance(document, dict):
        raise ValueError(f"{args[0]} did not return a JSON object")
    return document


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Explain non-emission in an authored fixture using static CLI evidence only.",
        epilog="Use a stable input. The tool does not convert packages, run Gradle, "
               "modify files, or verify Minecraft parity. It writes JSON to stdout.")
    parser.add_argument("input", help="unpacked fixture or .mcaddon/.mcpack archive")
    args = parser.parse_args(argv)
    try:
        report = build_report(
            _json_command("inspect", "--", args.input),
            _json_command("inspect", "--unified", "--details", "--", args.input),
            _json_command("plan-port", "--details", "--", args.input),
        )
    except (KeyError, OSError, TypeError, UnicodeError, ValueError) as error:
        parser.exit(2, f"{parser.prog}: {error}\n")
    print(json.dumps(report, ensure_ascii=True, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
