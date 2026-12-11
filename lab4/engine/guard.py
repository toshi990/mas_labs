from math import isclose, isfinite

from .protocol import slack


PERMISSIONS = {
    "TASK_OFFER": ("dispatcher", "courier"), "ACCEPT": ("courier", "dispatcher"),
    "TASK_COMMIT": ("dispatcher", "courier"), "DELIVERED": ("courier", "dispatcher"),
    "LOAD_REQUEST": ("courier", "warehouse"), "QUEUED": ("warehouse", "courier"),
    "LOAD_START": ("warehouse", "courier"), "LOAD_DONE": ("warehouse", "courier"),
    "SLOT_CFP": ("warehouse", "courier"), "SLOT_BID": ("courier", "warehouse"),
    "YIELD_REQUEST": ("warehouse", "courier"), "YIELD_ACCEPT": ("courier", "warehouse"),
    "YIELD_REFUSE": ("courier", "warehouse"), "SLOT_DECISION": ("warehouse", "courier"),
    "ARBITRATION_REQUEST": ("warehouse", "arbiter"), "ARBITRATION_DECISION": ("arbiter", "warehouse"),
    "NOTICE_ACK": ("courier", "warehouse")
}


class MessageGuard:
    def __init__(self):
        self.seen = set()

    @staticmethod
    def role(agent_id, sim):
        if agent_id in {"dispatcher", "arbiter"}:
            return agent_id
        if agent_id in sim.couriers:
            return "courier"
        if agent_id in sim.warehouses:
            return "warehouse"
        return None

    def validate(self, message, origin, sim):
        sender, recipient, kind = message["from"], message["to"], message["type"]
        if origin != sender:
            return "origin_mismatch"
        if kind not in PERMISSIONS or (self.role(sender, sim), self.role(recipient, sim)) != PERMISSIONS[kind]:
            return "role_not_allowed"
        if message["uid"] in self.seen:
            return "duplicate"
        data = message["data"]
        order = sim.order_index.get(message["order_id"])
        if not isinstance(data, dict):
            return "invalid_payload"
        if kind not in {"ARBITRATION_REQUEST"} and order is None:
            return "unknown_order"
        if kind == "DELIVERED" and not sim.physical_handover(sender, message["order_id"]):
            return "handover_not_observed"
        if kind in {"LOAD_START", "LOAD_DONE"}:
            courier, warehouse = sim.couriers[recipient], sim.warehouses[sender]
            if (courier.order_id != order.id or order.warehouse != sender or courier.node != warehouse.node
                    or order.status != "assigned" or order.courier != recipient):
                return "loading_context_mismatch"
            if kind == "LOAD_START" and (courier.state != "waiting_loading" or
                                        warehouse.active.get(recipient) != sim.time + warehouse.loading_minutes):
                return "loading_not_reserved"
            if kind == "LOAD_DONE":
                pending = sim.pending_notices.get(message["uid"])
                if courier.state != "awaiting_notice" or pending is None:
                    return "loading_not_completed"
                if not any(i["order"] == order.id and i["courier"] == recipient and i["end"] <= sim.time
                           for i in sim.loading_intervals):
                    return "loading_not_completed"
        if kind == "NOTICE_ACK":
            notice = sim.pending_notices.get(data.get("ack"))
            if notice is None or (notice["message"]["to"], notice["message"]["from"],
                                  notice["message"]["order_id"]) != (sender, recipient, order.id):
                return "ack_context_mismatch"
        if kind in {"SLOT_BID", "YIELD_ACCEPT", "YIELD_REFUSE", "ARBITRATION_DECISION"}:
            warehouse = sim.warehouses[recipient]
            if type(data.get("round")) is not int or data["round"] != warehouse.round_id:
                return "stale_round"
        if kind == "SLOT_BID":
            value = data.get("slack")
            if type(value) not in (int, float) or not isfinite(value):
                return "invalid_bid"
            if (sender not in warehouse.queue or sender in warehouse.bids
                    or sim.couriers[sender].order_id != order.id
                    or not isclose(value, slack(sender, warehouse, sim))):
                return "bid_context_mismatch"
        if kind in {"YIELD_ACCEPT", "YIELD_REFUSE"}:
            if sender not in warehouse.expected_replies or sender in warehouse.replies:
                return "unexpected_yield_reply"
        if kind == "ARBITRATION_DECISION":
            protected = [c for c in warehouse.queue
                         if sim.order(sim.couriers[c].order_id).bypasses >= sim.bypass_limit]
            expected = protected[0] if protected else warehouse.urgent(sim)
            if data.get("chosen") != expected:
                return "arbitration_rule_mismatch"
        return None
