from copy import deepcopy
from random import Random

from .model import Order, generate_orders


SCENARIOS = {"steady": "Равномерное поступление", "burst": "Пакетные заявки",
             "scarce": "Медленная погрузка", "extra_slot": "Дополнительное место"}


def scenario_config(name="burst"):
    if name not in SCENARIOS:
        raise ValueError("Неизвестный сценарий")
    config = {
        "warehouses": [{"id": "W1", "node": 0, "slots": 1, "loading_minutes": 6},
                       {"id": "W2", "node": 19, "slots": 1, "loading_minutes": 6}],
        "couriers": [{"id": f"C{i + 1:02}", "node": 0 if i < 6 else 19,
                      "capacity": 6, "speed": 1.0} for i in range(12)],
        "order_count": 64, "arrival_interval": 25, "batch_size": 8,
        "deadline_min": 35, "deadline_max": 140, "max_weight": 6, "service_minutes": 1
    }
    if name == "steady":
        config.update(arrival_interval=12, batch_size=2)
    elif name == "scarce":
        for warehouse in config["warehouses"]:
            warehouse["loading_minutes"] = 12
    elif name == "extra_slot":
        for warehouse in config["warehouses"]:
            warehouse["slots"] = 2
    return deepcopy(config)


def scenario_orders(config, seed):
    orders = generate_orders(config, seed)
    rng = Random(seed + 100000)
    for order in orders:
        due = rng.randint(35, 55) if rng.random() < 0.4 else rng.randint(100, 140)
        order.deadline = order.release_at + due
    return orders


def demo_case():
    config = scenario_config()
    config["warehouses"] = [{"id": "W1", "node": 0, "slots": 1, "loading_minutes": 6}]
    config["couriers"] = [{"id": f"C{i}", "node": 0, "capacity": 6, "speed": 1.0}
                          for i in range(1, 7)]
    config["order_count"] = 6
    deadlines = [100, 14, 20, 26, 32, 38]
    orders = [Order(f"O{i + 1}", 1, 1, 0, deadline, "W1") for i, deadline in enumerate(deadlines)]
    return config, orders
