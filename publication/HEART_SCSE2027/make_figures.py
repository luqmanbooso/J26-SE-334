"""Figures for the HEART SCSE 2027 paper. Data figures read result files; nothing is typed in.

Run:  python publication/HEART_SCSE2027/make_figures.py
"""
import json
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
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


def box(ax, x, y, w, h, text, fc="#ffffff", ec=INK2, size=7, title=None):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.01,rounding_size=0.06",
                                fc=fc, ec=ec, lw=0.9))
    if title:
        ax.text(x + w / 2, y + h - 0.32, title, ha="center", va="top", fontsize=size, fontweight="bold", color=INK)
        ax.text(x + w / 2, y + (h - 0.55) / 2, text, ha="center", va="center", fontsize=size - 0.8,
                color=INK, linespacing=1.15)
    else:
        ax.text(x + w / 2, y + h / 2, text, ha="center", va="center", fontsize=size, color=INK, linespacing=1.15)


def arrow(ax, x1, y1, x2, y2, label=None, lx=0.0, ly=0.0, ha="center", dashed=False):
    ax.annotate("", xy=(x2, y2), xytext=(x1, y1),
                arrowprops=dict(arrowstyle="-|>", color=INK2, lw=0.8, mutation_scale=7,
                                linestyle=(0, (3, 2)) if dashed else "-"))
    if label:
        ax.text((x1 + x2) / 2 + lx, (y1 + y2) / 2 + ly, label, fontsize=6.2, color=INK2, ha=ha,
                va="center", style="italic")


def fig_architecture():
    fig, ax = plt.subplots(figsize=(COL_W, 3.9))
    ax.set_xlim(0, 11.0); ax.set_ylim(0, 13.4); ax.axis("off"); ax.grid(False)
    fs = 7.4
    # pre-release exploration
    box(ax, 0.0, 10.4, 4.85, 2.9, "step-armed network, system,\ninterruption and context\nstressors; event log and\nfailure attribution",
        fc="#eef5fd", ec=S1, size=fs, title="C1 Environment")
    box(ax, 5.35, 10.4, 4.85, 2.9, "Markov stress state drives\ntouch scatter, delays,\nhesitation and rage taps\nfrom measured UI delay",
        fc="#fef1ea", ec=S2, size=fs, title="C2 Interaction")
    box(ax, 0.0, 6.9, 10.2, 1.5, "Android device / emulator + app under test\n(adb shell, emulator console, chaos proxy)", fc="#f6f6f6", size=fs - 0.6)
    arrow(ax, 2.4, 10.4, 2.4, 8.4, "conditions", lx=0.15, ha="left")
    arrow(ax, 6.6, 10.4, 6.6, 8.4, "taps, swipes", lx=-0.15, ha="right")
    arrow(ax, 8.9, 8.4, 8.9, 10.4, "frame probe", lx=-0.15, ha="right")
    # judging and turning failures into tests
    box(ax, 0.0, 2.9, 4.6, 2.6, "Qwen2-VL-2B + LoRA on\nscreenshot and pruned\nhierarchy; fully offline",
        fc="#e6f8f4", ec=S3, size=fs, title="C3 Visual oracle")
    box(ax, 5.6, 2.9, 4.6, 2.6, "crash journeys \u2192 Appium\ntests (local Qwen3-8B);\nlocator healing with refusal",
        fc="#fef8e6", ec=S4, size=fs, title="C4 Synthesis + healing")
    arrow(ax, 2.4, 6.9, 2.4, 5.5, "screen + hierarchy", lx=0.15, ha="left")
    arrow(ax, 4.6, 4.0, 5.6, 4.0)
    box(ax, 5.6, 0.0, 4.6, 1.3, "production crash telemetry\n(Sentry / Crashlytics)", size=fs - 0.6)
    arrow(ax, 7.9, 1.3, 7.9, 2.9)
    box(ax, 0.0, 0.0, 4.6, 1.3, "regression tests\nthat heal or refuse", size=fs - 0.6)
    arrow(ax, 5.6, 3.2, 4.0, 1.3)
    # journey seed back to C1/C2
    ax.plot([10.2, 10.5, 10.5], [4.2, 4.2, 11.9], color=INK2, lw=0.8, linestyle=(0, (3, 2)))
    arrow(ax, 10.5, 11.9, 10.2, 11.9, dashed=True)
    ax.text(10.8, 9.2, "journey seed", fontsize=6.2, color=INK2, rotation=90, ha="center", va="center", style="italic")
    fig.savefig(os.path.join(FIG, "fig1_architecture.png"), bbox_inches="tight", pad_inches=0.02)
    plt.close(fig)


def fig_joint():
    """Mean adaptive-arm stress and miss rate per session, nominal vs C1 stress (live joint sessions)."""
    path = os.path.join(REPO, "env testing", "results", "joint_c1_c2_experiment.json")
    if not os.path.exists(path):
        print("joint results not yet available; fig2 skipped")
        return
    d = json.load(open(path, encoding="utf-8"))
    arms = [("noise-only", "noise only"), ("static-stress", "static 0.45"), ("full-adaptive", "adaptive")]
    conds = [("NOMINAL", "nominal device", S1, "o"), ("STRESS", "C1 CPU + RAM stress", S2, "s")]
    fig, axes = plt.subplots(1, 2, figsize=(COL_W, 1.75))
    for ax, metric, label in [(axes[0], "mean_stress", "mean stress s"), (axes[1], "mean_ui_delay_ms", "mean UI delay (ms)")]:
        for k, (cond, clabel, col, mk) in enumerate(conds):
            for i, (arm, _) in enumerate(arms):
                vals = [s["arms"][arm][metric] for s in d["sessions"] if s["condition"] == cond
                        and s["arms"][arm][metric] is not None]
                xs = [i + (k - 0.5) * 0.28] * len(vals)
                ax.scatter(xs, vals, s=14, marker=mk, color=col, edgecolor="white", linewidth=0.6, zorder=3,
                           label=clabel if i == 0 else None)
        ax.set_xticks(range(3)); ax.set_xticklabels([a[1] for a in arms], fontsize=6.5)
        ax.set_ylabel(label, fontsize=7); ax.tick_params(labelsize=6.5)
        ax.grid(axis="x", visible=False)
    axes[0].set_ylim(-0.03, 1.0)
    axes[0].legend(fontsize=6.3, loc="upper left", handletextpad=0.2, borderaxespad=0.1)
    fig.tight_layout(w_pad=0.8)
    fig.savefig(os.path.join(FIG, "fig2_joint.png"), bbox_inches="tight", pad_inches=0.02)
    plt.close(fig)


if __name__ == "__main__":
    fig_architecture()
    fig_joint()
    print("figures in", FIG)
