"""Deterministic, evidence-based recommendations over a port inventory."""

from collections import Counter, defaultdict, deque
import json


_MAX_NODES = 50_000
_MAX_EDGES = 200_000
_IMPACT_PER_NODE = 4_096
_IMPACT_TOTAL = 1_000_000
_COMPATIBILITY = {"automatic": 0, "partial": 1, "manual": 2, "blocked": 3}


def _graph(inventory):
    if not isinstance(inventory, dict) or any(not isinstance(inventory.get(field), (list, tuple))
                                              for field in ("nodes", "edges")):
        raise ValueError("inventory requires node and edge sequences")
    if len(inventory["nodes"]) > _MAX_NODES:
        raise ValueError(f"node budget exceeded ({_MAX_NODES})")
    if len(inventory["edges"]) > _MAX_EDGES:
        raise ValueError(f"edge budget exceeded ({_MAX_EDGES})")

    nodes = {}
    for node in inventory["nodes"]:
        if not isinstance(node, dict) or any(not isinstance(node.get(field), str) or not node[field]
                                             for field in ("key", "family")):
            raise ValueError("node key and family must be nonempty strings")
        status = node.get("status")
        if not isinstance(status, str) or status not in _COMPATIBILITY:
            raise ValueError("invalid node status")
        key = node["key"]
        if key in nodes:
            raise ValueError(f"duplicate node key: {key!r}")
        nodes[key] = node
    nodes = dict(sorted(nodes.items()))

    adjacency = {key: set() for key in nodes}
    constraints = {"implementation": [], "advisory": [], "validation": []}
    for edge in inventory["edges"]:
        if not isinstance(edge, dict):
            raise ValueError("invalid edge record")
        source, target = edge.get("prerequisite"), edge.get("dependent")
        for endpoint in (source, target):
            if not isinstance(endpoint, str) or endpoint not in nodes:
                raise ValueError(f"unknown edge endpoint: {endpoint!r}")
        necessity, certainty, phase = (edge.get(field) for field in ("necessity", "certainty", "phase"))
        if (necessity not in ("required", "optional") or certainty not in ("proven", "uncertain")
                or phase not in ("implementation", "validation")):
            raise ValueError("invalid edge classification")
        evidence = edge.get("evidence")
        if not evidence or isinstance(evidence, str) and not evidence.strip():
            raise ValueError("edge evidence is required")
        try:
            canonical = json.dumps(evidence, sort_keys=True, allow_nan=False, separators=(",", ":"))
        except (TypeError, ValueError, RecursionError) as error:
            raise ValueError("edge evidence must be JSON data") from error
        if phase == "validation":
            group = "validation"
        elif necessity == "required" and certainty == "proven":
            group = "implementation"
            adjacency[source].add(target)
        else:
            group = "advisory"
        constraints[group].append((source, target, necessity, certainty, phase, canonical))

    for group, records in constraints.items():
        constraints[group] = [
            {"prerequisite": source, "dependent": target, "necessity": necessity,
             "certainty": certainty, "phase": phase, "evidence": json.loads(evidence)}
            for source, target, necessity, certainty, phase, evidence in sorted(records)
        ]
    return nodes, {key: sorted(targets) for key, targets in adjacency.items()}, constraints


def _components(adjacency):
    """Iterative Tarjan: DFS frames and unassigned SCC members have separate stacks."""
    index, low, active, stack = {}, {}, set(), []

    def enter(key):
        index[key] = low[key] = len(index)
        active.add(key)
        stack.append(key)
        return key, iter(adjacency[key])

    for root in adjacency:
        if root in index:
            continue
        frames = [enter(root)]
        while frames:
            key, targets = frames[-1]
            target = next(targets, None)
            if target is not None:
                if target not in index:
                    frames.append(enter(target))
                elif target in active:
                    low[key] = min(low[key], index[target])
                continue

            frames.pop()
            if frames:
                parent = frames[-1][0]
                low[parent] = min(low[parent], low[key])
            if low[key] == index[key]:
                members = []
                while True:
                    member = stack.pop()
                    active.remove(member)
                    members.append(member)
                    if member == key:
                        break
                yield sorted(members)


def _holds(nodes, adjacency):
    component_of, cycles, reasons = {}, {}, {}
    for members in _components(adjacency):
        head = members[0]
        component_of.update((member, head) for member in members)
        if len(members) > 1 or head in adjacency[head]:
            cycles[head] = members
            reasons[head] = "cycle"
        elif nodes[head]["status"] == "blocked":
            reasons[head] = "blocked"

    outgoing = {head: set() for head in component_of.values()}
    for source, targets in adjacency.items():
        head = component_of[source]
        outgoing[head].update(component_of[target] for target in targets if component_of[target] != head)

    pending = deque(reasons)
    while pending:
        for target in outgoing[pending.popleft()]:
            if target not in reasons:
                reasons[target] = "upstream"
                pending.append(target)
    waiting_on = defaultdict(list)
    for head in sorted(reasons):
        for target in outgoing[head]:
            waiting_on[target].append(head)
    held = {head: {"reason": reasons[head], "waiting_on": waiting_on[head]} for head in sorted(reasons)}
    return dict(sorted(cycles.items())), held, {key for key, head in component_of.items() if head in held}


def _frontiers(adjacency):
    """Kahn waves: compute unlocks against the unchanged start-of-wave indegrees."""
    indegree = dict.fromkeys(adjacency, 0)
    for targets in adjacency.values():
        for target in targets:
            indegree[target] += 1
    ready = [key for key, degree in indegree.items() if degree == 0]
    waves, unlocks = [], {}
    while ready:
        waves.append(ready)
        following = []
        for key in ready:
            unlocks[key] = sum(indegree[target] == 1 for target in adjacency[key])
        for key in ready:
            for target in adjacency[key]:
                indegree[target] -= 1
                if indegree[target] == 0:
                    following.append(target)
        ready = following
    return waves, unlocks


def _impact(adjacency, waves):
    """Count distinct reachable keys with bounded edge visits and one temporary set."""
    impact, remaining = {}, _IMPACT_TOTAL
    # Score later waves first: short subgraphs can be measured before deep ones
    # exhaust the total budget. Use key order within each wave, independent of ranking.
    for wave in reversed(waves):
        for key in sorted(wave):
            targets = adjacency[key]
            degree = len(targets)
            limit = min(_IMPACT_PER_NODE, remaining)
            if degree >= limit or not degree:
                impact[key] = {"count": degree, "exact": not degree}
                continue
            seen = set(targets)
            frames = [iter(adjacency[target]) for target in reversed(targets)]
            scans = degree
            while frames and scans < limit:
                target = next(frames[-1], None)
                if target is None:
                    frames.pop()
                    continue
                scans += 1
                if target not in seen:
                    seen.add(target)
                    frames.append(iter(adjacency[target]))
            remaining -= scans
            impact[key] = {"count": len(seen), "exact": not frames}
    return impact


def plan_inventory(inventory, existing=(), priority="impact") -> dict:
    """Recommend work without changing the inventory or asserting fidelity.

    Only evidenced required/proven/implementation edges constrain Kahn
    ``frontiers``. Each frontier assumes completion of the previous ones and
    permits parallel work with respect to those edges only. Other edges remain
    in ``constraints`` (advisory implementation or validation). Validation is
    not dispatched by these waves. A strong host match changes the work action
    to review/validate existing, not to completed: it retains its dependencies,
    validation constraints and any hold. Unknown observation keys are ignored.

    ``cycles`` maps each cyclic SCC's smallest key to its members. ``held``
    identifies unscheduled components by the same convention (singletons use
    their own key); ``waiting_on`` lists their direct held predecessor components.
    ``work`` is keyed by source key: status is inventory compatibility, while
    action describes the recommended work, not its completion or readiness.
    ``implementation_families`` groups schedulable implementation keys only;
    intersect a group with a frontier for a concurrent batch candidate.

    ``impact`` priority sorts each wave by descending distinct schedulable
    downstream reach, then immediate unlocks (dependents with this key as the
    sole remaining prerequisite at wave start), then number of implementation
    candidates in the same family/wave, then inventory compatibility
    (automatic, partial, manual), then family and key. Reach is potential
    impact, not work unlocked by this key alone. ``family`` orders by family
    then key; ``lexical`` orders by key. No effort or duration is inferred:
    inventory compatibility is not an implementation or validation estimate.

    Inputs above 50,000 nodes, 200,000 edges or 50,000 host observations raise
    ValueError. Reach scoring uses up to 4,096 edge visits per traversal and
    1,000,000 total; ``exact: false`` means the count is only a lower bound.
    These limits never truncate readiness or cycle analysis. Held work has no
    impact score and no recommendation is an execution or optimality guarantee.
    """
    if priority not in ("impact", "family", "lexical"):
        raise ValueError(f"unknown schedule priority: {priority!r}")
    nodes, adjacency, constraints = _graph(inventory)
    observed = set()
    if isinstance(existing, str):
        raise ValueError("existing must be an iterable of source keys, not a string")
    for count, key in enumerate(existing, 1):
        if count > _MAX_NODES:
            raise ValueError(f"existing-key budget exceeded ({_MAX_NODES})")
        if not isinstance(key, str) or not key:
            raise ValueError("existing keys must be nonempty strings")
        if key in nodes:
            observed.add(key)

    cycles, held, excluded = _holds(nodes, adjacency)
    runnable = {key: [target for target in targets if target not in excluded]
                for key, targets in adjacency.items() if key not in excluded}
    waves, unlocks = _frontiers(runnable)
    impact = _impact(runnable, waves)
    work, families = {}, defaultdict(list)
    for key, node in nodes.items():
        family, status = node["family"], node["status"]
        if key in observed:
            action = "review_validate_existing"
        elif status == "blocked":
            action = "resolve_blocker"
        else:
            action = "implement"
            if key in runnable:
                families[family].append(key)
        job = work[key] = {"family": family, "status": status, "action": action}
        if key in runnable:
            job.update(direct_unlocks=unlocks[key], impact=impact[key])

    for wave in waves:
        if priority == "lexical":
            wave.sort()
        elif priority == "family":
            wave.sort(key=lambda key: (nodes[key]["family"], key))
        else:
            reuse = Counter(nodes[key]["family"] for key in wave if key not in observed)
            wave.sort(key=lambda key: (-impact[key]["count"], -unlocks[key],
                                       -reuse[nodes[key]["family"]] if key not in observed else 0,
                                       _COMPATIBILITY[nodes[key]["status"]], nodes[key]["family"], key))
    return {"priority": priority, "frontiers": waves, "work": work, "cycles": cycles, "held": held,
            "constraints": constraints, "implementation_families": dict(sorted(families.items()))}
