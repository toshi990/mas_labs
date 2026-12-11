import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from engine.protocol import POLICIES, projected_starts
from engine.scenarios import SCENARIOS, demo_case, scenario_config, scenario_orders
from engine.simulation import Simulation, interval_violations, percentile


class NegotiationTests(unittest.TestCase):
    def demo(self, policy="negotiation", limit=2, deadlines=None):
        config, orders = demo_case()
        if deadlines:
            for order, deadline in zip(orders, deadlines):
                order.deadline = deadline
        return Simulation(config=config, orders=orders, policy=policy, bypass_limit=limit)

    def test_controlled_before_after_and_fairness_tradeoff(self):
        results = {}
        for policy in POLICIES:
            sim = self.demo(policy)
            results[policy] = sim.run_until_finished()
        self.assertEqual([results[p]["on_time"] for p in POLICIES], [1, 6, 3])
        self.assertEqual([results[p]["bypass_max"] for p in POLICIES], [0, 5, 2])
        self.assertEqual([results[p]["completion_time"] for p in POLICIES], [42, 42, 42])
        self.assertEqual([results[p]["loading_wait"] for p in POLICIES], [16, 16, 16])

    def test_voluntary_yield_and_protected_grant(self):
        sim = self.demo()
        sim.run_until_finished()
        self.assertEqual([d["chosen"] for d in sim.decisions], ["C2", "C3", "C1", "C4", "C5", "C6"])
        self.assertTrue(sim.decisions[0]["replies"]["C1"])
        self.assertEqual(sim.decisions[2]["reason"], "bypass_limit")
        self.assertEqual(sim.order("O1").bypasses, 2)

    def test_refusal_goes_to_arbiter(self):
        sim = self.demo(deadlines=[15, 14, 20, 26, 32, 38])
        sim.step(2)
        self.assertFalse(sim.decisions[0]["replies"]["C1"])
        self.assertEqual(sim.decisions[0]["reason"], "urgency_after_refusal")
        self.assertEqual(sim.decisions[0]["chosen"], "C2")
        types = [m["type"] for m in sim.messages]
        self.assertLess(types.index("YIELD_REFUSE"), types.index("ARBITRATION_REQUEST"))
        self.assertLess(types.index("ARBITRATION_DECISION"), types.index("LOAD_START"))

    def test_stale_and_duplicate_bids_are_rejected(self):
        sim = self.demo()
        sim.step(2)
        warehouse = sim.warehouses["W1"]
        courier_id = warehouse.queue[0]
        order_id = sim.couriers[courier_id].order_id
        with self.assertRaises(ValueError):
            warehouse.receive({"type": "SLOT_BID", "from": courier_id, "order_id": order_id,
                               "data": {"round": 0, "slack": 0}}, sim)
        with self.assertRaises(ValueError):
            warehouse.receive({"type": "SLOT_BID", "from": courier_id, "order_id": order_id,
                               "data": {"round": warehouse.round_id, "slack": warehouse.bids[courier_id]}}, sim)

    def test_changed_claim_and_unknown_sender_are_rejected(self):
        sim = self.demo()
        sim.step(1)
        warehouse = sim.warehouses["W1"]
        with self.assertRaises(ValueError):
            warehouse.receive({"type": "SLOT_BID", "from": "C1", "order_id": "O1",
                               "data": {"round": 0, "slack": -999}}, sim)
        with self.assertRaises(ValueError):
            warehouse.receive({"type": "SLOT_BID", "from": "stranger", "order_id": "O1",
                               "data": {"round": 0, "slack": 0}}, sim)

    def test_duplicate_loading_request_does_not_duplicate_queue(self):
        sim = self.demo()
        sim.step(1)
        warehouse = sim.warehouses["W1"]
        before = warehouse.queue[:]
        sim.send("C1", "W1", "LOAD_REQUEST", "O1", "Повторный запрос")
        self.assertEqual(warehouse.queue, before)

    def test_projection_accounts_for_busy_and_free_slots(self):
        sim = self.demo()
        warehouse = sim.warehouses["W1"]
        warehouse.slots = 2
        warehouse.active = {"busy": 7}
        self.assertEqual(projected_starts(warehouse, ["A", "B", "C"], 2), {"A": 2, "B": 7, "C": 8})

    def test_all_scenarios_finish_and_obey_constraints(self):
        for scenario in SCENARIOS:
            config = scenario_config(scenario)
            for seed in (0, 4, 11):
                orders = scenario_orders(config, seed)
                hashes = set()
                for policy in POLICIES:
                    with self.subTest(scenario=scenario, seed=seed, policy=policy):
                        sim = Simulation(seed=seed, config=config, orders=orders, policy=policy)
                        m = sim.run_until_finished()
                        self.assertEqual(m["delivered"], 64)
                        self.assertEqual(m["constraint_violations"], 0)
                        self.assertEqual(len(sim.loading_intervals), 64)
                        self.assertEqual(len({i["order"] for i in sim.loading_intervals}), 64)
                        if policy == "negotiation":
                            self.assertLessEqual(m["bypass_max"], 2)
                            self.assertEqual(m["bypass_exceeded"], 0)
                        hashes.add(sim.input_hash)
                self.assertEqual(len(hashes), 1)
                self.assertTrue(all(o.status == "unreleased" for o in orders))

    def test_replay_is_deterministic(self):
        first, second = self.demo(), self.demo()
        first.run_until_finished()
        second.run_until_finished()
        self.assertEqual(first.trace(), second.trace())

    def test_limit_is_respected_for_several_values(self):
        for limit in (1, 2, 4):
            sim = self.demo(limit=limit)
            m = sim.run_until_finished()
            self.assertEqual(m["bypass_max"], limit)

    def test_unsupported_policy_and_limit(self):
        for policy, limit in (("unknown", 2), ("fifo", 0), ("negotiation", 1.5), ("negotiation", True)):
            with self.assertRaises(ValueError):
                self.demo(policy, limit)

    def test_empty_model_and_unfinished_run(self):
        config, _ = demo_case()
        config["order_count"] = 0
        sim = Simulation(config=config, orders=[])
        self.assertEqual(sim.run_until_finished()["delivered"], 0)
        with self.assertRaises(RuntimeError):
            self.demo().run_until_finished(1)

    def test_metrics_percentile_and_overlap_detection(self):
        self.assertEqual(percentile([5, 1, 9, 2], .95), 9)
        self.assertEqual(percentile([], .95), 0)
        intervals = [{"warehouse": "W", "start": 0, "end": 6},
                     {"warehouse": "W", "start": 6, "end": 12}]
        self.assertEqual(interval_violations(intervals, {"W": 1}), 0)
        intervals[1]["start"] = 5
        self.assertEqual(interval_violations(intervals, {"W": 1}), 1)

    def test_cli_writes_complete_trace(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "trace.json"
            result = subprocess.run([sys.executable, str(root / "main.py"), "--scenario", "demo",
                                     "--run", "--trace", str(path)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            trace = json.loads(path.read_text())
            self.assertTrue(trace["snapshot"]["finished"])
            self.assertEqual(trace["snapshot"]["metrics"]["bypass_max"], 2)


if __name__ == "__main__":
    unittest.main()
