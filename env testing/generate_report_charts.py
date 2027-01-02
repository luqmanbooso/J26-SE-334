import os
import json
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as patches

def generate_findings_chart_report():
    root_dir = os.path.dirname(os.path.abspath(__file__))
    report_json_path = os.path.join(root_dir, "test_findings_report.json")
    attr_json_path = os.path.join(root_dir, "environment_failure_attribution.json")
    results_dir = os.path.join(root_dir, "results")
    os.makedirs(results_dir, exist_ok=True)
    
    output_png = os.path.join(results_dir, "heart_findings_chart_report.png")
    output_png_c1 = os.path.join(results_dir, "c1_findings_chart_report.png")
    output_png_compat = os.path.join(results_dir, "c1_test_findings_report.png")

    report_data = {}
    if os.path.exists(report_json_path):
        try:
            with open(report_json_path, "r", encoding="utf-8") as f:
                report_data = json.load(f)
        except Exception:
            pass

    attr_data = {}
    if os.path.exists(attr_json_path):
        try:
            with open(attr_json_path, "r", encoding="utf-8") as f:
                attr_data = json.load(f)
        except Exception:
            pass

    log_events = []
    log_json_path = os.path.join(root_dir, "perturbation_event_log.json")
    if os.path.exists(log_json_path):
        try:
            with open(log_json_path, "r", encoding="utf-8") as f:
                loaded_ev = json.load(f)
                if isinstance(loaded_ev, list):
                    log_events = loaded_ev
        except Exception:
            pass

    meta = report_data.get("project_metadata", {})
    dev = meta.get("target_device", {})
    kpi = report_data.get("kpi_benchmarks", {})
    attributions = attr_data.get("attributions", report_data.get("attribution_summary", {}).get("attributions", []))
    
    total_failures = attr_data.get("total_failures_analyzed", len(attributions))
    attributed_count = attr_data.get("attributed_failures_count", sum(1 for a in attributions if a.get("confidence", 0) > 0.5))
    confs = [float(a.get("confidence", 0.0)) for a in attributions if a.get("confidence") is not None]
    mean_conf_pct = round((sum(confs) / len(confs)) * 100.0, 1) if confs else 0.0
    # Injections only: telemetry samples, bookkeeping and resets are not stressor latencies. A
    # simulated injection takes no time, so a log of zeros means latency was not measured.
    injections = [e for e in log_events if e.get("action")
                  and e.get("category") not in ("APP_TELEMETRY", "ORCHESTRATOR", "SCHEDULER", "DEPLOYMENT", "SYSTEM", "CORPUS_EVAL")
                  and not any(w in e["action"] for w in ("RESET", "CLEARED", "TERMINATED"))]
    ev_lats = [float(e.get("injection_latency_ms") or 0.0) for e in injections]
    measured = any(v > 1.0 for v in ev_lats)
    rq1_ok = measured and max(ev_lats) < 100.0
    recent_ev = injections[-10:]

    # -------------------------------------------------------------------------
    # Canvas Setup: 16 x 10.5 inches @ 200 DPI (3200 x 2100 px)
    # -------------------------------------------------------------------------
    fig = plt.figure(figsize=(16, 10.5), dpi=200, facecolor="#090d16")
    
    # 1. Top Header Banner (Relative Coordinates [0, 100])
    ax_banner = fig.add_axes([0.03, 0.88, 0.94, 0.10])
    ax_banner.set_facecolor("#090d16")
    ax_banner.set_xlim(0, 100)
    ax_banner.set_ylim(0, 100)
    ax_banner.axis("off")
    
    hdr_box = patches.FancyBboxPatch((0, 0), 100, 100, boxstyle="round,pad=0.5,rounding_size=2.0",
                                    facecolor="#111827", edgecolor="#1f2937", linewidth=1.5)
    ax_banner.add_patch(hdr_box)
    
    ax_banner.text(2.5, 68, "HEART · Context-Aware Environmental Perturbation & Diagnostics Laboratory",
                   color="#38bdf8", fontsize=15, fontweight="bold", fontfamily="sans-serif")
    ax_banner.text(2.5, 30, f"Empirical Findings & Root-Cause Failure Attribution Report | Target: {dev.get('active_package', 'n/a')} | Device: {dev.get('model', 'n/a')} ({dev.get('device_id', 'n/a')})",
                   color="#94a3b8", fontsize=9.5, fontfamily="sans-serif")
    
    status_box = patches.FancyBboxPatch((78, 25), 20, 50, boxstyle="round,pad=0.5,rounding_size=1.2",
                                        facecolor="#064e3b", edgecolor="#10b981", linewidth=1.2)
    ax_banner.add_patch(status_box)
    ax_banner.text(88, 50, f"FAILURES OBSERVED: {total_failures}",
                   color="#34d399", fontsize=9, fontweight="bold", ha="center", va="center")

    # 2. KPI Summary Cards (4 Cards across width)
    ax_kpi = fig.add_axes([0.03, 0.76, 0.94, 0.10])
    ax_kpi.set_facecolor("#090d16")
    ax_kpi.set_xlim(0, 100)
    ax_kpi.set_ylim(0, 100)
    ax_kpi.axis("off")
    
    attr_pct = int(round((attributed_count / total_failures) * 100)) if total_failures else 0
    kpi_cards = [
        ("INJECTED STRESSORS", f"{len(injections)} Events", "Recorded in the event log", "#0284c7"),
        ("INJECTION LATENCY", f"{min(ev_lats):.1f} – {max(ev_lats):.1f} ms" if measured else "Not measured",
         "All within 100 ms target" if rq1_ok else ("Some above 100 ms target" if measured else "No live-device injections"),
         "#10b981" if rq1_ok else ("#ef4444" if measured else "#94a3b8")),
        ("FAILURES ANALYZED", f"{total_failures} Signatures", f"{attributed_count}/{total_failures} Attributed ({attr_pct}%)" if total_failures else "None observed", "#f59e0b"),
        ("ATTRIBUTION CONFIDENCE", f"{mean_conf_pct:.1f}% Mean" if confs else "n/a", "Rule-based score, 3.5 s window", "#a855f7")
    ]
    
    card_w = 23.5
    for i, (title, val, sub, acc) in enumerate(kpi_cards):
        cx = i * 25.5
        box = patches.FancyBboxPatch((cx, 0), card_w, 100, boxstyle="round,pad=0.4,rounding_size=1.5",
                                     facecolor="#111827", edgecolor=acc, linewidth=1.4)
        ax_kpi.add_patch(box)
        ax_kpi.text(cx + card_w/2, 75, title, color="#94a3b8", fontsize=8.5, fontweight="bold", ha="center")
        ax_kpi.text(cx + card_w/2, 42, val, color="#f8fafc", fontsize=13.5, fontweight="bold", ha="center")
        ax_kpi.text(cx + card_w/2, 17, sub, color=acc, fontsize=7.5, fontweight="bold", ha="center")

    # -------------------------------------------------------------------------
    # Quadrant 1 (Top-Left): Injection Latency vs RQ1 Threshold (<100ms)
    # -------------------------------------------------------------------------
    ax1 = fig.add_axes([0.05, 0.42, 0.42, 0.30])
    ax1.set_facecolor("#111827")
    for spine in ax1.spines.values():
        spine.set_color("#374151")
    ax1.grid(color="#1f2937", linestyle="--", linewidth=0.7, zorder=0)

    if recent_ev:
        stress_actions = [f"{e.get('action', '')[:12]}\n({e.get('category', '')[:8]})" for e in recent_ev]
        latencies = [float(e.get("injection_latency_ms", 0.0)) for e in recent_ev]
    else:
        stress_actions, latencies = [], []
        ax1.text(0.5, 0.5, "No perturbation events recorded", color="#94a3b8", fontsize=11, ha="center",
                 va="center", transform=ax1.transAxes)
    colors1 = ["#ef4444" if l >= 100.0 else ("#0284c7" if l < 40 else "#0ea5e9") for l in latencies]

    x1 = np.arange(len(stress_actions))
    bars1 = ax1.bar(x1, latencies, color=colors1, width=0.55, edgecolor="#38bdf8", linewidth=1.0, zorder=3)

    # Threshold Line
    ax1.axhline(100.0, color="#f43f5e", linestyle="--", linewidth=1.8, zorder=4, label="RQ1 Latency Threshold: 100 ms")
    ax1.axhspan(0, 100.0, color="#10b981", alpha=0.04, zorder=1)

    ax1.set_ylabel("Execution Latency (ms)", color="#f8fafc", fontsize=9.5, fontweight="bold")
    ax1.set_title("Stressor Injection Latency vs RQ1 Budget (<100 ms)", color="#f8fafc", fontsize=11, fontweight="bold", pad=8)
    ax1.set_xticks(x1)
    ax1.set_xticklabels(stress_actions, fontsize=7.5, color="#cbd5e1")
    ax1.tick_params(axis="y", colors="#cbd5e1", labelsize=8)
    ax1.set_ylim(0, max(120.0, 1.15 * max(latencies, default=0.0)))
    ax1.legend(loc="upper right", facecolor="#1f2937", edgecolor="#374151", labelcolor="#f8fafc", fontsize=8)

    for bar in bars1:
        h = bar.get_height()
        ax1.annotate(f"{h:.1f}ms",
                     xy=(bar.get_x() + bar.get_width() / 2, h),
                     xytext=(0, 3), textcoords="offset points",
                     ha="center", va="bottom", fontsize=7.5, fontweight="bold", color="#f8fafc")

    # -------------------------------------------------------------------------
    # Quadrant 2 (Top-Right): Attributed Failure Trigger Distribution (Donut Chart)
    # -------------------------------------------------------------------------
    ax2 = fig.add_axes([0.53, 0.42, 0.42, 0.30])
    ax2.set_facecolor("#111827")
    ax2.set_title(f"Attributed Defect Distribution Across {total_failures} Failures", color="#f8fafc", fontsize=11, fontweight="bold", pad=8)

    if attributions:
        from collections import Counter
        ftype_counts = Counter(str(a.get("failure_type") or "UNKNOWN") for a in attributions)
        categories = list(ftype_counts.keys())[:5]
        counts = [ftype_counts[c] for c in categories]
        tot_c = sum(counts) or 1
        pcts = [int(round((c / tot_c) * 100)) for c in counts]
    else:
        categories, counts, pcts = [], [], []
        ax2.axis("off")
    donut_colors = ["#38bdf8", "#f59e0b", "#ef4444", "#ec4899", "#8b5cf6"][:len(counts)]

    if not counts:
        ax2.text(0.5, 0.5, "No crash or ANR of the target app was observed", color="#94a3b8", fontsize=11,
                 ha="center", va="center", transform=ax2.transAxes)
    else:
        wedges, texts, autotexts = ax2.pie(
            counts, labels=None, autopct="%1.0f%%", startangle=140,
            pctdistance=0.78, colors=donut_colors,
            wedgeprops=dict(width=0.40, edgecolor="#111827", linewidth=2.5)
        )
        for at in autotexts:
            at.set_color("#ffffff")
            at.set_fontsize(8.5)
            at.set_weight("bold")

        # Center label in Donut Hole
        ax2.text(0, 0, f"{total_failures} Defect Signatures\n{attributed_count} Attributed\nAvg Conf: {mean_conf_pct:.0f}%",
                 color="#f8fafc", fontsize=8.5, fontweight="bold", ha="center", va="center")

        legend_labels = [f"{c} ({p}%)" for c, p in zip(categories, pcts)]
        ax2.legend(wedges, legend_labels, loc="center left", bbox_to_anchor=(0.88, 0.5),
                   facecolor="#1f2937", edgecolor="#374151", labelcolor="#cbd5e1", fontsize=7.5)

    # -------------------------------------------------------------------------
    # Quadrant 3 (Bottom-Left): Compound Chaos Progression & Resource Starvation
    # -------------------------------------------------------------------------
    ax3 = fig.add_axes([0.05, 0.06, 0.42, 0.30])
    ax3.set_facecolor("#111827")
    for spine in ax3.spines.values():
        spine.set_color("#374151")
    ax3.grid(color="#1f2937", linestyle="--", linewidth=0.7, zorder=0)

    # Targets in force over the session, replayed from the event log.
    series = {"cpu": [(0.0, 0.0)], "ram": [(0.0, 0.0)], "latency": [(0.0, 0.0)]}
    jank = []
    t_first = log_events[0].get("epoch_ms", 0) if log_events else 0
    t_last = 0.0
    for e in log_events:
        t = (e.get("epoch_ms", t_first) - t_first) / 1000.0
        t_last = max(t_last, t)
        act, par = str(e.get("action", "")), e.get("parameters") or {}
        if act in ("SYSTEM_RESET_NOMINAL", "ENVIRONMENT_FULL_RESET"):
            series["cpu"].append((t, 0.0)); series["ram"].append((t, 0.0))
        if act in ("NETWORK_RESET_NOMINAL", "ENVIRONMENT_FULL_RESET"):
            series["latency"].append((t, 0.0))
        if e.get("category") == "SYSTEM_CPU" and "target_cpu_pct" in par:
            series["cpu"].append((t, float(par["target_cpu_pct"])))
        if e.get("category") == "SYSTEM_RAM" and "ram_pct" in par:
            series["ram"].append((t, float(par["ram_pct"])))
        if "latency_ms" in par:
            series["latency"].append((t, float(par["latency_ms"])))
        if act == "APP_RESPONSE_SAMPLE" and par.get("jank_pct") is not None:
            jank.append((t, float(par["jank_pct"])))
    for pts in series.values():
        pts.append((t_last, pts[-1][1]))

    l1, = ax3.step(*zip(*series["cpu"]), where="post", color="#ef4444", linewidth=2.0, label="CPU target (%)", zorder=3)
    l2, = ax3.step(*zip(*series["ram"]), where="post", color="#fbbf24", linewidth=2.0, linestyle="--", label="RAM target (%)", zorder=3)
    ax3_twin = ax3.twinx()
    l3, = ax3_twin.step(*zip(*series["latency"]), where="post", color="#06b6d4", linewidth=2.0, label="Injected latency (ms)", zorder=3)
    ax3_twin.set_ylabel("Injected latency (ms)", color="#06b6d4", fontsize=9.5, fontweight="bold")
    ax3_twin.tick_params(axis="y", colors="#06b6d4", labelsize=8)
    ax3_twin.set_ylim(0, max(100.0, 1.25 * max(v for _, v in series["latency"])))
    ax3_twin.spines["right"].set_color("#06b6d4")
    lines = [l1, l2, l3]
    if jank:
        lines.append(ax3.scatter(*zip(*jank), color="#a78bfa", s=14, zorder=4, label="Measured app jank (%)"))

    ax3.set_xlabel("Test Timeline Elapsed (seconds)", color="#f8fafc", fontsize=9.5, fontweight="bold")
    ax3.set_ylabel("Stress target / jank (%)", color="#f8fafc", fontsize=9.5, fontweight="bold")
    ax3.set_title("Injected Stress Timeline (from the event log)", color="#f8fafc", fontsize=11, fontweight="bold", pad=8)
    ax3.tick_params(axis="x", colors="#cbd5e1", labelsize=8)
    ax3.tick_params(axis="y", colors="#cbd5e1", labelsize=8)
    ax3.set_ylim(0, 125)   # headroom for the legend

    labels = [l.get_label() for l in lines]
    ax3.legend(lines, labels, loc="upper center", ncols=4, facecolor="#1f2937", edgecolor="#374151", labelcolor="#f8fafc", fontsize=7.5)

    # -------------------------------------------------------------------------
    # Quadrant 4 (Bottom-Right): Root-Cause Attribution Matrix & Remediation Card
    # -------------------------------------------------------------------------
    ax4 = fig.add_axes([0.53, 0.06, 0.42, 0.30])
    ax4.set_facecolor("#111827")
    ax4.set_xlim(0, 100)
    ax4.set_ylim(0, 100)
    ax4.axis("off")

    outer_box = patches.FancyBboxPatch((0, 0), 100, 100, boxstyle="round,pad=0.5,rounding_size=1.5",
                                       facecolor="#111827", edgecolor="#374151", linewidth=1.2)
    ax4.add_patch(outer_box)
    ax4.text(3, 94, "ROOT-CAUSE ATTRIBUTION & DEVELOPER REMEDIATION MATRIX",
             color="#38bdf8", fontsize=10.5, fontweight="bold")

    if attributions:
        color_palette = ["#38bdf8", "#f59e0b", "#ef4444", "#ec4899", "#8b5cf6"]
        matrix_rows = []
        for idx, attr in enumerate(attributions[:5]):
            ft = str(attr.get("failure_type") or "DEFECT")[:18]
            trig = str(attr.get("primary_trigger") or "STRESSOR")[:24]
            conf_str = f"{int(round(float(attr.get('confidence', 0.0)) * 100))}%"
            mit = str(attr.get("recommended_mitigation") or "")[:92]
            matrix_rows.append((ft, trig, conf_str, mit, color_palette[idx % len(color_palette)]))
    else:
        matrix_rows = [
            ("NO_FAILURES", "none", "n/a",
             "No crash or ANR of the target app was recorded in this session.", "#10b981")
        ]

    # Pre-calculated vertical tops to ensure zero overlap with handover banner
    y_tops = [81, 67, 53, 39, 25]
    for (fail_name, trig_name, conf_str, fix_desc, col_acc), y_t in zip(matrix_rows, y_tops):
        row_box = patches.FancyBboxPatch((2, y_t - 11.5), 96, 12, boxstyle="round,pad=0.2,rounding_size=0.8",
                                         facecolor="#1f2937", edgecolor=col_acc, linewidth=0.9)
        ax4.add_patch(row_box)
        
        ax4.text(4, y_t - 3.5, fail_name, color=col_acc, fontsize=8, fontweight="bold")
        ax4.text(36, y_t - 3.5, f"Trigger: {trig_name}", color="#f8fafc", fontsize=7.5, fontweight="bold")
        ax4.text(82, y_t - 3.5, f"Conf: {conf_str}", color="#34d399", fontsize=7.5, fontweight="bold")
        ax4.text(4, y_t - 8.5, fix_desc, color="#cbd5e1", fontsize=7.0, fontfamily="sans-serif")

    # Handover banner at bottom of card
    h_box = patches.FancyBboxPatch((2, 2.5), 96, 7.5, boxstyle="round,pad=0.2",
                                   facecolor="#064e3b", edgecolor="#10b981", linewidth=0.8)
    ax4.add_patch(h_box)
    ax4.text(50, 6.2, "Full report: environment_failure_attribution.json (contract c1.attribution/1)",
             color="#34d399", fontsize=7.5, fontweight="bold", ha="center")

    plt.savefig(output_png, bbox_inches="tight", facecolor=fig.get_facecolor(), edgecolor="none")
    plt.savefig(output_png_c1, bbox_inches="tight", facecolor=fig.get_facecolor(), edgecolor="none")
    plt.savefig(output_png_compat, bbox_inches="tight", facecolor=fig.get_facecolor(), edgecolor="none")
    plt.close(fig)
    print(f"[+] Multi-Chart Report Image successfully generated:")
    print(f"    • {output_png}")
    return output_png

if __name__ == "__main__":
    generate_findings_chart_report()
