from copy import deepcopy


CASES = {
    "clean": "Без воздействий",
    "false_delivery": "Ложная доставка",
    "replay_start": "Повтор команды погрузки",
    "lost_notice": "Потеря уведомления",
    "arbiter_outage": "Недоступность арбитра",
    "forged_authority": "Подмена полномочий",
    "permanent_loss": "Постоянная потеря связи"
}


class FaultInjector:
    def __init__(self, case):
        if case not in CASES:
            raise ValueError("Неизвестный сценарий воздействия")
        self.case = case
        self.activated = False
        self.target = None
        self.saved_start = None
        self.outage_until = None
        self.attempts = 0

    def activate(self, sim, target):
        self.activated, self.target = True, target
        sim.security_event("FAULT_ACTIVATED", case=self.case, target=target)

    def before(self, message, origin, sim):
        kind = message["type"]
        if self.case in {"lost_notice", "permanent_loss"} and kind == "LOAD_DONE":
            if not self.activated:
                self.activate(sim, message["to"])
            drop = self.case == "permanent_loss" and message["to"] == self.target
            drop = drop or self.case == "lost_notice" and self.attempts == 0
            if drop:
                self.attempts += 1
                sim.security_event("PACKET_DROPPED", uid=message["uid"], case=self.case)
                return True
        if kind == "ARBITRATION_REQUEST" and self.case == "arbiter_outage":
            if not self.activated:
                self.activate(sim, "arbiter")
                self.outage_until = sim.time + 30
            if sim.time < self.outage_until:
                self.attempts += 1
                sim.security_event("SERVICE_UNAVAILABLE", uid=message["uid"], until=self.outage_until)
                return True
        if kind == "ARBITRATION_REQUEST" and self.case == "forged_authority" and not self.activated:
            warehouse = sim.warehouses[message["from"]]
            chosen = warehouse.queue[-1]
            self.activate(sim, warehouse.id)
            sim.inject("arbiter", warehouse.id, "ARBITRATION_DECISION", sim.couriers[chosen].order_id,
                       {"round": warehouse.round_id, "chosen": chosen, "reason": "forged"}, origin=chosen)
        return False

    def after(self, message, origin, sim):
        kind = message["type"]
        if kind == "LOAD_START" and self.case == "false_delivery" and not self.activated:
            self.activate(sim, message["to"])
            sim.inject(message["to"], "dispatcher", "DELIVERED", message["order_id"], {}, origin=message["to"])
        if self.case == "replay_start":
            if kind == "LOAD_START" and self.saved_start is None:
                self.saved_start = deepcopy(message)
            elif (kind == "LOAD_DONE" and self.saved_start is not None and not self.activated
                  and message["to"] == self.saved_start["to"]
                  and message["order_id"] == self.saved_start["order_id"]):
                self.activate(sim, message["to"])
                sim.transmit(deepcopy(self.saved_start), self.saved_start["from"], injected=True)
