from dataclasses import asdict
from math import ceil
import json

from .model import Simulation as BaseSimulation
from .protocol import Arbiter, Courier, Warehouse, POLICIES, NEGOTIATION_MESSAGES
from .scenarios import scenario_config


def percentile(values, share):
    return sorted(values)[max(0, ceil(len(values) * share) - 1)] if values else 0


def interval_violations(intervals, slots):
    violations = 0
    for warehouse, capacity in slots.items():
        points = [(i["start"], 1) for i in intervals if i["warehouse"] == warehouse]
        points += [(i["end"], -1) for i in intervals if i["warehouse"] == warehouse]
        active = 0
        for _, change in sorted(points):
            active += change
            violations += active > capacity or active < 0
    return violations


class Simulation(BaseSimulation):
    def __init__(self, seed=42, config=None, orders=None, policy="negotiation", bypass_limit=2):
        if policy not in POLICIES:
            raise ValueError("Неизвестное правило очереди")
        if type(bypass_limit) is not int or not 1 <= bypass_limit <= 50:
            raise ValueError("Лимит обгонов должен быть целым числом от 1 до 50")
        self.policy, self.bypass_limit = policy, bypass_limit
        self.arbiter = Arbiter()
        self.conflicts = self.invariant_checks = 0
        self.decisions, self.loading_intervals = [], []
        config = scenario_config() if config is None else config
        super().__init__(seed=seed, config=config, mechanism="centralized", orders=orders)
        self.couriers = {c.id: Courier(**asdict(c)) for c in self.couriers.values()}
        self.warehouses = {w.id: Warehouse(w.id, w.node, w.slots, w.loading_minutes)
                           for w in self.warehouses.values()}

    def send(self, sender, recipient, kind, order_id, text, data=None):
        if recipient != "arbiter":
            return super().send(sender, recipient, kind, order_id, text, data)
        message = {"id": len(self.messages) + 1, "time": self.time, "from": sender,
                   "to": recipient, "type": kind, "order_id": order_id,
                   "text": text, "data": {} if data is None else data}
        size = len(json.dumps(message, ensure_ascii=False, separators=(",", ":"),
                              allow_nan=False).encode("utf-8"))
        self.messages.append(message)
        self.wire_bytes += size
        self.coordination_messages += 1
        self.coordination_bytes += size
        self.arbiter.receive(message, self)

    def check_invariants(self):
        super().check_invariants()
        self.invariant_checks += 1
        if self.policy == "negotiation" and any(o.bypasses > self.bypass_limit for o in self.orders):
            raise AssertionError("Нарушен лимит обгонов")

    def metrics(self):
        metrics = super().metrics()
        waits = [o.loading_started_at - o.loading_requested_at for o in self.orders
                 if o.loading_started_at is not None]
        negotiation = [m for m in self.messages if m["type"] in NEGOTIATION_MESSAGES]
        metrics.update({"policy": self.policy, "bypass_limit": self.bypass_limit,
                        "wait_p95": percentile(waits, 0.95), "wait_max": max(waits, default=0),
                        "bypass_max": max((o.bypasses for o in self.orders), default=0),
                        "bypass_exceeded": sum(o.bypasses > self.bypass_limit for o in self.orders),
                        "conflicts": self.conflicts, "negotiation_messages": len(negotiation),
                        "agreements": sum(d["reason"] == "agreement" for d in self.decisions),
                        "arbitrations": sum(d["reason"] in {"bypass_limit", "urgency_after_refusal"}
                                            for d in self.decisions),
                        "protected_grants": sum(d["reason"] == "bypass_limit" for d in self.decisions),
                        "constraint_violations": self.audit_constraints(),
                        "invariant_checks": self.invariant_checks})
        return metrics

    def audit_constraints(self):
        violations = interval_violations(self.loading_intervals,
                                         {w.id: w.slots for w in self.warehouses.values()})
        assignments = [a["order"] for a in self.assignment_history]
        loadings = [i["order"] for i in self.loading_intervals]
        violations += len(assignments) - len(set(assignments))
        violations += len(loadings) - len(set(loadings))
        for order in self.orders:
            if order.courier is not None:
                violations += order.weight > self.couriers[order.courier].capacity
        for interval in self.loading_intervals:
            order = self.order(interval["order"])
            warehouse = self.warehouses[interval["warehouse"]]
            violations += order.warehouse != warehouse.id
            violations += interval["end"] - interval["start"] != warehouse.loading_minutes
        return violations

    def snapshot(self):
        result = super().snapshot()
        result.update(policy=self.policy, bypass_limit=self.bypass_limit)
        return result

    def trace(self):
        result = super().trace()
        result["configuration"].update(policy=self.policy, bypass_limit=self.bypass_limit)
        result.update(decisions=self.decisions, loading_intervals=self.loading_intervals)
        return result
