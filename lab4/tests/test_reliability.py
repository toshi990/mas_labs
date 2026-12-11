from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from engine.baseline import Simulation as OriginalSimulation
from engine.faults import CASES
from engine.scenarios import scenario_config, scenario_orders
from engine.simulation import Simulation


class ReliabilityTests(unittest.TestCase):
    def make(self, case="clean", protected=True, seed=0, **kwargs):
        config = scenario_config("burst")
        return Simulation(seed=seed, config=config, orders=scenario_orders(config, seed),
                          case=case, protected=protected, **kwargs)

    def test_clean_workload_matches_original_lab3(self):
        for seed in (0, 8, 19):
            config = scenario_config("burst")
            orders = scenario_orders(config, seed)
            original = OriginalSimulation(seed=seed, config=config, orders=orders)
            original.run_until_finished()
            for protected in (False, True):
                sim = self.make(protected=protected, seed=seed)
                sim.execute()
                self.assertEqual(sim.status, "complete")
                self.assertEqual(sim.input_hash, original.input_hash)
                self.assertEqual(sim.decisions, original.decisions)
                self.assertEqual(sim.assignment_history, original.assignment_history)
                self.assertEqual([o.delivered_at for o in sim.orders], [o.delivered_at for o in original.orders])

    def test_all_transient_cases_recover_for_several_seeds(self):
        for case in CASES:
            if case in {"clean", "permanent_loss"}:
                continue
            for seed in (0, 3, 14):
                with self.subTest(case=case, seed=seed):
                    sim = self.make(case, seed=seed)
                    m = sim.execute()
                    self.assertEqual(m["completed"], 1, m["stop_reason"])
                    self.assertTrue(sim.fault.activated)
                    self.assertEqual(m["actual_delivered"], 64)
                    self.assertEqual(m["integrity_violations"], 0)
                    self.assertLessEqual(m["bypass_max"], 2)

    def test_baseline_false_claim_is_not_counted_as_actual_delivery(self):
        sim = self.make("false_delivery", protected=False)
        m = sim.execute()
        self.assertEqual(sim.status, "fail_stop")
        self.assertEqual(m["delivered"], 1)
        self.assertEqual(m["actual_delivered"], 0)
        self.assertEqual(m["false_completions"], 1)
        self.assertGreater(m["integrity_violations"], 0)

    def test_false_claim_rejected_before_mutation(self):
        sim = self.make()
        sim.step(2)
        courier = next(c for c in sim.couriers.values() if c.state == "loading")
        order = sim.order(courier.order_id)
        snapshot = deepcopy(sim.snapshot())
        sim.inject(courier.id, "dispatcher", "DELIVERED", order.id, {}, origin=courier.id)
        self.assertEqual(sim.snapshot()["orders"], snapshot["orders"])
        self.assertEqual(sim.messages[-1]["outcome"], "handover_not_observed")

    def test_replayed_start_has_no_second_effect(self):
        sim = self.make("replay_start")
        m = sim.execute()
        self.assertEqual(m["duplicates"], 1)
        self.assertEqual(len(sim.loading_intervals), 64)
        self.assertEqual(len({i["order"] for i in sim.loading_intervals}), 64)

    def test_loading_notice_retried_with_same_uid_after_three_minutes(self):
        sim = self.make("lost_notice")
        sim.execute()
        drop = next(e for e in sim.security_log if e["type"] == "PACKET_DROPPED")
        packets = [m for m in sim.messages if m["uid"] == drop["uid"]]
        self.assertEqual(len(packets), 2)
        self.assertEqual(packets[1]["time"] - packets[0]["time"], 3)
        self.assertEqual([m["outcome"] for m in packets], ["dropped", "accepted"])
        self.assertFalse(sim.pending_notices)

    def test_lost_ack_does_not_apply_loading_completion_twice(self):
        sim = self.make()
        original = sim.fault.before
        dropped = []
        def before(message, origin, simulation):
            if message["type"] == "NOTICE_ACK" and not dropped:
                dropped.append(message["uid"])
                return True
            return original(message, origin, simulation)
        sim.fault.before = before
        m = sim.execute()
        self.assertEqual(m["completed"], 1)
        self.assertEqual(m["retries"], 1)
        self.assertEqual(m["duplicates"], 1)
        self.assertEqual(m["acks"], 64)

    def test_permanent_loss_isolates_one_order_and_finishes_the_rest(self):
        sim = self.make("permanent_loss")
        m = sim.execute()
        self.assertEqual(sim.status, "degraded")
        self.assertEqual(m["completed"], 0)
        self.assertEqual(m["actual_delivered"], 63)
        self.assertEqual(m["blocked_orders"], 1)
        self.assertEqual(m["isolated_couriers"], 1)
        self.assertEqual(m["integrity_violations"], 0)
        self.assertEqual(m["retries"], 2)
        isolation = next(e for e in sim.security_log if e["type"] == "ISOLATED")
        drop = next(e for e in sim.security_log if e["type"] == "PACKET_DROPPED")
        self.assertEqual(isolation["time"] - drop["time"], 9)
        order = sim.order(isolation["order_id"])
        self.assertEqual(order.status, "assigned")
        self.assertIsNone(order.delivered_at)

    def test_arbiter_outage_uses_fallback_and_keeps_bypass_limit(self):
        sim = self.make("arbiter_outage")
        m = sim.execute()
        self.assertEqual(m["completed"], 1)
        self.assertGreater(m["fallbacks"], 0)
        self.assertLessEqual(m["bypass_max"], 2)
        self.assertEqual(m["integrity_violations"], 0)
        self.assertTrue(all(d["reason"] in {"fallback_protected", "fallback_fifo"}
                            for d in sim.decisions if sim.fault.outage_until - 30 <= d["time"] < sim.fault.outage_until
                            and d["reason"].startswith("fallback")))

    def test_claimed_arbiter_role_is_checked_against_transport_origin(self):
        sim = self.make("forged_authority")
        m = sim.execute()
        self.assertEqual(m["completed"], 1)
        forged = next(p for p in sim.messages if p["injected"])
        self.assertEqual(forged["from"], "arbiter")
        self.assertNotEqual(forged["authenticated_from"], "arbiter")
        self.assertEqual(forged["outcome"], "origin_mismatch")

    def test_new_uid_cannot_replay_a_stale_loading_command(self):
        sim = self.make()
        sim.step(9)
        original = next(m for m in sim.messages if m["type"] == "LOAD_START")
        sim.inject(original["from"], original["to"], "LOAD_START", original["order_id"], {}, origin=original["from"])
        self.assertEqual(sim.messages[-1]["outcome"], "loading_not_reserved")
        self.assertFalse(sim.integrity_findings())

    def test_unknown_order_and_illegal_role_are_rejected(self):
        sim = self.make()
        sim.inject("C01", "dispatcher", "DELIVERED", "absent", {}, origin="C01")
        self.assertEqual(sim.messages[-1]["outcome"], "unknown_order")
        sim.inject("C01", "C02", "LOAD_START", "O001", {}, origin="C01")
        self.assertEqual(sim.messages[-1]["outcome"], "role_not_allowed")

    def test_unknown_and_stale_negotiation_payloads_are_rejected(self):
        sim = self.make()
        sim.step(1)
        courier = next(c for c in sim.couriers.values() if c.state == "waiting_loading")
        order = sim.order(courier.order_id)
        warehouse = sim.warehouses[order.warehouse]
        sim.inject(courier.id, warehouse.id, "SLOT_BID", order.id, {"round": -1, "slack": 0}, origin=courier.id)
        self.assertEqual(sim.messages[-1]["outcome"], "stale_round")
        sim.inject(courier.id, warehouse.id, "SLOT_BID", order.id,
                   {"round": warehouse.round_id, "slack": -999}, origin=courier.id)
        self.assertEqual(sim.messages[-1]["outcome"], "bid_context_mismatch")

    def test_deterministic_replay_and_common_inputs(self):
        first, second = self.make("lost_notice"), self.make("lost_notice")
        first.execute()
        second.execute()
        self.assertEqual(first.trace(), second.trace())
        before = self.make("lost_notice", protected=False)
        self.assertEqual(before.input_hash, first.input_hash)

    def test_invalid_parameters_and_time_limit(self):
        for options in ({"retry_interval": 0}, {"max_attempts": True}, {"retry_interval": 1.5}):
            with self.assertRaises(ValueError):
                self.make(**options)
        with self.assertRaises(ValueError):
            self.make("unknown")
        sim = self.make()
        sim.execute(1)
        self.assertEqual(sim.status, "time_limit")
        self.assertEqual(sim.metrics()["completed"], 0)

    def test_cli_provides_status_and_trace(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "trace.json"
            result = subprocess.run([sys.executable, str(root / "main.py"), "--case", "permanent_loss",
                                     "--run", "--trace", str(path)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            trace = json.loads(path.read_text())
            self.assertEqual(trace["snapshot"]["metrics"]["status"], "degraded")
            self.assertEqual(len(trace["blocked_orders"]), 1)


if __name__ == "__main__":
    unittest.main()
