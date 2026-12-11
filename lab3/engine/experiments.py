from collections import defaultdict
from dataclasses import asdict
import csv
from hashlib import sha256
import json
from pathlib import Path
from statistics import mean, stdev

from .protocol import POLICIES
from .scenarios import SCENARIOS, demo_case, scenario_config, scenario_orders
from .simulation import Simulation


ROOT = Path(__file__).resolve().parents[1]


def dump_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def source_hash():
    digest = sha256()
    paths = sorted((ROOT / "engine").glob("*.py")) + [ROOT / "main.py", ROOT / "run_experiments.py"]
    for path in paths:
        digest.update(path.relative_to(ROOT).as_posix().encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def summarize(rows, groups):
    buckets = defaultdict(list)
    for row in rows:
        buckets[tuple(row[key] for key in groups)].append(row)
    result = []
    numeric = [key for key, value in rows[0].items()
               if isinstance(value, (int, float)) and key not in {*groups, "seed", "allocation_ms"}]
    for key, records in buckets.items():
        item = dict(zip(groups, key))
        item["runs"] = len(records)
        for metric in numeric:
            values = [r[metric] for r in records]
            item[metric + "_mean"] = mean(values)
            item[metric + "_sd"] = stdev(values) if len(values) > 1 else 0.0
        result.append(item)
    return result


def run_experiments(output=ROOT / "results/lr3", seeds=range(30), sensitivity=True):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    seeds = list(seeds)
    if not seeds or len(set(seeds)) != len(seeds):
        raise ValueError("Нужен непустой список неповторяющихся seed")
    rows, inputs, paired = [], [], []
    for scenario in SCENARIOS:
        config = scenario_config(scenario)
        for seed in seeds:
            orders = scenario_orders(config, seed)
            variants = []
            for policy in POLICIES:
                sim = Simulation(seed=seed, config=config, orders=orders, policy=policy)
                metrics = sim.run_until_finished()
                metrics.pop("allocation_ms", None)
                row = {"scenario": scenario, "seed": seed, "input_hash": sim.input_hash, **metrics}
                rows.append(row)
                variants.append(row)
                if seed == seeds[0]:
                    dump_json(output / f"trace_{scenario}_{policy}.json", sim.trace())
            if len({r["input_hash"] for r in variants}) != 1:
                raise AssertionError("Сравниваются разные исходные данные")
            inputs.append({"scenario": scenario, "seed": seed, "input_hash": variants[0]["input_hash"],
                           "configuration": config, "orders": [asdict(o) for o in orders]})
            before, _, after = variants
            paired.append({"scenario": scenario, "seed": seed,
                           **{key: after[key] - before[key] for key in
                              ("on_time_percent", "mean_lateness", "loading_wait", "wait_max", "completion_time")}})
        print(f"{SCENARIOS[scenario]}: {len(seeds)} seed × {len(POLICIES)} режима")
    write_csv(output / "runs.csv", rows)
    write_csv(output / "summary.csv", summarize(rows, ["scenario", "policy"]))
    write_csv(output / "paired.csv", paired)
    write_csv(output / "paired_summary.csv", summarize(paired, ["scenario"]))
    dump_json(output / "inputs.json", inputs)
    config, orders = demo_case()
    demonstration = {}
    for policy in POLICIES:
        sim = Simulation(config=config, orders=orders, policy=policy)
        sim.run_until_finished()
        demonstration[policy] = sim.trace()
    dump_json(output / "demo.json", demonstration)
    sensitivity_rows = []
    if sensitivity:
        config = scenario_config("burst")
        for limit in (1, 2, 4):
            for seed in seeds:
                sim = Simulation(seed=seed, config=config, orders=scenario_orders(config, seed),
                                 policy="negotiation", bypass_limit=limit)
                metrics = sim.run_until_finished()
                metrics.pop("allocation_ms", None)
                sensitivity_rows.append({"seed": seed, **metrics})
        write_csv(output / "sensitivity.csv", sensitivity_rows)
        write_csv(output / "sensitivity_summary.csv", summarize(sensitivity_rows, ["bypass_limit"]))
    dump_json(output / "metadata.json", {"source_sha256": source_hash(), "seeds": seeds,
              "policies": POLICIES, "scenarios": SCENARIOS, "main_runs": len(rows),
              "sensitivity_runs": len(sensitivity_rows), "bypass_limit": 2,
              "allocation": "centralized_hungarian", "step_minutes": 1,
              "message_delay_minutes": 0, "percentile": "nearest_rank",
              "spread": "sample_standard_deviation"})
    return rows
