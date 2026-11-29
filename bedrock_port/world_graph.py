"""Resolve required configured-feature references before admitting Java plans."""
from collections import defaultdict
from dataclasses import replace
from graphlib import CycleError, TopologicalSorter
from math import prod

from .template_placement import TemplatePlacementPlan
from .world_composition import AGGREGATE, SCATTER, WEIGHTED


# Bounds per execution root. Template searches consume weighted invocations
# in the same budget as ordinary features, not a separate budget per child.
MAX_FEATURE_DEPTH = 32
MAX_FEATURE_WORK = 65_536
DEPTH_REASON = f"configured feature depth exceeds {MAX_FEATURE_DEPTH}"
WORK_REASON = f"configured feature work exceeds {MAX_FEATURE_WORK} invocations per decoration origin"
_EXPANSION_REASON = f"configured feature expansion exceeds {MAX_FEATURE_WORK} references"
_CYCLE_REASON = "cyclic configured feature dependency"


class FeatureGraph:
    def __init__(self, definitions, entries, indices, closures):
        self.entries = entries
        self.registry = defaultdict(list)
        self.causes, self.depth, self.work, self.expansion = {}, {}, {}, {}
        for index in indices:
            entry = entries[index]
            if entry.id is not None:
                self.registry[entry.id].append(index)

        pending, edges = TopologicalSorter(), {}
        for index in indices:
            entry = entries[index]
            if entry.reason is not None:
                continue
            allowed = closures[entry.pack_uuid]
            # Only syntactically valid candidates have outgoing edges. Missing or
            # inaccessible children are terminal failures, not foreign graph nodes.
            edges[index] = {ref: self._registration(ref, allowed)
                            for ref in entry.data.get("dependencies", ())}
            pending.add(index, *(target for target, _ in edges[index].values()
                                 if target is not None and entries[target].reason is None))

        try:
            pending.prepare()
        except CycleError:
            # The sorter still yields every node that doesn't require a cycle.
            pass
        while pending.is_active():
            for index in pending.get_ready():
                self._finish(index, definitions[index].body, edges.pop(index))
                pending.done(index)
        for index in edges:
            self._reject(index, _CYCLE_REASON)

    def _registration(self, identifier, allowed):
        candidates = self.registry.get(identifier, ())
        visible = [index for index in candidates if self.entries[index].pack_uuid in allowed]
        if not visible:
            return None, "not visible through manifest dependencies" if candidates else None
        if len(visible) > 1:
            reasons = {self.entries[index].reason for index in visible}
            return None, reasons.pop() if len(reasons) == 1 and None not in reasons else "ambiguous registration"
        return visible[0], None

    def _reject(self, index, reason, *, cause=None):
        entry = self.entries[index]
        plan = replace(entry.world_feature, status="manual", reason=reason, configured_feature=None,
                       runtime=None, limitations=())
        self.entries[index] = replace(entry, reason=reason, world_feature=plan, manual=True,
                                      limitations=(), data={**entry.data, "emission": "not_planned"})
        # Retain the terminal diagnostic once rather than nesting a chain of
        # reasons in every ancestor. Direct dependency IDs remain in entry data.
        self.causes[index] = cause or reason

    def _finish(self, index, body, children):
        entry = self.entries[index]
        for ref, (target, problem) in children.items():
            if target is not None:
                if self.entries[target].reason is None:
                    continue
                problem = self.causes.get(target, self.entries[target].reason)
            reason = f"unresolved configured feature: {ref}"
            if problem:
                reason += f" ({problem})"
            self._reject(index, reason, cause=problem if target is not None else None)
            return

        targets = [target for target, _ in children.values()]
        depth = 1 + max((self.depth[target] for target in targets), default=0)
        work = expansion = 1
        if isinstance(entry.world_feature, TemplatePlacementPlan):
            config = entry.world_feature.configured_feature
            radius = config.get("adjustment_radius", 0)
            # Bound footprint scans across the enclosing search square; the
            # runtime only tests sites inside its circular radius.
            work = prod(config["size"]) * (2 * radius + 1) ** 2
        if targets:
            kind = entry.data["source_type"]
            # Controls and child IDs were validated by the composition planner.
            # Java can enumerate all subfeatures (including repeated weighted
            # choices) while sorting, even when it places only one at runtime.
            if kind == SCATTER:
                target, = targets
                work += body.get("distribution", body)["iterations"] * self.work[target]
                expansion += self.expansion[target]
            else:
                refs = (option[0] for option in body["features"]) if kind == WEIGHTED else body["features"]
                occurrences = [children[ref][0] for ref in refs]
                expansion += sum(self.expansion[target] for target in occurrences)
                work += (sum(self.work[target] for target in occurrences) if kind == AGGREGATE
                         else max(self.work[target] for target in targets))
        if depth > MAX_FEATURE_DEPTH:
            self._reject(index, DEPTH_REASON)
            return
        if work > MAX_FEATURE_WORK:
            self._reject(index, WORK_REASON)
            return
        if expansion > MAX_FEATURE_WORK:
            self._reject(index, _EXPANSION_REASON)
            return
        self.depth[index], self.work[index], self.expansion[index] = depth, work, expansion
        if targets:
            limitations = tuple(dict.fromkeys((*entry.limitations, *(
                text for target in targets for text in self.entries[target].limitations
            ))))
            self.entries[index] = replace(entry, manual=bool(limitations), limitations=limitations,
                                          world_feature=replace(entry.world_feature, limitations=limitations))

    def resolve(self, identifier, allowed):
        index, problem = self._registration(identifier, allowed)
        if index is None:
            return None, 0, problem
        entry = self.entries[index]
        if entry.reason is not None:
            return None, 0, self.causes.get(index, entry.reason)
        return entry, self.work[index], None
