import argparse
import json
from pathlib import Path

from engine.experiments import ROOT
from engine.protocol import POLICIES
from engine.scenarios import SCENARIOS, demo_case, scenario_config, scenario_orders
from engine.simulation import Simulation


def make_sim(args, policy):
    config, orders = demo_case() if args.scenario == "demo" else (
        scenario_config(args.scenario), None)
    if orders is None:
        orders = scenario_orders(config, args.seed)
    return Simulation(seed=args.seed, config=config, orders=orders,
                      policy=policy, bypass_limit=args.bypass_limit)


def show(sim):
    m = sim.metrics()
    print(f"\nВремя: {sim.time} мин. {POLICIES[sim.policy]}. Доставлено: {m['delivered']}/{m['total']}")
    print(f"В срок: {m['on_time_percent']:.1f}%. Ожидание: {m['loading_wait']:.1f} мин; максимум: {m['wait_max']}")
    for w in sim.warehouses.values():
        waiting = [f"{c}({sim.couriers[c].order_id},обгонов={sim.order(sim.couriers[c].order_id).bypasses})"
                   for c in w.queue]
        print(f"{w.id}: погрузка {dict(w.active)}, очередь {', '.join(waiting) or 'пуста'}")


def main():
    parser = argparse.ArgumentParser(description="Переговоры за погрузочные места")
    parser.add_argument("--scenario", choices=[*SCENARIOS, "demo"], default="burst")
    parser.add_argument("--policy", choices=POLICIES, default="negotiation")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--bypass-limit", type=int, default=2)
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--compare", action="store_true")
    parser.add_argument("--trace", type=Path)
    args = parser.parse_args()
    if args.compare:
        print("Режим                         В срок,%  Просрочка  Ожидание  Макс.ожид.  Макс.обгонов  Сообщ.перег.")
        for policy in POLICIES:
            sim = make_sim(args, policy)
            m = sim.run_until_finished()
            print(f"{POLICIES[policy]:29} {m['on_time_percent']:8.1f} {m['mean_lateness']:10.2f}"
                  f" {m['loading_wait']:9.2f} {m['wait_max']:12} {m['bypass_max']:13} {m['negotiation_messages']:12}")
        return
    sim = make_sim(args, args.policy)
    if args.run:
        sim.run_until_finished()
        show(sim)
    else:
        while True:
            show(sim)
            command = input("Enter — шаг; n 10 — 10 шагов; r — до конца; m — сообщения; d — решения; s — сохранить; q — выход: ").strip()
            if command == "q":
                break
            try:
                if not command:
                    sim.step()
                elif command.startswith("n "):
                    sim.step(int(command.split()[1]))
                elif command == "r":
                    sim.run_until_finished()
                elif command == "m":
                    for message in sim.messages[-30:]:
                        print(f"{message['time']:3} {message['from']} → {message['to']} {message['type']} {message['data']}")
                elif command == "d":
                    for decision in sim.decisions[-20:]:
                        print(json.dumps(decision, ensure_ascii=False))
                elif command == "s":
                    path = ROOT / "output/trace.json"
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(json.dumps(sim.trace(), ensure_ascii=False, indent=2), encoding="utf-8")
                    print(path)
                else:
                    print("Неизвестная команда")
            except (ValueError, IndexError) as error:
                print(f"Неверный ввод: {error}")
    if args.trace:
        args.trace.parent.mkdir(parents=True, exist_ok=True)
        args.trace.write_text(json.dumps(sim.trace(), ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
