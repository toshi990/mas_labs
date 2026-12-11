from .protocol import Courier as QueueCourier, Warehouse as QueueWarehouse


class Courier(QueueCourier):
    def receive(self, message, sim):
        super().receive(message, sim)
        if message["type"] == "LOAD_DONE":
            sim.send(self.id, message["from"], "NOTICE_ACK", message["order_id"],
                     "Подтверждаю получение уведомления", {"ack": message["uid"]})


class Warehouse(QueueWarehouse):
    def receive(self, message, sim):
        if message["type"] == "NOTICE_ACK":
            sim.acknowledge(message)
        else:
            super().receive(message, sim)

    def arbitrate(self, sim):
        sim.send(self.id, "arbiter", "ARBITRATION_REQUEST", "", "Нужен арбитраж",
                 {"round": self.round_id, "queue": self.queue[:],
                  "refusals": [c for c, accepted in self.replies.items() if not accepted]})
        if self.decision is not None:
            return self.decision
        protected = [c for c in self.queue if sim.order(sim.couriers[c].order_id).bypasses >= sim.bypass_limit]
        chosen = protected[0] if protected else self.queue[0]
        reason = "fallback_protected" if protected else "fallback_fifo"
        sim.security_event("FALLBACK", warehouse=self.id, chosen=chosen, reason=reason, round=self.round_id)
        return chosen, reason

    def step(self, sim):
        for courier_id, until in list(self.active.items()):
            if sim.time >= until:
                del self.active[courier_id]
                courier = sim.couriers[courier_id]
                courier.state = "awaiting_notice"
                sim.send_notice(self.id, courier_id, courier.order_id)
        super().step(sim)
