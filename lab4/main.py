import argparse
import json
from pathlib import Path

from engine.faults import CASES
from engine.scenarios import scenario_config, scenario_orders
from engine.simulation import Simulation


ROOT = Path(__file__).resolve().parent


def show(sim):
    m = sim.metrics()
    print(f"\n{sim.time} мин. Статус: {sim.status}. Режим: {'защищённый' if sim.protected else 'базовый'}")
    print(f"Фактически доставлено: {m['actual_delivered']}/{m['total']}; "
          f"ложных завершений: {m['false_completions']}; нарушений целостности: {m['integrity_violations']}")
    print(f"Отклонено: {m['rejected_messages']}; повторов: {m['duplicates']}; "
          f"повторных отправок: {m['retries']}; резервных решений: {m['fallbacks']}")
    if sim.stop_reason:
        print(sim.stop_reason)
    for warehouse in sim.warehouses.values():
        print(f"{warehouse.id}: погрузка {warehouse.active}, очередь {warehouse.queue}")


def main():
    parser = argparse.ArgumentParser(description="Диверсионные испытания МАС доставки")
    parser.add_argument("--case", choices=CASES, default="lost_notice")
    parser.add_argument("--mode", choices=["baseline", "protected"], default="protected")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--compare", action="store_true")
    parser.add_argument("--trace", type=Path)
    args = parser.parse_args()
    config = scenario_config("burst")
    orders = scenario_orders(config, args.seed)
    if args.compare:
        print(CASES[args.case])
        print("Режим       Статус        Доставлено  Ложных  Нарушений  Время  Сообщений")
        for protected in (False, True):
            sim = Simulation(seed=args.seed, config=config, orders=orders, case=args.case, protected=protected)
            m = sim.execute()
            print(f"{'Защищённый' if protected else 'Базовый':11} {m['status']:13} {m['actual_delivered']:3}/{m['total']:<3} "
                  f"{m['false_completions']:7} {m['integrity_violations']:10} {m['completion_time']:6} {m['messages']:10}")
        return
    sim = Simulation(seed=args.seed, config=config, orders=orders, case=args.case, protected=args.mode == "protected")
    if args.run:
        sim.execute()
        show(sim)
    else:
        while True:
            show(sim)
            command = input("Enter — шаг; n 10 — 10 шагов; r — до конца; e — журнал защиты; m — сообщения; s — сохранить; q — выход: ").strip()
            if command == "q":
                break
            try:
                if not command:
                    sim.step()
                elif command.startswith("n "):
                    sim.step(int(command.split()[1]))
                elif command == "r":
                    sim.execute()
                elif command == "e":
                    for event in sim.security_log[-30:]:
                        print(json.dumps(event, ensure_ascii=False))
                elif command == "m":
                    for message in sim.messages[-25:]:
                        print(f"{message['time']:3} {message['uid']} {message['from']} → {message['to']} "
                              f"{message['type']} {message.get('outcome', '')}")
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
