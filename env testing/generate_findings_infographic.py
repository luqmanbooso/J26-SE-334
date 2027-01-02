import os
import json
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as patches


def generate_findings_image():
    root_dir = os.path.dirname(os.path.abspath(__file__))
    report_json_path = os.path.join(root_dir, "test_findings_report.json")
    log_json_path = os.path.join(root_dir, "perturbation_event_log.json")
    results_dir = os.path.join(root_dir, "results")
    os.makedirs(results_dir, exist_ok=True)
    output_png = os.path.join(results_dir, "c1_test_findings_report.png")

    data = {}
    if os.path.exists(report_json_path):
        with open(report_json_path, "r", encoding="utf-8") as f:
            data = json.load(f)

    events = []
    if os.path.exists(log_json_path):
        try:
            loaded = json.load(open(log_json_path, "r", encoding="utf-8"))
            if isinstance(loaded, list):
                events = loaded
        except Exception:
            pass

    meta = data.get("project_metadata", {})
    dev = meta.get("target_device", {})
    kpi = data.get("kpi_benchmarks", {})
    attr_summary = data.get("attribution_summary", {})
    attributions = attr_summary.get("attributions", [])
    attr = attributions[0] if attributions else None
    history = data.get("perturbation_history", []) or [
        e for e in events if not str(e.get("action", "")).endswith(("RESET", "RESET_NOMINAL", "RESET_DEFAULTS", "CLEARED", "ENVIRONMENT_FULL_RESET"))
    ][-10:]

    lats = [float(e.get("injection_latency_ms", 0.0)) for e in history if e.get("injection_latency_ms") is not None]
    lat_disp = f"{min(lats):.1f} – {max(lats):.1f} ms" if lats else f"{kpi.get('last_measured_latency_ms', 0.0):.1f} ms"
    rq1_ok = bool(kpi.get("rq1_compliant", False))
    total_events = kpi.get("total_perturbations_recorded", len(events))
    fail_cnt = attr_summary.get("total_failures_analyzed", 0)
    conf_str = f"{int(round(float(attr.get('confidence', 0.0)) * 100))}%" if attr else "N/A (0 Crashes)"

    fig = plt.figure(figsize=(14, 9), dpi=200, facecolor="#0e131f")
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_facecolor("#0e131f")
    ax.set_xlim(0, 100)
    ax.set_ylim(0, 100)
    ax.axis("off")

    header_rect = patches.FancyBboxPatch((3, 86), 94, 11, boxstyle="round,pad=0.8,rounding_size=1.5",
                                         facecolor="#182234", edgecolor="#334155", linewidth=1.5)
    ax.add_patch(header_rect)

    dev_label = f"{dev.get('model', 'Simulated')} ({dev.get('device_id', 'unknown')})"
    ax.text(5, 93.5, "HEART · Component 1: Context-Aware Environmental Perturbation Engine",
            color="#38bdf8", fontsize=15, fontweight="bold", fontfamily="sans-serif")
    ax.text(5, 88.5, f"Empirical Findings & Root-Cause Attribution | Target: {dev.get('active_package', 'N/A')} | Device: {dev_label}",
            color="#94a3b8", fontsize=10, fontfamily="sans-serif")
    ax.text(95, 91, f"Generated: {meta.get('export_timestamp', 'N/A')}",
            color="#34d399", fontsize=10, fontweight="bold", ha="right", fontfamily="sans-serif")

    kpis = [
        ("INJECTED STRESSORS", f"{total_events} Events", "Recorded in the event log", "#0284c7", "#1e293b"),
        ("INJECTION LATENCY", lat_disp, "RQ1 Compliant (<100ms)" if rq1_ok else f"Mean {kpi.get('last_measured_latency_ms', 0.0):.1f}ms", "#10b981" if rq1_ok else "#f59e0b", "#1e293b"),
        ("ANALYZED FAILURES", f"{fail_cnt} Fatal/ANR", attr.get("failure_type", "0 Crashes Observed") if attr else "Clean Stability Sweep", "#ef4444" if fail_cnt else "#10b981", "#1e293b"),
        ("ATTRIBUTION CONFIDENCE", conf_str, "Rule-based score, 3.5 s window", "#a855f7", "#1e293b"),
    ]

    for idx, (title, val, sub, acc, bg) in enumerate(kpis):
        x = 3 + idx * 24
        c_rect = patches.FancyBboxPatch((x, 72), 22, 11, boxstyle="round,pad=0.5,rounding_size=1.2",
                                        facecolor=bg, edgecolor=acc, linewidth=1.4)
        ax.add_patch(c_rect)
        ax.text(x + 11, 80, title, color="#94a3b8", fontsize=8.5, fontweight="bold", ha="center")
        ax.text(x + 11, 75.5, val, color="#ffffff", fontsize=12.5, fontweight="bold", ha="center")
        ax.text(x + 11, 73, sub, color=acc, fontsize=7.5, fontweight="bold", ha="center")

    seq_rect = patches.FancyBboxPatch((3, 34), 94, 35, boxstyle="round,pad=0.6,rounding_size=1.2",
                                      facecolor="#131c2e", edgecolor="#1e293b", linewidth=1.2)
    ax.add_patch(seq_rect)
    ax.text(5, 66, "RECENT MEASURED PERTURBATION EVENTS TIMELINE", color="#f1f5f9", fontsize=11, fontweight="bold")
    ax.text(95, 66, f"Source: {dev.get('type', 'Unknown')} Telemetry", color="#64748b", fontsize=8.5, ha="right")

    if history:
        cat_colors = {"SYSTEM_POWER": "#f59e0b", "SYSTEM_CPU": "#ef4444", "NETWORK": "#06b6d4", "NETWORK_LATENCY": "#3b82f6", "INTERRUPTION": "#ec4899", "CONTEXT": "#8b5cf6"}
        ax.plot([6, 92], [50, 50], color="#334155", linewidth=3, zorder=1)
        step_w = (92 - 6) / max(1, len(history) - 1)
        for i, ev in enumerate(history):
            cx = 6 + i * step_w
            col = cat_colors.get(ev.get("category", ""), "#38bdf8")
            ax.add_patch(plt.Circle((cx, 50), 1.2, facecolor=col, edgecolor="#ffffff", linewidth=1.2, zorder=2))
            y_text = 55 if i % 2 == 0 else 42
            y_line = 52.5 if i % 2 == 0 else 47.5
            ax.plot([cx, cx], [50, y_line], color=col, linewidth=1, linestyle=":")
            act_short = str(ev.get("action", "ACTION")).replace("_INJECTED", "").replace("_CHANGED", "").replace("_TRANSITION", "")
            lat = float(ev.get("injection_latency_ms", 0.0))
            ax.text(cx, y_text, f"{act_short[:15]}\n{lat:.1f}ms", color="#e2e8f0", fontsize=7, fontweight="bold", ha="center", va="center",
                    bbox=dict(boxstyle="round,pad=0.2", facecolor="#1e293b", edgecolor=col, linewidth=0.8))
    else:
        ax.text(50, 50, "No recorded perturbation events found in perturbation_event_log.json", color="#94a3b8", fontsize=11, ha="center")

    attr_rect = patches.FancyBboxPatch((3, 3), 46, 28, boxstyle="round,pad=0.6,rounding_size=1.2",
                                       facecolor="#182234", edgecolor="#ef4444" if attr else "#10b981", linewidth=1.4)
    ax.add_patch(attr_rect)
    if attr:
        ax.text(5, 28, f"ROOT-CAUSE ATTRIBUTION ({int(float(attr.get('confidence', 0.0))*100)}% CONFIDENCE)", color="#ef4444", fontsize=10.5, fontweight="bold")
        ax.text(5, 24.5, f"Failure ID: {attr.get('failure_id')} ({attr.get('failure_type')})", color="#ffffff", fontsize=9, fontweight="bold")
        ax.text(5, 21.5, f"Primary Trigger: {attr.get('primary_trigger')}", color="#38bdf8", fontsize=8.5, fontweight="bold")
        ax.text(5, 16, str(attr.get("root_cause_explanation", ""))[:180], color="#cbd5e1", fontsize=8, va="top", wrap=True)
    else:
        ax.text(5, 28, "RUNTIME STABILITY & CRASH ATTRIBUTION STATUS", color="#10b981", fontsize=10.5, fontweight="bold")
        ax.text(5, 23, f"Total Fatal Failures / ANRs Detected: {fail_cnt}", color="#ffffff", fontsize=9.5, fontweight="bold")
        ax.text(5, 18, "Target apps sustained injected chaos without fatal crashes/ANRs during this run.", color="#cbd5e1", fontsize=8.5, va="top")

    mit_rect = patches.FancyBboxPatch((51, 3), 46, 28, boxstyle="round,pad=0.6,rounding_size=1.2",
                                      facecolor="#182234", edgecolor="#10b981", linewidth=1.4)
    ax.add_patch(mit_rect)
    ax.text(53, 28, "RECOMMENDED MITIGATION & HANDOVER", color="#10b981", fontsize=10.5, fontweight="bold")
    mit_text = str(attr.get("recommended_mitigation")) if attr and attr.get("recommended_mitigation") else "Audit non-crash UI jank / frame-drop latency under concurrent CPU + Network stress."
    ax.text(53, 23, mit_text[:220], color="#cbd5e1", fontsize=8.5, va="top", wrap=True)
    handover_box = patches.FancyBboxPatch((53, 5), 42, 6, boxstyle="round,pad=0.3", facecolor="#0f172a", edgecolor="#334155", linewidth=1)
    ax.add_patch(handover_box)
    ax.text(74, 8, f"DB Storage: {data.get('project_metadata', {}).get('version', '2.4.0')} | Seed Export Ready", color="#34d399", fontsize=8, fontweight="bold", ha="center")

    plt.savefig(output_png, bbox_inches="tight", facecolor=fig.get_facecolor(), edgecolor="none")
    plt.close()
    print(f"[+] Findings image generated cleanly from JSON telemetry: {output_png}")
    return output_png


if __name__ == "__main__":
    generate_findings_image()
