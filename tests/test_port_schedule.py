import copy
import json
import random
import unittest

from bedrock_port.port_schedule import plan_inventory


def node(key, family="item", status="automatic"):
    return {"key": key, "family": family, "status": status, "path": key + ".json"}


def edge(prerequisite, dependent, necessity="required", certainty="proven",
         phase="implementation", evidence="source reference"):
    return {"prerequisite": prerequisite, "dependent": dependent,
            "necessity": necessity, "certainty": certainty, "phase": phase,
            "evidence": evidence}


class PortScheduleTests(unittest.TestCase):
    def plan(self, nodes, edges=(), **options):
        inventory = {"nodes": list(nodes), "edges": list(edges)}
        before = copy.deepcopy(inventory)
        try:
            return plan_inventory(inventory, **options)
        finally:
            self.assertEqual(inventory, before)

    def test_diamond_counts_each_dependent_once_and_never_releases_join_early(self):
        links = [edge("a", "b"), edge("a", "b", evidence="second reference"),
                 edge("a", "c"), edge("b", "d"), edge("c", "d"), edge("d", "e")]
        plan = self.plan(map(node, "abcde"), links)
        self.assertEqual(plan["frontiers"], [["a"], ["b", "c"], ["d"], ["e"]])
        self.assertEqual(plan["held"], {})
        self.assertCountEqual(plan["constraints"]["implementation"], links)
        self.assertEqual({key: (work["direct_unlocks"], work["impact"])
                          for key, work in plan["work"].items()}, {
            "a": (2, {"count": 4, "exact": True}),
            "b": (0, {"count": 2, "exact": True}),
            "c": (0, {"count": 2, "exact": True}),
            "d": (1, {"count": 1, "exact": True}),
            "e": (0, {"count": 0, "exact": True}),
        })

    def test_kahn_frontier_waits_for_all_prior_waves_despite_priority(self):
        links = [edge("a", "b"), edge("b", "c"), edge("c", "join"), edge("z", "join"),
                 edge("join", "leaf")]
        plan = self.plan(map(node, ["a", "b", "c", "z", "join", "leaf"]), links)
        self.assertEqual(plan["frontiers"], [["a", "z"], ["b"], ["c"], ["join"], ["leaf"]])

    def test_condenses_cycles_and_self_loops_but_separates_blocked_singletons(self):
        nodes = [*map(node, "abcdefg"), node("blocked", status="blocked")]
        links = [edge("a", "b"), edge("b", "a"), edge("c", "c"), edge("a", "d"),
                 edge("b", "d"), edge("c", "d"), edge("d", "e"), edge("blocked", "e"),
                 edge("f", "d"), edge("f", "g")]
        plan = self.plan(nodes, links)
        self.assertEqual(plan["cycles"], {"a": ["a", "b"], "c": ["c"]})
        self.assertEqual(plan["held"], {
            "a": {"reason": "cycle", "waiting_on": []},
            "blocked": {"reason": "blocked", "waiting_on": []},
            "c": {"reason": "cycle", "waiting_on": []},
            "d": {"reason": "upstream", "waiting_on": ["a", "c"]},
            "e": {"reason": "upstream", "waiting_on": ["blocked", "d"]},
        })
        self.assertEqual(plan["frontiers"], [["f"], ["g"]])
        self.assertEqual(plan["work"]["f"]["impact"], {"count": 1, "exact": True})

    def test_nonbinding_constraints_do_not_create_order_or_cycles(self):
        advisory = [edge("a", "b", necessity="optional"),
                    edge("c", "a", certainty="uncertain"),
                    edge("c", "c", necessity="optional", certainty="uncertain")]
        validation = [edge("a", "c", phase="validation"),
                      edge("b", "b", necessity="optional", certainty="uncertain", phase="validation")]
        mandatory = [edge("b", "a")]
        plan = self.plan(map(node, "abc"), advisory + validation + mandatory)
        self.assertEqual(plan["frontiers"], [["b", "c"], ["a"]])
        self.assertEqual(plan["cycles"], {})
        self.assertEqual(plan["held"], {})
        self.assertEqual(set(plan["constraints"]), {"implementation", "advisory", "validation"})
        self.assertEqual(plan["constraints"]["implementation"], mandatory)
        self.assertCountEqual(plan["constraints"]["advisory"], advisory)
        self.assertCountEqual(plan["constraints"]["validation"], validation)

    def test_priorities_group_independent_families_without_adding_dependencies(self):
        nodes = [node("x0", "block", "partial"), node("x1", "block", "automatic"),
                 node("a", "recipe", "manual"), node("last", "loot")]
        links = [edge("a", "last")]
        impact = self.plan(nodes, links)
        family = self.plan(nodes, links, priority="family")
        lexical = self.plan(nodes, links, priority="lexical")
        self.assertEqual(impact["frontiers"], [["a", "x1", "x0"], ["last"]])
        self.assertEqual(family["frontiers"], [["x0", "x1", "a"], ["last"]])
        self.assertEqual(lexical["frontiers"], [["a", "x0", "x1"], ["last"]])
        self.assertEqual(impact["implementation_families"],
                         {"block": ["x0", "x1"], "loot": ["last"], "recipe": ["a"]})
        self.assertEqual(family["implementation_families"], impact["implementation_families"])
        self.assertEqual(lexical["implementation_families"], impact["implementation_families"])

        tied = self.plan([node("a", "item"), node("x", "block", "manual"), node("y", "block", "manual")])
        self.assertEqual(tied["frontiers"], [["x", "y", "a"]])

    def test_host_observation_replaces_implementation_but_not_dependencies_or_validation(self):
        nodes = [node("base"), node("host", status="manual"), node("child", "recipe"),
                 node("blocked", status="blocked"), node("host-held"), node("held-child")]
        links = [edge("base", "host"), edge("host", "child"), edge("base", "host", phase="validation"),
                 edge("blocked", "host-held"), edge("host-held", "held-child")]
        baseline = self.plan(nodes, links)
        plan = self.plan(nodes, links, existing=iter(["host", "host-held", "blocked", "unknown", "host"]))
        self.assertEqual(plan["frontiers"], [["base"], ["host"], ["child"]])
        self.assertEqual(plan["frontiers"], baseline["frontiers"])
        self.assertEqual(plan["held"], baseline["held"])
        self.assertEqual(plan["held"]["held-child"], {"reason": "upstream", "waiting_on": ["host-held"]})
        self.assertEqual(plan["constraints"], baseline["constraints"])
        self.assertEqual(plan["constraints"]["validation"], [links[2]])
        self.assertEqual(baseline["work"]["host"]["action"], "implement")
        self.assertEqual(plan["work"]["host"]["action"], "review_validate_existing")
        self.assertEqual(plan["work"]["host-held"]["action"], "review_validate_existing")
        self.assertEqual(plan["work"]["blocked"]["action"], "review_validate_existing")
        self.assertEqual(plan["work"]["host"]["status"], "manual")
        self.assertEqual(plan["implementation_families"], {"item": ["base"], "recipe": ["child"]})
        self.assertNotIn("unknown", plan["work"])

    def test_shuffled_inputs_preserve_serialized_output(self):
        nodes = [*map(node, "efdcba"), node("g", status="blocked")]
        links = [edge("a", "b", evidence={"z": 1, "a": [2]}), edge("a", "b", evidence="two"),
                 edge("b", "c"), edge("c", "b"), edge("c", "d"), edge("f", "d", phase="validation"),
                 edge("g", "f", certainty="uncertain")]
        existing = ["a", "f"]
        expected = json.dumps(self.plan(nodes, links, existing=existing))
        links[0]["evidence"] = {"a": [2], "z": 1}
        rng = random.Random(42)
        for _ in range(10):
            rng.shuffle(nodes)
            rng.shuffle(links)
            rng.shuffle(existing)
            self.assertEqual(json.dumps(self.plan(nodes, links, existing=existing)), expected)

    def test_deep_and_wide_graph_budgets_do_not_lose_readiness_or_overcount(self):
        length = 2200
        spine = [f"d{i:04d}" for i in range(length)]
        leaves = [f"leaf{i:04d}" for i in range(length)]
        nodes = list(map(node, spine + leaves))
        links = [edge(a, b) for a, b in zip(spine, spine[1:])]
        links += [edge(spine[-1], leaf) for leaf in leaves]
        plan = self.plan(nodes, links)
        self.assertEqual(plan["frontiers"], [[key] for key in spine] + [leaves])
        root = plan["work"][spine[0]]["impact"]
        self.assertFalse(root["exact"])
        self.assertLessEqual(1, root["count"])
        self.assertLess(root["count"], len(nodes) - 1)
        self.assertEqual(plan["work"][spine[-1]]["impact"], {"count": length, "exact": True})
        self.assertEqual(plan["work"][leaves[-1]]["impact"], {"count": 0, "exact": True})
        self.assertEqual(self.plan(reversed(nodes), reversed(links)), plan)

    def test_deep_cycle_stays_one_component(self):
        keys = [f"n{i:04d}" for i in range(1200)]
        links = [edge(a, b) for a, b in zip(keys, keys[1:] + keys[:1])]
        plan = self.plan(map(node, keys), links)
        self.assertEqual(plan["frontiers"], [])
        self.assertEqual(plan["cycles"], {keys[0]: keys})
        self.assertEqual(plan["held"], {keys[0]: {"reason": "cycle", "waiting_on": []}})

    def test_invalid_graphs_are_rejected_rather_than_yielding_false_readiness(self):
        cases = [([node("a"), node("a")], [], {}, "duplicate node key: 'a'"),
                 ([node("a")], [edge("missing", "a")], {}, "unknown edge endpoint: 'missing'"),
                 ([node("a")], [edge("a", "a", evidence=None)], {}, "edge evidence is required"),
                 ([node("a", status="verified")], [], {}, "invalid node status"),
                 ([node("a")], [], {"priority": "fastest"}, "unknown schedule priority: 'fastest'")]
        for nodes, links, options, message in cases:
            with self.subTest(message=message):
                with self.assertRaises(ValueError) as raised:
                    self.plan(nodes, links, **options)
                self.assertEqual(str(raised.exception), message)

    def test_graph_cardinality_limits_fail_closed(self):
        cases = [([node("a")] * 50_001, (), (), "node budget exceeded (50000)"),
                 ([node("a")], [edge("a", "a")] * 200_001, (), "edge budget exceeded (200000)"),
                 ([node("a")], (), ("a" for _ in range(50_001)), "existing-key budget exceeded (50000)")]
        for nodes, links, existing, message in cases:
            with self.subTest(message=message):
                with self.assertRaises(ValueError) as raised:
                    self.plan(nodes, links, existing=existing)
                self.assertEqual(str(raised.exception), message)
