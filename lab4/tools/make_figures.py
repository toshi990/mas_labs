import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs/figures"
CASES = ["clean", "false_delivery", "replay_start", "lost_notice", "arbiter_outage", "forged_authority", "permanent_loss"]
LABELS = ["Без воздействий", "Ложная доставка", "Повтор команды", "Потеря уведомления",
          "Отказ арбитра", "Подмена полномочий", "Постоянная потеря"]
COLORS = ["#aa7f68", "#577e82"]


def save(fig, name):
    OUT.mkdir(parents=True, exist_ok=True)
    for suffix in ("pdf", "png"):
        fig.savefig(OUT / f"{name}.{suffix}", dpi=180, bbox_inches="tight")
    plt.close(fig)


def box(ax, x, y, w, h, text, fill="#eef2f2", fontsize=11):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.02,rounding_size=0.05",
                               facecolor=fill, edgecolor="#596a70", linewidth=1))
    ax.text(x + w / 2, y + h / 2, text, ha="center", va="center", fontsize=fontsize)


def arrow(ax, start, end, label=None, text_position=None):
    ax.add_patch(FancyArrowPatch(start, end, arrowstyle="-|>", mutation_scale=12, color="#667980", linewidth=1))
    if label:
        x, y = text_position or ((start[0] + end[0]) / 2, (start[1] + end[1]) / 2)
        ax.text(x, y, label, ha="center", va="center", fontsize=9,
                bbox={"facecolor": "white", "edgecolor": "none", "pad": 1})


def main():
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10,
                         "axes.spines.top": False, "axes.spines.right": False})
    summary = list(csv.DictReader((ROOT / "results/lr4/summary.csv").open()))
    lookup = {(r["case"], int(r["protected"])): r for r in summary}
    fig, axes = plt.subplots(1, 2, figsize=(8.7, 4), sharey=True)
    for mode in (0, 1):
        y = [i + (mode - .5) * .32 for i in range(len(CASES))]
        axes[0].barh(y, [100 * float(lookup[c, mode]["completed_mean"]) for c in CASES], height=.3,
                     color=COLORS[mode], label="Базовая" if mode == 0 else "С защитой")
        axes[1].barh(y, [float(lookup[c, mode]["actual_percent_mean"]) for c in CASES], height=.3,
                     color=COLORS[mode])
    axes[0].set_yticks(range(len(CASES)), LABELS)
    axes[0].invert_yaxis()
    for ax in axes:
        ax.set(xlim=(0, 105), xticks=[0, 50, 100])
        ax.grid(axis="x", color="#e5e8e7")
        ax.set_axisbelow(True)
    axes[0].set_title("Полностью успешные запуски, %", fontsize=10)
    axes[1].set_title("Фактически доставленные заказы, %", fontsize=10)
    axes[0].legend(ncol=2, loc="lower left", bbox_to_anchor=(.15, 1.07), frameon=False)
    fig.tight_layout(w_pad=1.0)
    save(fig, "outcomes")
    fig, ax = plt.subplots(figsize=(8.3, 3.0))
    ax.set(xlim=(0, 10), ylim=(.25, 3.65))
    ax.axis("off")
    box(ax, .1, 2.65, 2.0, .7, "Сообщение\n+ источник канала")
    box(ax, 2.85, 2.65, 2.1, .7, "Источник\nи роль")
    box(ax, 5.75, 2.65, 1.85, .7, "UID уже\nобработан?")
    box(ax, 8.3, 2.65, 1.55, .7, "Контекст\nи действие")
    box(ax, 2.85, .65, 2.1, .75, "Отклонить\nи записать причину", "#f2e7e1")
    box(ax, 5.75, .65, 1.85, .75, "Не повторять\nдействие", "#e4efeb")
    arrow(ax, (2.1, 3), (2.85, 3))
    arrow(ax, (4.95, 3), (5.75, 3), "да", (5.35, 3.2))
    arrow(ax, (3.9, 2.65), (3.9, 1.4), "ошибка", (3.9, 2))
    arrow(ax, (7.6, 3), (8.3, 3), "нет", (7.95, 3.2))
    arrow(ax, (6.68, 2.65), (6.68, 1.4), "да", (6.9, 2))
    ax.text(8.95, 1.85, "LOAD_DONE\nподтверждается ACK", ha="center", fontsize=9)
    arrow(ax, (9.05, 2.65), (9.05, 2.25))
    fig.tight_layout(pad=.2)
    save(fig, "message_gate")
    trace = json.loads((ROOT / "results/lr4/trace_permanent_loss_protected.json").read_text())
    first_drop = next(e for e in trace["security_log"] if e["type"] == "PACKET_DROPPED")
    uid = first_drop["uid"]
    points = [(0, "Попытка 1\nпакет потерян"), (3, "Попытка 2\nпакет потерян"),
              (6, "Попытка 3\nпакет потерян"), (9, "Лимит исчерпан\nизоляция курьера")]
    fig, ax = plt.subplots(figsize=(8.1, 2.0))
    ax.plot([0, 9], [0, 0], color="#8a9d9f", linewidth=2)
    for index, (time, label) in enumerate(points):
        ax.scatter(time, 0, s=75, color=COLORS[1] if index == 3 else COLORS[0], zorder=3)
        ax.text(time, .2, label, ha="center", va="bottom", fontsize=9)
        ax.text(time, -.18, f"t = {first_drop['time'] + time}", ha="center", va="top", fontsize=9)
    ax.set(xlim=(-1, 10), ylim=(-.5, .85))
    ax.axis("off")
    ax.text(4.5, -.5, "Остальные курьеры продолжают работу", ha="center", fontsize=10)
    fig.tight_layout(pad=.2)
    save(fig, "retry_timeline")


if __name__ == "__main__":
    main()
