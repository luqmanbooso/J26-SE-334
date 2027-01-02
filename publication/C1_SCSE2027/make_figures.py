"""Figures for the C1 SCSE 2027 paper. Every number is read from env testing/results/*.json.

Run:  python publication/C1_SCSE2027/make_figures.py
"""
import json
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(HERE, "..", "..", "env testing", "results")
FIG = os.path.join(HERE, "figures")
os.makedirs(FIG, exist_ok=True)

# Reference categorical palette (dataviz skill, light mode), fixed order.
S1, S2, S3, S4 = "#257de0", "#f47230", "#00b894", "#f2a600"
INK, INK2, GRID = "#191919", "#666666", "#e5e5e5"
plt.rcParams.update({
    "font.family": "Times New Roman", "font.size": 8, "axes.edgecolor": INK2, "axes.labelcolor": INK,
    "xtick.color": INK2, "ytick.color": INK2, "axes.spines.top": False, "axes.spines.right": False,
    "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6, "axes.axisbelow": True,
    "savefig.dpi": 600, "legend.frameon": False,
})
COL_W = 3.45  # IEEE single column, inches


def box(ax, x, y, w, h, text, fc="#ffffff", ec=INK2, bold=False, size=7):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.01,rounding_size=0.05",
                                fc=fc, ec=ec, lw=0.8))
    ax.text(x + w / 2, y + h / 2, text, ha="center", va="center", fontsize=size,
            fontweight="bold" if bold else "normal", color=INK, linespacing=1.15)


def arrow(ax, x1, y1, x2, y2, label=None, lx=0, ly=0):
    ax.annotate("", xy=(x2, y2), xytext=(x1, y1),
                arrowprops=dict(arrowstyle="-|>", color=INK2, lw=0.8, mutation_scale=7))
    if label:
        ax.text((x1 + x2) / 2 + lx, (y1 + y2) / 2 + ly, label, fontsize=6, color=INK2, ha="center",
                style="italic")


def fig_architecture():
    fig, ax = plt.subplots(figsize=(COL_W, 3.35))
    ax.set_xlim(0, 10.45); ax.set_ylim(0, 12.2); ax.axis("off"); ax.grid(False)
    fs = 7.5
    box(ax, 0.0, 10.9, 4.6, 1.2, "Test runner", size=fs)
    box(ax, 5.4, 10.9, 4.6, 1.2, "Step-tagged profile\n(YAML / JSON)", size=fs)
    box(ax, 0.0, 8.7, 10.0, 1.3, "Orchestrator + step scheduler", fc="#eef5fd", ec=S1, bold=True, size=fs)
    arrow(ax, 2.3, 10.9, 2.3, 10.0); ax.text(2.5, 10.4, "trigger_step(s)", fontsize=6.5, color=INK2, style="italic")
    arrow(ax, 7.7, 10.9, 7.7, 10.0); ax.text(7.9, 10.4, "arm", fontsize=6.5, color=INK2, style="italic")
    fams = [("Network", "delay, speed, loss, DNS"), ("System", "CPU, RAM, I/O, thermal"),
            ("Interruption", "call, SMS, background"), ("Context", "rotation, font, locale")]
    for i, (h, t) in enumerate(fams):
        x, y = (0.0 if i % 2 == 0 else 5.1), (6.75 if i < 2 else 5.15)
        box(ax, x, y, 4.9, 1.35, f"{h}\n{t}", size=fs - 0.5)
    arrow(ax, 5.0, 8.7, 5.0, 8.15)
    box(ax, 0.0, 3.0, 10.0, 1.4, "Android device / AVD + app under test\n(adb shell, emulator console, chaos proxy)", fc="#f6f6f6", size=fs - 0.5)
    arrow(ax, 5.0, 5.15, 5.0, 4.4)
    box(ax, 0.0, 1.35, 4.9, 1.1, "Response monitor", size=fs)
    box(ax, 5.1, 1.35, 4.9, 1.1, "Timestamped event log", size=fs)
    arrow(ax, 2.45, 3.0, 2.45, 2.45)
    arrow(ax, 4.9, 1.9, 5.1, 1.9)
    box(ax, 1.5, 0.0, 7.0, 0.95, "Attribution engine \u2192 report", fc="#fff4ec", ec=S2, bold=True, size=fs)
    arrow(ax, 7.55, 1.35, 6.5, 0.95)
    ax.annotate("", xy=(10.3, 2.45), xytext=(10.3, 8.7),
                arrowprops=dict(arrowstyle="-|>", color=INK2, lw=0.8, ls=(0, (2, 2)), mutation_scale=7))
    fig.savefig(os.path.join(FIG, "fig1_architecture.png"), bbox_inches="tight", pad_inches=0.02)
    plt.close(fig)


def fig_step_sync():
    path = os.path.join(RES, "step_sync_experiment.json")
    if not os.path.exists(path):
        return
    d = json.load(open(path))
    scheds = [("STEP_ARMED", "Step-armed\n(C1)", S1, "o"), ("TIME_OFFSET", "Time\noffset", S2, "s"),
              ("RANDOM_TIME", "Random\ntime", S3, "^")]
    fig, axes = plt.subplots(1, 2, figsize=(COL_W, 2.25), sharey=True)
    import random as _r
    rng = _r.Random(1)
    for ax, load, title in zip(axes, ("NOMINAL", "CPU70"), ("Idle device", "70% CPU load")):
        runs = [r for r in d["runs"] if r["load"] == load]
        LIM = 4.0
        ax.axhspan(0, 1, color="#e9e9e9", zorder=0, lw=0)
        ax.axhline(0, color=INK2, lw=0.6); ax.axhline(1, color=INK2, lw=0.6)
        for i, (key, label, col, mk) in enumerate(scheds):
            cell = [r for r in runs if r["scheduler"] == key and r["inject_done_s"] is not None]
            ys = []
            for r in cell:
                a, b = r["target_window_s"]
                ys.append(max(-LIM, min(LIM, (r["inject_done_s"] - a) / (b - a))))
            xs = [i + rng.uniform(-0.2, 0.2) for _ in ys]
            hit = [r["hit"] for r in cell]
            ax.scatter([x for x, h in zip(xs, hit) if h], [y for y, h in zip(ys, hit) if h], s=11, marker=mk,
                       color=col, edgecolor="white", linewidth=0.4, zorder=3)
            ax.scatter([x for x, h in zip(xs, hit) if not h], [y for y, h in zip(ys, hit) if not h], s=11,
                       marker=mk, facecolor="white", edgecolor=col, linewidth=0.8, zorder=3)
            sm = d["summary"][f"{load}/{key}"]
            ax.text(i, 1.02, f"{sm['hits']}/{sm['n']}", transform=ax.get_xaxis_transform(), ha="center",
                    va="bottom", fontsize=7.5, color=INK)
        ax.set_ylim(-LIM - 0.3, LIM + 0.3)
        ax.set_yticks([-4, -2, 0, 1, 2, 4])
        ax.set_xticks(range(3)); ax.set_xticklabels([s[1] for s in scheds], fontsize=7.5)
        ax.set_xlim(-0.55, 2.55)
        ax.set_title(title, fontsize=8, pad=13, color=INK)
        ax.grid(axis="x", visible=False)
    axes[0].set_ylabel("Position in step 3 (0 = start, 1 = end)", fontsize=8)
    axes[1].text(2.52, 0.5, "step 3", fontsize=6.5, color=INK2, va="center", ha="right")
    fig.tight_layout(pad=0.3, w_pad=0.6)
    fig.savefig(os.path.join(FIG, "fig2_step_sync.png"), bbox_inches="tight", pad_inches=0.02)
    plt.close(fig)


if __name__ == "__main__":
    fig_architecture()
    fig_step_sync()
    print("ok")
