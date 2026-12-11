import argparse
import csv
from pathlib import Path
import shutil
import subprocess


ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = {"steady": "Равномерно", "burst": "Пакетами", "scarce": "Погрузка 12 мин",
             "extra_slot": "Два места"}
POLICIES = {"fifo": "FIFO", "urgency": "Срочность", "negotiation": "Переговоры"}


def number(value, digits=1):
    return f"{float(value):.{digits}f}".replace(".", "{,}")


def table(path, columns, header, rows):
    source = "\\begin{tabular}{" + columns + "}\n\\toprule\n" + header + " \\\\\n\\midrule\n"
    source += "\n".join(rows) + "\n\\bottomrule\n\\end{tabular}\n"
    path.write_text(source, encoding="utf-8")


def make_tables():
    summary = list(csv.DictReader((ROOT / "results/lr3/summary.csv").open()))
    runs = list(csv.DictReader((ROOT / "results/lr3/runs.csv").open()))
    performance, fairness, communication = [], [], []
    previous = None
    for row in summary:
        scenario, policy = row["scenario"], row["policy"]
        label = SCENARIOS[scenario] if scenario != previous else ""
        if previous is not None and scenario != previous:
            for values in (performance, fairness, communication):
                values.append(r"\addlinespace[4pt]")
        prefix = [label, POLICIES[policy]]
        performance.append(" & ".join(prefix + [number(row["on_time_percent_mean"]) + r" $\pm$ " +
                           number(row["on_time_percent_sd"]), number(row["mean_lateness_mean"], 2),
                           number(row["completion_time_mean"])]) + r" \\")
        bypass = max(int(r["bypass_max"]) for r in runs if r["scenario"] == scenario and r["policy"] == policy)
        fairness.append(" & ".join(prefix + [number(row["loading_wait_mean"]), number(row["wait_p95_mean"]),
                        number(row["wait_max_mean"]), str(bypass)]) + r" \\")
        communication.append(" & ".join(prefix + [number(row["negotiation_messages_mean"]),
                             number(row["agreements_mean"]), number(row["arbitrations_mean"])]) + r" \\")
        previous = scenario
    docs = ROOT / "docs"
    table(docs / "performance_table.tex", "P{3.2cm}P{2.6cm}P{3.0cm}P{2.0cm}P{2.0cm}",
          r"Сценарий & Правило & $Q\pm s$, \% & $L$, мин & $T$, мин", performance)
    table(docs / "fairness_table.tex", "P{3.2cm}P{2.6cm}P{1.8cm}P{1.8cm}P{1.8cm}P{1.0cm}",
          r"Сценарий & Правило & $\bar W$ & $W_{95}$ & $W_{\max}$ & $b^*$", fairness)
    sensitivity = list(csv.DictReader((ROOT / "results/lr3/sensitivity_summary.csv").open()))
    values = [" & ".join([r["bypass_limit"], number(r["on_time_percent_mean"]),
                          number(r["mean_lateness_mean"], 2), number(r["wait_max_mean"]),
                          number(r["arbitrations_mean"])]) + r" \\" for r in sensitivity]
    table(docs / "sensitivity_table.tex", "P{1.0cm}P{2.4cm}P{2.4cm}P{2.7cm}P{2.6cm}",
          r"$B$ & $Q$, \% & $L$, мин & $W_{\max}$, мин & Арбитражей", values)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tables-only", action="store_true")
    parser.add_argument("--engine", default=shutil.which("tectonic") or shutil.which("xelatex"))
    args = parser.parse_args()
    make_tables()
    if not args.tables_only:
        if args.engine is None:
            parser.error("Для сборки PDF нужен Tectonic или XeLaTeX")
        command = [args.engine, "report_lr3.tex"]
        if "xelatex" in Path(args.engine).name:
            command = [args.engine, "-interaction=nonstopmode", "-halt-on-error", "report_lr3.tex"]
        subprocess.run(command, cwd=ROOT / "docs", check=True)


if __name__ == "__main__":
    main()
