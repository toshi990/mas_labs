import csv
import json
from pathlib import Path
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from engine.network import build_network


COLORS = ["#57768b", "#b28c63", "#729583"]
LABELS = ["FIFO", "Срочность", "Переговоры"]
POLICIES = ["fifo", "urgency", "negotiation"]
SCENARIOS = ["steady", "burst", "scarce", "extra_slot"]
TITLES = ["Равномерно", "Пакетами", "Погрузка 12 мин", "Два места"]
OUT = ROOT / "docs/figures"


def save(fig, name):
    for suffix in ("pdf", "png"):
        fig.savefig(OUT / f"{name}.{suffix}", dpi=190, bbox_inches="tight")
    plt.close(fig)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10,
                         "axes.spines.top": False, "axes.spines.right": False})
    nodes, edges = build_network()
    coordinates = {n["id"]: (n["id"] % 5, 3 - n["id"] // 5) for n in nodes}
    fig, ax = plt.subplots(figsize=(8.1, 3.8))
    for edge in edges:
        x1, y1 = coordinates[edge["a"]]
        x2, y2 = coordinates[edge["b"]]
        ax.plot([x1, x2], [y1, y2], color="#9caaa9", linewidth=1.4, zorder=0)
        ax.text((x1 + x2) / 2 + (0.07 if x1 == x2 else 0),
                (y1 + y2) / 2 + (0.12 if y1 == y2 else 0), str(edge["minutes"]),
                ha="center", va="center", fontsize=9, color="#626262")
    for node, (x, y) in coordinates.items():
        warehouse = node in (0, 19)
        ax.scatter(x, y, s=690 if warehouse else 400, marker="s" if warehouse else "o",
                   color=COLORS[0] if warehouse else "#eff2f1", edgecolor="#425767", linewidth=1.3, zorder=3)
        ax.text(x, y, str(node), ha="center", va="center", color="white" if warehouse else "#26333d", zorder=4)
    ax.text(-0.38, 3, "W1", ha="right", va="center", weight="bold", color=COLORS[0])
    ax.text(4.38, 0, "W2", ha="left", va="center", weight="bold", color=COLORS[0])
    ax.set(xlim=(-0.8, 4.8), ylim=(-0.35, 3.35))
    ax.axis("off")
    fig.tight_layout(pad=.5)
    save(fig, "network")
    rows = list(csv.DictReader((ROOT / "results/lr3/summary.csv").open()))
    lookup = {(r["scenario"], r["policy"]): r for r in rows}
    fig, ax = plt.subplots(figsize=(8.3, 3.05))
    for index, policy in enumerate(POLICIES):
        x = [i + (index - 1) * .24 for i in range(4)]
        values = [float(lookup[s, policy]["on_time_percent_mean"]) for s in SCENARIOS]
        errors = [float(lookup[s, policy]["on_time_percent_sd"]) for s in SCENARIOS]
        ax.bar(x, values, .23, color=COLORS[index], edgecolor="white", label=LABELS[index],
               yerr=errors, capsize=2, error_kw={"elinewidth": .8})
    ax.set_xticks(range(4), TITLES)
    ax.set(ylabel="Доставлено в срок, %", ylim=(0, 112))
    ax.set_axisbelow(True)
    ax.grid(axis="y", color="#e5e8e7", linewidth=.8)
    ax.legend(ncol=3, frameon=False, loc="upper center", bbox_to_anchor=(.5, 1.21))
    fig.tight_layout()
    save(fig, "on_time")
    traces = json.loads((ROOT / "results/lr3/demo.json").read_text())
    fig, ax = plt.subplots(figsize=(8.3, 2.55))
    for index, policy in enumerate(POLICIES):
        intervals = traces[policy]["loading_intervals"]
        for interval in intervals:
            protected = interval["order"] == "O1"
            ax.barh(2 - index, interval["end"] - interval["start"], left=interval["start"], height=.55,
                    color=COLORS[index], edgecolor="#26333d" if protected else "white",
                    linewidth=2 if protected else 1, hatch="///" if protected else "")
            ax.text((interval["start"] + interval["end"]) / 2, 2 - index, interval["order"],
                    ha="center", va="center", fontsize=10, color="white")
    ax.set_yticks([2, 1, 0], LABELS)
    ax.set(xticks=[2, 8, 14, 20, 26, 32, 38], xlim=(0, 40), xlabel="Модельное время, мин")
    ax.grid(axis="x", color="#eeeeee")
    ax.set_axisbelow(True)
    fig.tight_layout()
    save(fig, "demo_schedule")


if __name__ == "__main__":
    main()
