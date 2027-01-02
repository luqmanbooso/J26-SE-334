"""Figures for a stress timeline.

One plotting path serves three outputs: the live view during a run, the figures
in the run report, and the figures in the thesis. Nothing here is specific to
any of them, so none of it is duplicated.
"""
import matplotlib

matplotlib.use("Agg")  # overridden by the live view when a display exists

import matplotlib.patches as patches  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402

STATE_COLOUR = {
    "calm": "#14803A",
    "impatient": "#B45309",
    "frustrated": "#C01919",
    "static": "#5b6b7c",
}


def plot_timeline(timeline, target, title=None, path=None):
    """Two panels: stress against time with the app's response, and where the taps landed."""
    records = timeline.records
    if not records:
        raise ValueError("timeline is empty")

    steps = range(len(records))
    stress = [r.stress_s for r in records]
    delays = [r.ui_delay_ms for r in records]

    fig, (top, bottom) = plt.subplots(
        2, 1, figsize=(11, 8), gridspec_kw={"height_ratios": [1, 1.25]}
    )

    # --- stress over time, banded by cognitive state ---
    for i, r in enumerate(records):
        top.axvspan(i - 0.5, i + 0.5, color=STATE_COLOUR.get(r.cognitive_state, "#999"),
                    alpha=0.13, linewidth=0)
    top.plot(steps, stress, color="#0E7C86", linewidth=2.2, label="stress $s$", zorder=3)
    top.set_ylim(0, 1.02)
    top.set_ylabel("stress $s$")
    top.set_xlabel("action")
    top.grid(alpha=0.25, linestyle="--")

    response = top.twinx()
    # A frozen app gives no first response to measure, only the time until it had
    # finished reacting. Without the bars a freeze would be a gap in the line.
    finished = [(i, r.response_ms) for i, r in enumerate(records) if r.response_ms is not None]
    if finished:
        response.bar(*zip(*finished), width=0.5, color="#6D28D9", alpha=0.18, linewidth=0)
    response.plot(steps, delays, color="#6D28D9", linewidth=1.1, marker=".",
                  alpha=0.75, label="UI response (ms)")
    highest = max([ms for _, ms in finished] + [d for d in delays if d is not None], default=0)
    response.set_ylim(0, 1.32 * highest or 1)       # leaves room for the legend
    response.set_ylabel("app (ms)" if finished else "UI response (ms)", color="#6D28D9")
    response.tick_params(axis="y", colors="#6D28D9")

    handles = [plt.Line2D([], [], color="#0E7C86", lw=2.2, label="stress $s$"),
               plt.Line2D([], [], color="#6D28D9", lw=1.1, marker=".", label="UI response (ms)")]
    if finished:
        handles.append(patches.Patch(color="#6D28D9", alpha=0.3,
                                     label="until the app had finished reacting (ms)"))
    handles += [patches.Patch(color=c, alpha=0.3, label=n)
                for n, c in STATE_COLOUR.items()
                if any(r.cognitive_state == n for r in records)]
    response.legend(handles=handles, loc="upper left", fontsize=8, ncol=2)
    top.set_title(title or "Cognitive state and input distortion over a run", fontsize=12)

    # --- where the taps landed ---
    # A swipe has no target to hit or miss, so only taps are drawn here.
    taps = [r for r in records if getattr(r, "gesture", "tap") == "tap"]
    # The records do not hold the size of their buttons. One box around the taps
    # of several buttons would make hits look like misses, so then there is none.
    one_target = len({r.target_element_id for r in taps}) <= 1
    if one_target:
        half_w, half_h = target["width"] / 2.0, target["height"] / 2.0
        bottom.add_patch(patches.Rectangle(
            (target["x"] - half_w, target["y"] - half_h), target["width"], target["height"],
            linewidth=1.6, edgecolor="#2c3e50", facecolor="#ecf0f1", alpha=0.65, zorder=1))
        bottom.plot(target["x"], target["y"], "k+", markersize=13, markeredgewidth=1.8, zorder=3)
    scatter = bottom.scatter([r.x for r in taps], [r.y for r in taps],
                             c=[r.stress_s for r in taps], cmap="viridis", vmin=0, vmax=1,
                             s=26, alpha=0.8, zorder=2, edgecolors="none")
    misses = [r for r in taps if not r.hit_flag]
    # A map or a replay sends the finger to the middle of each button; what is
    # drawn here is the persona's aim.
    aimed = any(getattr(r, "sent_as", "") == "centre" for r in taps)
    if aimed:
        bottom.set_title("Where this user aimed; the taps themselves went to the middle of each button",
                         fontsize=10)
    if misses:
        bottom.scatter([r.x for r in misses], [r.y for r in misses],
                       facecolors="none", edgecolors="#C01919", s=70, linewidths=1.1,
                       zorder=4, label=f"{'aimed beside' if aimed else 'missed'} the target ({len(misses)})")
        bottom.legend(loc="upper right", fontsize=8)
    fig.colorbar(scatter, ax=bottom, label="stress $s$ at the moment of the tap")
    bottom.set_xlabel("x (px)")
    bottom.set_ylabel("y (px)")
    bottom.set_aspect("equal", adjustable="datalim")
    bottom.invert_yaxis()               # y grows downwards on a screen
    bottom.grid(alpha=0.25, linestyle="--")

    fig.tight_layout()
    if path:
        fig.savefig(path, dpi=160)
        plt.close(fig)
        return path
    return fig


def plot_comparison(timelines, target, path=None):
    """Stress traces from several runs on one axis — the ablation figure."""
    fig, ax = plt.subplots(figsize=(11, 4.2))
    for label, timeline in timelines.items():
        ax.plot(range(len(timeline.records)),
                [r.stress_s for r in timeline.records], linewidth=2.0, label=label)
    ax.set_xlabel("action")
    ax.set_ylabel("stress $s$")
    ax.set_ylim(0, 1.02)
    ax.grid(alpha=0.25, linestyle="--")
    ax.legend(loc="upper left", fontsize=9)
    ax.set_title("Same app, same seed, same targets — only the stress source differs",
                 fontsize=12)
    fig.tight_layout()
    if path:
        fig.savefig(path, dpi=160)
        plt.close(fig)
        return path
    return fig
