import os
import json
import matplotlib.pyplot as plt
import numpy as np

def generate_charts(results_path=None, output_dir="results"):
    corpus_path = os.path.join(output_dir, "corpus_benchmark_results.json")
    exp_path = results_path or os.path.join(output_dir, "experiment_results.json")

    if os.path.exists(corpus_path):
        with open(corpus_path, "r", encoding="utf-8") as f:
            corpus = json.load(f)
        data = corpus.get("regimes", {})
        mode_tag = f"{corpus.get('mode', 'LIVE_DEVICE')} · {len(corpus.get('packages', []))} Apps"
    elif os.path.exists(exp_path):
        with open(exp_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        first_mode = next(iter(data.values()), {}).get("evaluation_mode", "MODEL") if data else "MODEL"
        mode_tag = f"{first_mode}"
    else:
        print("[-] No results JSON found.")
        return

    os.makedirs(output_dir, exist_ok=True)

    raw_keys = list(data.keys())
    labels = [
        "1. Baseline\nNominal",
        "2. Network\nDegradation",
        "3. Hardware\nStarvation",
        "4. Interruption\nBurst",
        "5. Compound\nMulti-Factor"
    ][:len(raw_keys)]

    mean_rtt = [data[k].get("mean_latency_ms", 0.0) for k in raw_keys]
    p95_rtt = [data[k].get("p95_latency_ms", 0.0) for k in raw_keys]
    mean_fps = [data[k].get("mean_fps", 60.0) for k in raw_keys]
    fail_rates = [data[k].get("failure_rate_pct", 0.0) for k in raw_keys]
    ui_deg_rates = [data[k].get("ui_degradation_rate_pct", data[k].get("failure_rate_pct", 0.0)) for k in raw_keys]
    jank_drops = [data[k].get("jank_frame_drop_pct", 0.0) for k in raw_keys]

    plt.style.use("seaborn-v0_8-whitegrid" if "seaborn-v0_8-whitegrid" in plt.style.available else "default")

    # FIGURE 1: Dual-Axis Latency vs Render Frame Rate (FPS)
    fig, ax1 = plt.subplots(figsize=(9, 5), dpi=300)
    color_rtt = "#e11d48"
    color_fps = "#0284c7"

    x = np.arange(len(labels))
    width = 0.35

    rects1 = ax1.bar(x - width/2, mean_rtt, width, label="Mean UI/RTT Latency (ms)", color=color_rtt, alpha=0.88, edgecolor="black", linewidth=0.8)
    ax1.set_ylabel("Measured Latency (ms)", color=color_rtt, fontsize=12, fontweight="bold")
    ax1.tick_params(axis="y", labelcolor=color_rtt)
    ax1.set_xticks(x)
    ax1.set_xticklabels(labels, fontsize=10, fontweight="bold")
    ax1.set_title(f"Fig 1: Latency & UI Framerate ({mode_tag})", fontsize=13, fontweight="bold", pad=14)

    ax2 = ax1.twinx()
    ax2.plot(x, mean_fps, color=color_fps, marker="o", linewidth=2.5, markersize=8, label="Mean UI Framerate (FPS)")
    ax2.set_ylabel("UI Render Framerate (FPS)", color=color_fps, fontsize=12, fontweight="bold")
    ax2.tick_params(axis="y", labelcolor=color_fps)
    ax2.set_ylim(0, 65)

    # Data value labels on bars
    for rect in rects1:
        h = rect.get_height()
        ax1.annotate(f"{h:.0f}ms",
                    xy=(rect.get_x() + rect.get_width() / 2, h),
                    xytext=(0, 3), textcoords="offset points",
                    ha="center", va="bottom", fontsize=8, fontweight="bold")

    fig.tight_layout()
    fig1_path = os.path.join(output_dir, "fig1_latency_and_framerate.png")
    fig.savefig(fig1_path)
    plt.close(fig)
    print(f"[+] Saved Figure 1 to: {fig1_path}")

    # -------------------------------------------------------------------------
    # FIGURE 2: Failure & Non-Crash UI Degradation Rate (%)
    # -------------------------------------------------------------------------
    fig, ax = plt.subplots(figsize=(8, 4.8), dpi=300)

    x2 = np.arange(len(labels))
    w2 = 0.36
    bars_deg = ax.bar(x2 - w2/2, ui_deg_rates, w2, label="Non-Crash UI Lag/Jank (%)", color="#f59e0b", edgecolor="black", linewidth=0.8)
    bars_fail = ax.bar(x2 + w2/2, fail_rates, w2, label="Fatal Crash / ANR (%)", color="#e11d48", edgecolor="black", linewidth=0.8)

    ax.set_ylabel("Incident Rate (%)", fontsize=12, fontweight="bold")
    ax.set_title(f"Fig 2: Fatal Crash vs Non-Crash UI Degradation ({mode_tag})", fontsize=13, fontweight="bold", pad=14)
    ax.set_xticks(x2)
    ax.set_xticklabels(labels, fontsize=9.5, fontweight="bold")
    ax.set_ylim(0, max(15.0, max(ui_deg_rates + fail_rates + [10.0]) * 1.25))
    ax.legend(loc="upper left", fontsize=8.5)

    for bar in list(bars_deg) + list(bars_fail):
        h = bar.get_height()
        ax.annotate(f"{h:.1f}%",
                    xy=(bar.get_x() + bar.get_width() / 2, h),
                    xytext=(0, 3), textcoords="offset points",
                    ha="center", va="bottom", fontsize=8, fontweight="bold")

    fig.tight_layout()
    fig2_path = os.path.join(output_dir, "fig2_failure_rate_comparison.png")
    fig.savefig(fig2_path)
    plt.close(fig)
    print(f"[+] Saved Figure 2 to: {fig2_path}")

    # -------------------------------------------------------------------------
    # FIGURE 3: Jank & Dropped Frames Percentage
    # -------------------------------------------------------------------------
    fig, ax = plt.subplots(figsize=(8, 4.8), dpi=300)

    bars_jank = ax.bar(labels, jank_drops, color="#a855f7", width=0.55, alpha=0.88, edgecolor="black", linewidth=0.8)
    ax.set_ylabel("UI Jank / Dropped Frames (%)", fontsize=12, fontweight="bold")
    ax.set_title(f"Fig 3: Non-Crash GUI Degradation: Frame Drop ({mode_tag})", fontsize=13, fontweight="bold", pad=14)
    ax.set_ylim(0, max(75.0, max(jank_drops + [50.0]) * 1.2))

    for bar in bars_jank:
        h = bar.get_height()
        ax.annotate(f"{h:.1f}%",
                    xy=(bar.get_x() + bar.get_width() / 2, h),
                    xytext=(0, 4), textcoords="offset points",
                    ha="center", va="bottom", fontsize=10, fontweight="bold")

    fig.tight_layout()
    fig3_path = os.path.join(output_dir, "fig3_jank_frame_drop.png")
    fig.savefig(fig3_path)
    plt.close(fig)
    print(f"[+] Saved Figure 3 to: {fig3_path}")

if __name__ == "__main__":
    generate_charts()
