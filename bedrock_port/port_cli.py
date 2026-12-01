"""Read-only CLI views over the unified source, scheduling, and host analyzers."""

from collections import Counter

from .capabilities import INVENTORY_LIMITS, SCHEDULE_LIMITS, capability_report
from .reader import InputError


def _view_options(parser):
    parser.add_argument("--details", action="store_true", help="include full evidence and stable source keys")
    parser.add_argument("--family", metavar="FAMILY", help="select an exact source family in the output only")


def configure_port_commands(commands, inspect):
    inspect.add_argument("--unified", action="store_true",
                         help="show a compact unified JSON inventory including read-only shape candidates when evidenced")
    _view_options(inspect)

    capabilities = commands.add_parser("capabilities", help="list command syntax and technical limits as JSON",
                                       allow_abbrev=False)
    capabilities.add_argument("--family", metavar="FAMILY", help="select an exact capability family")
    plan = commands.add_parser("plan-port", help="recommend an order of porting work as JSON", allow_abbrev=False,
                               description="Show porting work and evidenced shape candidates as JSON. "
                                           "Shape candidates are read-only and do not establish parity or authorize emission.")
    plan.add_argument("input", help="directory or ZIP-based Bedrock archive")
    plan.add_argument("--project", metavar="HOST", help="existing Fabric project to consider without modifying it")
    plan.add_argument("--priority", choices=("impact", "family", "lexical"), default="impact",
                      help="rank within each ready wave (default: impact)")
    _view_options(plan)
    compare = commands.add_parser("compare-project", help="report static evidence in an existing Fabric project as JSON",
                                  allow_abbrev=False)
    compare.add_argument("input", help="directory or ZIP-based Bedrock archive")
    compare.add_argument("host", help="existing Fabric project root")
    _view_options(compare)


def _select(records, family):
    return {row["key"] for row in records if family is None or row["family"] == family}


def _select_requirements(requirements, selected):
    # Pack-level requirements have no node; retain them in each family view.
    return [row for row in requirements if "dependent" not in row or row["dependent"] in selected]


def _shape_candidates(report, nodes, selected):
    candidates = [node["shape_candidate"] for node in nodes
                  if node["key"] in selected and "shape_candidate" in node]
    if candidates:
        report["shape_candidates"] = candidates
    return report


def _inventory_view(inventory, selected, family, details):
    nodes = [row for row in inventory["nodes"] if row["key"] in selected]
    edges = [edge for edge in inventory["edges"]
             if edge["prerequisite"] in selected or edge["dependent"] in selected]
    requirements = _select_requirements(inventory["requirements"], selected)
    packs = inventory["packs"]
    report = {"family": family, "limitations": [INVENTORY_LIMITS],
              "metrics": {group: counts for group, counts in inventory["metrics"].items()
                          if family is None or family == group},
              "summary": {"nodes": len(nodes), "edges": len(edges), "packs": len(packs),
                          "packs_with_issues": sum(bool(pack["issues"]) for pack in packs),
                          "nodes_with_limitations": sum(bool(node.get("limitations")) for node in nodes),
                          "requirements": Counter(row["resolution"] for row in requirements)}}
    fields = {"nodes": nodes, "edges": edges, "packs": packs, "requirements": requirements}
    if details:
        report.update(fields)
    else:
        report["omitted"] = {name: len(value) for name, value in fields.items()}
    return _shape_candidates(report, nodes, selected)


def _comparison_summary(comparison, selected):
    summary = dict.fromkeys(comparison["summary"], 0)
    summary.update(Counter(row["status"] for row in comparison["observations"] if row["key"] in selected))
    return summary


def _comparison_view(comparison, selected, family, details):
    summary = _comparison_summary(comparison, selected)
    report = {"family": family, "summary": summary, "scan_limits": comparison["scan_limits"]}
    fields = {name: [key for key in comparison[name] if key in selected]
              for name in ("existing_keys", "pending_keys", "conflict_keys")}
    fields["observations"] = [row for row in comparison["observations"] if row["key"] in selected]
    if details:
        report.update(fields, host=comparison["host"])
    else:
        report["omitted"] = {name: len(values) for name, values in fields.items()}
        report["omitted"]["host"] = len(comparison["host"])
    return report


def _plan(inventory, comparison, priority):
    from .port_schedule import plan_inventory

    conflicts = set(comparison["conflict_keys"]) if comparison else set()
    # Use the planner's blocker propagation; don't remove conflicted nodes or
    # edges, and don't turn an observed registration into completed work.
    planning_input = inventory
    if conflicts:
        planning_input = {**inventory, "nodes": [dict(node, status="blocked") if node["key"] in conflicts else node
                                                 for node in inventory["nodes"]]}
    try:
        schedule = plan_inventory(planning_input, comparison["existing_keys"] if comparison else (), priority)
    except ValueError as exc:
        raise InputError(str(exc)) from exc
    for node in inventory["nodes"]:
        key = node["key"]
        if key in conflicts:
            schedule["work"][key].update(status=node["status"], action="resolve_project_conflict")
            hold = schedule["held"].get(key)
            if hold and hold["reason"] == "blocked":
                hold["reason"] = "host_conflict"
    return schedule


def _plan_view(schedule, requirements, selected, family, details, comparison):
    requirements = _select_requirements(requirements, selected)
    work = {key: row for key, row in schedule["work"].items() if key in selected}
    waves = [[key for key in wave if key in selected] for wave in schedule["frontiers"]]
    cycles = {head: members for head, members in schedule["cycles"].items() if selected.intersection(members)}
    held = {head: row for head, row in schedule["held"].items() if head in selected or head in cycles}
    constraints = {group: [edge for edge in edges if edge["prerequisite"] in selected or edge["dependent"] in selected]
                   for group, edges in schedule["constraints"].items()}
    batches = {group: members for group, members in schedule["implementation_families"].items()
               if family is None or family == group}
    report = {"family": family, "priority": schedule["priority"], "limitations": [INVENTORY_LIMITS, SCHEDULE_LIMITS],
              "summary": {"work": len(work), "actions": Counter(row["action"] for row in work.values()),
                          "held_components": len(held), "hold_reasons": Counter(row["reason"] for row in held.values()),
                          "cycles": len(cycles), "scheduled": sum(map(len, waves)), "frontiers": len(waves),
                          "requirements": Counter(row["resolution"] for row in requirements),
                          "inexact_impact": sum(not row["impact"]["exact"] for row in work.values() if "impact" in row)}}
    fields = {"work": work, "frontiers": waves, "cycles": cycles, "held": held, "requirements": requirements,
              "constraints": constraints, "implementation_families": batches}
    if comparison:
        report["project"] = {"summary": _comparison_summary(comparison, selected),
                             "scan_limits": comparison["scan_limits"]}
        fields["conflict_keys"] = [key for key in comparison["conflict_keys"] if key in selected]
    if details:
        report.update(fields)
    else:
        report["omitted"] = {name: len(value) for name, value in fields.items()}
        report["omitted"]["constraints"] = {group: len(edges) for group, edges in constraints.items()}
    return report


def port_report(args):
    if args.command == "capabilities":
        return capability_report(args.family)

    from .port_inventory import unified_inventory

    inventory = unified_inventory(args.input)
    selected = _select(inventory["nodes"], args.family)
    if args.command == "inspect":
        return _inventory_view(inventory, selected, args.family, args.details)

    host = args.host if args.command == "compare-project" else args.project
    comparison = None
    if host is not None:
        from .port_compare import compare_inventory

        comparison = compare_inventory(inventory, host)
    if args.command == "compare-project":
        return _comparison_view(comparison, selected, args.family, args.details)
    schedule = _plan(inventory, comparison, args.priority)
    report = _plan_view(schedule, inventory["requirements"], selected, args.family, args.details, comparison)
    return _shape_candidates(report, inventory["nodes"], selected)
