from collections import Counter, defaultdict
from dataclasses import asdict
import csv
from hashlib import sha256
import json
from pathlib import Path
from statistics import mean, stdev

from .faults import CASES
from .scenarios import scenario_config, scenario_orders
from .simulation import Simulation


ROOT = Path(__file__).resolve().parents[1]


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def source_hash():
    digest = sha256()
    for path in sorted((ROOT / "engine").glob("*.py")) + [ROOT / "main.py", ROOT / "run_experiments.py"]:
        digest.update(path.relative_to(ROOT).as_posix().encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def summary(rows, keys):
    buckets = defaultdict(list)
    for row in rows:
        buckets[tuple(row[key] for key in keys)].append(row)
    numeric = [k for k, v in rows[0].items() if isinstance(v, (int, float)) and k not in {*keys, "seed"}]
    result = []
    for group, records in buckets.items():
        item = dict(zip(keys, group))
        item["runs"] = len(records)
        for metric in numeric:
            values = [r[metric] for r in records]
            item[metric + "_mean"] = mean(values)
            item[metric + "_sd"] = stdev(values) if len(values) > 1 else 0.0
        result.append(item)
    return result


def run_experiments(output=ROOT / "results/lr4", seeds=range(30)):
    seeds = list(seeds)
    if not seeds or len(set(seeds)) != len(seeds):
        raise ValueError("Нужен непустой список неповторяющихся seed")
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    config = scenario_config("burst")
    inputs, rows, pairs, statuses, event_traces = [], [], [], [], []
    for seed in seeds:
        orders = scenario_orders(config, seed)
        inputs.append({"seed": seed, "configuration": config, "orders": [asdict(o) for o in orders]})
    for case in CASES:
        for seed in seeds:
            orders = scenario_orders(config, seed)
            pair = []
            for protected in (False, True):
                sim = Simulation(seed=seed, config=config, orders=orders, case=case, protected=protected)
                metrics = sim.execute()
                if case != "clean" and not metrics["attack_activated"]:
                    raise AssertionError(f"Воздействие не активировалось: {case}, {seed}")
                if protected and metrics["integrity_violations"]:
                    raise AssertionError(f"Защищённый режим нарушил целостность: {case}, {seed}")
                row = {"seed": seed, "input_hash": sim.input_hash, **metrics}
                rows.append(row)
                pair.append(row)
                statuses.append({"case": case, "protected": int(protected), "seed": seed, "status": sim.status})
                event_traces.append({"case": case, "protected": int(protected), "seed": seed,
                                     "status": sim.status, "security_log": sim.security_log,
                                     "integrity_findings": sim.integrity_findings()})
                if seed == seeds[0]:
                    write_json(output / f"trace_{case}_{'protected' if protected else 'baseline'}.json", sim.trace())
            before, after = pair
            if before["input_hash"] != after["input_hash"]:
                raise AssertionError("Входы базового и защищённого режима различаются")
            pairs.append({"case": case, "seed": seed, **{metric: after[metric] - before[metric] for metric in
                          ("actual_percent", "on_time_percent", "messages", "completion_time", "integrity_violations")}})
        print(f"{CASES[case]}: {len(seeds)} seed × 2 режима")
    write_csv(output / "runs.csv", rows)
    write_csv(output / "summary.csv", summary(rows, ["case", "protected"]))
    write_csv(output / "paired.csv", pairs)
    write_csv(output / "paired_summary.csv", summary(pairs, ["case"]))
    write_csv(output / "statuses.csv", statuses)
    write_json(output / "inputs.json", inputs)
    with (output / "event_traces.jsonl").open("w", encoding="utf-8") as stream:
        for item in event_traces:
            stream.write(json.dumps(item, ensure_ascii=False, separators=(",", ":")) + "\n")
    status_counts = Counter((r["case"], r["protected"], r["status"]) for r in rows)
    write_json(output / "metadata.json", {"seeds": seeds, "runs": len(rows), "cases": CASES,
               "source_sha256": source_hash(), "workload": "burst", "orders": 64,
               "allocation": "centralized_hungarian", "loading_policy": "negotiation", "bypass_limit": 2,
               "retry_interval": 3, "max_attempts": 3, "arbiter_outage_minutes": 30,
               "time_limit": 2000, "step_minutes": 1, "normal_message_delay": 0,
               "status_counts": [{"case": c, "protected": p, "status": s, "count": n}
                                 for (c, p, s), n in status_counts.items()]})
    return rows
