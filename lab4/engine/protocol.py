from heapq import heapify, heappop, heappush
from math import ceil, isclose

from .model import Courier as BaseCourier, Warehouse as BaseWarehouse


POLICIES = {"fifo": "FIFO", "urgency": "Приоритет по срочности",
            "negotiation": "Переговоры и арбитраж"}
NEGOTIATION_MESSAGES = {
    "SLOT_CFP", "SLOT_BID", "YIELD_REQUEST", "YIELD_ACCEPT", "YIELD_REFUSE",
    "ARBITRATION_REQUEST", "ARBITRATION_DECISION", "SLOT_DECISION"
}


def remaining(courier, order, warehouse, sim):
    travel, _ = sim.path(warehouse.node, order.destination)
    return warehouse.loading_minutes + ceil(travel / courier.speed - 1e-9) + sim.config["service_minutes"]


def slack(courier_id, warehouse, sim):
    courier = sim.couriers[courier_id]
    order = sim.order(courier.order_id)
    return order.deadline - sim.time - remaining(courier, order, warehouse, sim)


def projected_starts(warehouse, sequence, time):
    available = list(warehouse.active.values()) + [time] * (warehouse.slots - len(warehouse.active))
    heapify(available)
    result = {}
    for courier_id in sequence:
        start = max(time, heappop(available))
        result[courier_id] = start
        heappush(available, start + warehouse.loading_minutes)
    return result


class Courier(BaseCourier):
    def receive(self, message, sim):
        kind, data = message["type"], message["data"]
        if kind not in {"SLOT_CFP", "YIELD_REQUEST"}:
            return super().receive(message, sim)
        warehouse = sim.warehouses[message["from"]]
        if self.state != "waiting_loading" or self.id not in warehouse.queue:
            raise ValueError("Переговоры ведутся только с ожидающим курьером")
        if data["round"] != warehouse.round_id or message["order_id"] != self.order_id:
            raise ValueError("Устаревший раунд или чужой заказ")
        order = sim.order(self.order_id)
        if kind == "SLOT_CFP":
            sim.send(self.id, warehouse.id, "SLOT_BID", order.id, "Сообщаю запас времени",
                     {"round": data["round"], "slack": slack(self.id, warehouse, sim)})
        else:
            finish = data["projected_start"] + remaining(self, order, warehouse, sim)
            consent = finish <= order.deadline and order.bypasses < sim.bypass_limit
            sim.send(self.id, warehouse.id, "YIELD_ACCEPT" if consent else "YIELD_REFUSE",
                     order.id, "Уступаю место" if consent else "Не согласен уступить",
                     {"round": data["round"], "predicted_finish": finish})


class Arbiter:
    def receive(self, message, sim):
        if message["type"] != "ARBITRATION_REQUEST":
            raise ValueError("Арбитру направлено неизвестное сообщение")
        warehouse = sim.warehouses[message["from"]]
        data = message["data"]
        if data["round"] != warehouse.round_id or data["queue"] != warehouse.queue:
            raise ValueError("Арбитраж относится к устаревшей очереди")
        protected = [c for c in warehouse.queue
                     if sim.order(sim.couriers[c].order_id).bypasses >= sim.bypass_limit]
        chosen = protected[0] if protected else warehouse.urgent(sim)
        reason = "bypass_limit" if protected else "urgency_after_refusal"
        sim.send("arbiter", warehouse.id, "ARBITRATION_DECISION", sim.couriers[chosen].order_id,
                 "Решение арбитра", {"round": warehouse.round_id, "chosen": chosen, "reason": reason})


class Warehouse(BaseWarehouse):
    def __init__(self, *args):
        super().__init__(*args)
        self.round_id = 0
        self.bids = {}
        self.replies = {}
        self.expected_replies = set()
        self.decision = None

    def receive(self, message, sim):
        kind, data, sender = message["type"], message["data"], message["from"]
        if kind == "LOAD_REQUEST":
            return super().receive(message, sim)
        if kind not in {"SLOT_BID", "YIELD_ACCEPT", "YIELD_REFUSE", "ARBITRATION_DECISION"}:
            return
        if data["round"] != self.round_id:
            raise ValueError("Ответ относится к другому раунду")
        if kind == "ARBITRATION_DECISION":
            if sender != "arbiter" or data["chosen"] not in self.queue or self.decision is not None:
                raise ValueError("Недопустимое решение арбитража")
            self.decision = data["chosen"], data["reason"]
            return
        if sender not in self.queue or message["order_id"] != sim.couriers[sender].order_id:
            raise ValueError("Ответил посторонний участник")
        if kind == "SLOT_BID":
            if sender in self.bids or not isclose(data["slack"], slack(sender, self, sim)):
                raise ValueError("Повторная или недостоверная заявка")
            self.bids[sender] = data["slack"]
        else:
            if sender not in self.expected_replies or sender in self.replies:
                raise ValueError("Неожиданный ответ на предложение уступить")
            self.replies[sender] = kind == "YIELD_ACCEPT"

    def urgent(self, sim):
        return min(self.queue, key=lambda c: (slack(c, self, sim), self.queue.index(c)))

    def arbitrate(self, sim):
        sim.send(self.id, "arbiter", "ARBITRATION_REQUEST", "", "Нужен арбитраж",
                 {"round": self.round_id, "queue": self.queue[:],
                  "refusals": [c for c, accepted in self.replies.items() if not accepted]})
        if self.decision is None:
            raise RuntimeError("Арбитр не ответил")
        return self.decision

    def choose(self, sim):
        self.round_id += 1
        before = self.queue[:]
        self.bids, self.replies, self.expected_replies, self.decision = {}, {}, set(), None
        if len(self.queue) == 1 or sim.policy == "fifo":
            return self.queue[0], "fifo"
        sim.conflicts += 1
        if sim.policy == "urgency":
            return self.urgent(sim), "urgency"
        for courier_id in before:
            sim.send(self.id, courier_id, "SLOT_CFP", sim.couriers[courier_id].order_id,
                     "Оценить срочность погрузки", {"round": self.round_id})
        if set(self.bids) != set(before):
            raise RuntimeError("Получены не все заявки")
        if any(sim.order(sim.couriers[c].order_id).bypasses >= sim.bypass_limit for c in before):
            return self.arbitrate(sim)
        candidate = min(before, key=lambda c: (self.bids[c], before.index(c)))
        index = before.index(candidate)
        displaced = before[:index]
        starts = projected_starts(self, [candidate] + before[:index] + before[index + 1:], sim.time)
        self.expected_replies = set(displaced)
        for courier_id in displaced:
            sim.send(self.id, courier_id, "YIELD_REQUEST", sim.couriers[courier_id].order_id,
                     "Предлагаю пропустить срочный заказ", {"round": self.round_id,
                     "candidate": candidate, "projected_start": starts[courier_id]})
        if set(self.replies) != set(displaced):
            raise RuntimeError("Не завершено согласование уступки")
        if all(self.replies.values()):
            return candidate, "agreement" if displaced else "priority"
        return self.arbitrate(sim)

    def step(self, sim):
        for courier_id, until in list(self.active.items()):
            if sim.time >= until:
                del self.active[courier_id]
                sim.send(self.id, courier_id, "LOAD_DONE", sim.couriers[courier_id].order_id,
                         "Погрузка завершена")
        while self.queue and len(self.active) < self.slots:
            before = self.queue[:]
            if sim.policy == "fifo" and len(before) > 1:
                sim.conflicts += 1
            chosen, reason = self.choose(sim)
            index = self.queue.index(chosen)
            for courier_id in self.queue[:index]:
                sim.order(sim.couriers[courier_id].order_id).bypasses += 1
            self.queue.remove(chosen)
            courier = sim.couriers[chosen]
            decision = {"time": sim.time, "warehouse": self.id, "round": self.round_id,
                        "queue": before, "chosen": chosen, "reason": reason,
                        "slack": slack(chosen, self, sim), "bids": dict(self.bids),
                        "replies": dict(self.replies)}
            sim.decisions.append(decision)
            if sim.policy == "negotiation":
                for courier_id in before:
                    sim.send(self.id, courier_id, "SLOT_DECISION", sim.couriers[courier_id].order_id,
                             "Очередной доступ к погрузке определён", {"round": self.round_id,
                             "chosen": chosen, "reason": reason})
            end = sim.time + self.loading_minutes
            self.active[chosen] = end
            sim.loading_intervals.append({"warehouse": self.id, "courier": chosen,
                                          "order": courier.order_id, "start": sim.time, "end": end})
            sim.send(self.id, chosen, "LOAD_START", courier.order_id, "Погрузка началась")
