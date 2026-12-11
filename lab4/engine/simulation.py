from copy import deepcopy
from dataclasses import asdict
import json

from .actors import Courier, Warehouse
from .baseline import Simulation as QueueSimulation
from .faults import FaultInjector
from .guard import MessageGuard
from .model import SERVICE_MESSAGES


class Simulation(QueueSimulation):
    def __init__(self, seed=42, config=None, orders=None, protected=True, case="clean",
                 retry_interval=3, max_attempts=3):
        if type(protected) is not bool:
            raise ValueError("Режим защиты должен быть логическим значением")
        if any(type(v) is not int or v < 1 for v in (retry_interval, max_attempts)):
            raise ValueError("Интервал и число попыток должны быть положительными целыми")
        self.protected = protected
        self.retry_interval, self.max_attempts = retry_interval, max_attempts
        self.fault = FaultInjector(case)
        self.guard = MessageGuard()
        self.pending_notices = {}
        self.blocked_orders, self.isolated_couriers = set(), set()
        self.security_log = []
        self.truth_deliveries = {}
        self.next_uid = 0
        self.status, self.stop_reason = "running", ""
        super().__init__(seed=seed, config=config, orders=orders, policy="negotiation", bypass_limit=2)
        if protected:
            self.couriers = {c.id: Courier(**asdict(c)) for c in self.couriers.values()}
            self.warehouses = {w.id: Warehouse(w.id, w.node, w.slots, w.loading_minutes)
                               for w in self.warehouses.values()}

    def security_event(self, kind, **data):
        self.security_log.append({"sequence": len(self.security_log) + 1,
                                  "time": self.time, "type": kind, **data})

    def envelope(self, sender, recipient, kind, order_id, text, data=None):
        self.next_uid += 1
        return {"uid": f"M{self.next_uid:06}", "created_at": self.time, "from": sender,
                "to": recipient, "type": kind, "order_id": order_id, "text": text,
                "data": {} if data is None else deepcopy(data)}

    def send(self, sender, recipient, kind, order_id, text, data=None):
        return self.transmit(self.envelope(sender, recipient, kind, order_id, text, data), sender)

    def inject(self, sender, recipient, kind, order_id, data, origin):
        message = self.envelope(sender, recipient, kind, order_id, "Внедрённое сообщение", data)
        return self.transmit(message, origin, injected=True)

    def physical_handover(self, courier_id, order_id):
        courier = self.couriers.get(courier_id)
        order = self.order_index.get(order_id)
        return (courier is not None and order is not None and courier.order_id == order_id
                and order.courier == courier_id and order.status == "assigned"
                and courier.state == "servicing" and courier.node == order.destination
                and self.time >= courier.until)

    def transmit(self, message, origin, injected=False):
        wire = deepcopy(message)
        wire.update(id=len(self.messages) + 1, time=self.time, authenticated_from=origin, injected=injected)
        self.messages.append(wire)
        size = len(json.dumps(wire, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode())
        self.wire_bytes += size
        if wire["type"] not in SERVICE_MESSAGES:
            self.coordination_messages += 1
            self.coordination_bytes += size
        if self.fault.before(wire, origin, self):
            wire["outcome"] = "unavailable" if wire["type"] == "ARBITRATION_REQUEST" else "dropped"
            return False
        if self.protected:
            reason = self.guard.validate(wire, origin, self)
            if reason:
                wire["outcome"] = reason
                self.security_event("DUPLICATE" if reason == "duplicate" else "REJECTED",
                                    uid=wire["uid"], reason=reason, message_kind=wire["type"])
                if reason == "duplicate" and wire["type"] == "LOAD_DONE":
                    self.send(wire["to"], wire["from"], "NOTICE_ACK", wire["order_id"],
                              "Повторное подтверждение", {"ack": wire["uid"]})
                return False
            self.guard.seen.add(wire["uid"])
        if wire["type"] == "DELIVERED" and self.physical_handover(wire["from"], wire["order_id"]):
            self.truth_deliveries[wire["order_id"]] = self.time
        recipient = wire["to"]
        if recipient == "dispatcher":
            agent = self.dispatcher
        elif recipient == "arbiter":
            agent = self.arbiter
        elif recipient in self.warehouses:
            agent = self.warehouses[recipient]
        else:
            agent = self.couriers[recipient]
        try:
            agent.receive(wire, self)
            wire["outcome"] = "accepted"
            self.fault.after(wire, origin, self)
        except (AssertionError, ValueError, RuntimeError) as error:
            wire["outcome"] = "handler_error"
            raise error
        return True

    def send_notice(self, warehouse_id, courier_id, order_id):
        message = self.envelope(warehouse_id, courier_id, "LOAD_DONE", order_id, "Погрузка завершена")
        self.pending_notices[message["uid"]] = {"message": message, "attempts": 1,
                                               "next_attempt": self.time + self.retry_interval}
        self.transmit(message, warehouse_id)

    def acknowledge(self, message):
        uid = message["data"]["ack"]
        del self.pending_notices[uid]
        self.security_event("ACKNOWLEDGED", uid=uid)

    def retry_due(self):
        for uid, record in list(self.pending_notices.items()):
            if self.time < record["next_attempt"]:
                continue
            if record["attempts"] >= self.max_attempts:
                self.security_event("RETRY_EXHAUSTED", uid=uid, attempts=record["attempts"])
                message = record["message"]
                courier = self.couriers[message["to"]]
                if courier.order_id != message["order_id"] or courier.state != "awaiting_notice":
                    raise RuntimeError("Неоднозначное состояние после исчерпания повторов")
                self.blocked_orders.add(message["order_id"])
                self.isolated_couriers.add(courier.id)
                courier.state = "isolated"
                del self.pending_notices[uid]
                self.stop_reason = "Связь не восстановлена; проблемный заказ и курьер изолированы"
                self.security_event("ISOLATED", courier=courier.id, order_id=courier.order_id, uid=uid)
                continue
            record["attempts"] += 1
            record["next_attempt"] = self.time + self.retry_interval
            self.security_event("RETRY", uid=uid, attempt=record["attempts"])
            self.transmit(record["message"], record["message"]["from"])

    @property
    def finished(self):
        return super().finished and (not self.protected or not self.pending_notices)

    @property
    def settled(self):
        return not self.pending_notices and all(o.status == "delivered" or o.id in self.blocked_orders
                                               for o in self.orders)

    def step(self, count=1):
        if type(count) is not int or count < 0:
            raise ValueError("Число шагов должно быть неотрицательным целым")
        for _ in range(count):
            if self.status != "running":
                break
            if self.settled:
                self.status = "degraded" if self.blocked_orders else "complete"
                break
            try:
                super().step(1)
                if self.protected:
                    self.retry_due()
                if self.settled:
                    self.status = "degraded" if self.blocked_orders else "complete"
            except (AssertionError, ValueError, RuntimeError) as error:
                self.status = "fail_stop"
                self.stop_reason = f"{type(error).__name__}: {error}" if str(error) else type(error).__name__
                self.security_event("FAILURE", reason=self.stop_reason)

    def execute(self, limit=2000):
        self.step(limit)
        if self.status == "running":
            self.status, self.stop_reason = "time_limit", "Превышен предел модельного времени"
            self.security_event("TIME_LIMIT", reason=self.stop_reason)
        return self.metrics()

    def check_invariants(self):
        super().check_invariants()
        if self.protected:
            for courier in self.couriers.values():
                if courier.state == "awaiting_notice":
                    assert any(r["message"]["to"] == courier.id and r["message"]["order_id"] == courier.order_id
                               for r in self.pending_notices.values())

    def integrity_findings(self):
        findings = []
        if self.audit_constraints():
            findings.append("resource_or_assignment_constraint")
        for order in self.orders:
            if order.status == "delivered" and order.id not in self.truth_deliveries:
                findings.append(f"false_completion:{order.id}")
        for courier in self.couriers.values():
            if courier.order_id:
                order = self.order(courier.order_id)
                if order.status != "assigned" or order.courier != courier.id:
                    findings.append(f"assignment_state:{courier.id}")
            if courier.state == "loading":
                warehouse = self.warehouses[self.order(courier.order_id).warehouse]
                if courier.id not in warehouse.active or warehouse.active[courier.id] != courier.until:
                    findings.append(f"loading_state:{courier.id}")
            if courier.state in {"waiting_loading", "loading", "awaiting_notice"}:
                order = self.order(courier.order_id)
                if courier.node != self.warehouses[order.warehouse].node:
                    findings.append(f"warehouse_location:{courier.id}")
        return findings

    def metrics(self):
        result = super().metrics()
        count = len(self.orders)
        actual = len(self.truth_deliveries)
        findings = self.integrity_findings()
        on_time = sum(time <= self.order(order_id).deadline for order_id, time in self.truth_deliveries.items())
        result.update({"case": self.fault.case, "protected": int(self.protected), "status": self.status,
                       "completed": int(self.status == "complete" and actual == count and not findings),
                       "actual_delivered": actual, "actual_percent": 100 * actual / count if count else 100.0,
                       "on_time_percent": 100 * on_time / count if count else 100.0,
                       "false_completions": sum(o.status == "delivered" and o.id not in self.truth_deliveries
                                                for o in self.orders),
                       "integrity_violations": len(findings), "attack_activated": int(self.fault.activated),
                       "rejected_messages": sum(e["type"] == "REJECTED" for e in self.security_log),
                       "duplicates": sum(e["type"] == "DUPLICATE" for e in self.security_log),
                       "retries": sum(e["type"] == "RETRY" for e in self.security_log),
                       "fallbacks": sum(e["type"] == "FALLBACK" for e in self.security_log),
                       "acks": sum(e["type"] == "ACKNOWLEDGED" for e in self.security_log),
                       "pending_notices": len(self.pending_notices), "blocked_orders": len(self.blocked_orders),
                       "isolated_couriers": len(self.isolated_couriers), "stop_reason": self.stop_reason})
        return result

    def trace(self):
        result = super().trace()
        result["configuration"].update(case=self.fault.case, protected=self.protected,
                                       retry_interval=self.retry_interval, max_attempts=self.max_attempts)
        result.update(security_log=self.security_log, truth_deliveries=self.truth_deliveries,
                      integrity_findings=self.integrity_findings(), pending_notices=self.pending_notices,
                      blocked_orders=sorted(self.blocked_orders), isolated_couriers=sorted(self.isolated_couriers))
        return result
