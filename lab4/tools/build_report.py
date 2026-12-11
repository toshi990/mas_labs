import argparse
import csv
from pathlib import Path
import shutil
import subprocess


ROOT = Path(__file__).resolve().parents[1]
CASES = {"clean": "Без воздействий", "false_delivery": "Ложная доставка",
         "replay_start": "Повтор команды", "lost_notice": "Потеря уведомления",
         "arbiter_outage": "Отказ арбитра", "forged_authority": "Подмена полномочий",
         "permanent_loss": "Постоянная потеря"}


def number(value, digits=1):
    return f"{float(value):.{digits}f}".replace(".", "{,}")


def table(path, columns, header, rows):
    source = "\\begin{tabular}{" + columns + "}\n\\toprule\n" + header + " \\\\\n\\midrule\n"
    source += "\n".join(rows) + "\n\\bottomrule\n\\end{tabular}\n"
    path.write_text(source, encoding="utf-8")


def make_tables():
    runs = list(csv.DictReader((ROOT / "results/lr4/runs.csv").open()))
    summary = list(csv.DictReader((ROOT / "results/lr4/summary.csv").open()))
    reliability, performance = [], []
    previous = None
    for row in summary:
        case, mode = row["case"], int(row["protected"])
        label = CASES[case] if case != previous else ""
        if previous is not None and case != previous:
            reliability.append(r"\addlinespace[4pt]")
        selected = [r for r in runs if r["case"] == case and int(r["protected"]) == mode]
        bad_runs = sum(int(r["integrity_violations"]) > 0 for r in selected)
        success = sum(int(r["completed"]) for r in selected)
        reliability.append(" & ".join([label, "С защитой" if mode else "Базовая", f"{success}/{len(selected)}",
                            number(row["actual_percent_mean"]), f"{bad_runs}/{len(selected)}"]) + r" \\")
        if mode:
            performance.append(" & ".join([CASES[case], number(row["on_time_percent_mean"]),
                              number(row["completion_time_mean"]), number(row["messages_mean"]),
                              number(row["retries_mean"]), number(row["fallbacks_mean"])]) + r" \\")
        previous = case
    docs = ROOT / "docs"
    table(docs / "reliability_table.tex", "P{3.8cm}P{2.0cm}P{2.4cm}P{2.5cm}P{2.8cm}",
          r"Сценарий & Версия & Полностью успешно & Доставлено, \% & С нарушением целостности", reliability)
    table(docs / "performance_table.tex", "P{3.7cm}P{1.6cm}P{1.7cm}P{2.0cm}P{1.8cm}P{1.8cm}",
          r"Сценарий & $Q$, \% & $t_e$, мин & $M$, шт. & Повторов & Резервных решений", performance)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tables-only", action="store_true")
    parser.add_argument("--engine", default=shutil.which("tectonic") or shutil.which("xelatex"))
    args = parser.parse_args()
    make_tables()
    if not args.tables_only:
        if args.engine is None:
            parser.error("Для сборки PDF нужен Tectonic или XeLaTeX")
        command = [args.engine, "report_lr4.tex"]
        if "xelatex" in Path(args.engine).name:
            command = [args.engine, "-interaction=nonstopmode", "-halt-on-error", "report_lr4.tex"]
        subprocess.run(command, cwd=ROOT / "docs", check=True)


if __name__ == "__main__":
    main()
