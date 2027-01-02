"""FR-C1-08: measure C1's own overhead on a live device, so it can be shown not to dominate
the latency C1 measures.

Two questions, answered with numbers:
  1. Does C1's app monitor (dumpsys gfxinfo + logcat every interval) slow the app down?
     A fixed scroll workload (Settings > All apps list) runs in alternating rounds: C1 idle vs
     monitor on. Each round's frames come from the difference of gfxinfo's cumulative counters
     and frame-time histogram before/after the round (the monitor never resets them), plus
     device CPU busy % from /proc/stat. Conditions are compared with a Mann-Whitney U test.
  2. How long does injecting a perturbation take compared with the perturbation itself?
     Each stressor is applied and its dispatch time (C1 call -> device command done) recorded.

Usage (device or emulator attached, ~3 minutes):
    python "env testing/measure_overhead.py" [rounds_per_condition]
With several devices attached, choose one with the ANDROID_SERIAL environment variable.
Writes results/overhead_report.json (emulator) or overhead_report_physical_<model>.json (phone). Thresholds used for the verdict are stated in the report.
"""
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
import time

ENV = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ENV)
os.chdir(tempfile.mkdtemp(prefix="heart_c1_overhead_"))

from core.adb_client import ADBClient  # noqa: E402
from core.telemetry_store import TelemetryStore  # noqa: E402
from orchestrator import PerturbationOrchestrator  # noqa: E402

PKG = "com.android.settings"
LIST_INTENT = "android.settings.MANAGE_ALL_APPLICATIONS_SETTINGS"
ROUNDS = int(sys.argv[1]) if len(sys.argv) > 1 else 8
MONITOR_INTERVAL = PerturbationOrchestrator.MIN_MONITOR_INTERVAL_SEC  # worst case allowed
# Verdict thresholds (FR-C1-08): the monitor may use at most 10% of its interval on the host
# side, and must not move the app's p95 frame time or jank by more than the larger of
# 10% and the idle round-to-round spread (2 x stdev).
MAX_DUTY_PCT = 100.0 * PerturbationOrchestrator.MAX_MONITOR_DUTY

ADB = ADBClient._resolve_adb_binary()


def sh(cmd, timeout=30):
    r = subprocess.run([ADB, "shell", cmd], capture_output=True, text=True, timeout=timeout)
    return (r.stdout + r.stderr).strip()


def cpu_snap():
    v = list(map(int, sh("head -1 /proc/stat").split()[1:]))
    return sum(v), v[3] + v[4]


def dismiss_system_dialogs():
    """Closes a system 'isn't responding' dialog (it swallows every swipe) by tapping Wait."""
    focus = sh("dumpsys window | grep -m1 mCurrentFocus")
    if "Not Responding" not in focus and "Application Error" not in focus:
        return False
    xml = sh("uiautomator dump /sdcard/heart_ui.xml >/dev/null 2>&1; cat /sdcard/heart_ui.xml")
    m = (re.search(r'text="Wait"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', xml)
         or re.search(r'text="Close app"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', xml))
    if m:
        x1, y1, x2, y2 = map(int, m.groups())
        sh(f"input tap {(x1 + x2) // 2} {(y1 + y2) // 2}")
    else:
        sh("input keyevent KEYCODE_BACK")
    time.sleep(2)
    return True


def workload():
    """Twelve fast scrolls through the long All-apps list: identical every round."""
    for i in range(12):
        sh("input swipe 540 2200 540 600 250" if i % 2 == 0 else "input swipe 540 600 540 2200 250")
        time.sleep(0.2)


def read_gfx():
    return PerturbationOrchestrator._parse_gfx(
        sh(f"dumpsys gfxinfo {PKG} | grep -E '^(Total frames rendered|Janky frames:|HISTOGRAM)'"))


def run_round(orch, monitor):
    sh(f"input keyevent KEYCODE_WAKEUP; cmd statusbar collapse; am force-stop {PKG}"); time.sleep(0.5)   # an open shade swallows every swipe
    sh(f"am start -a {LIST_INTENT}"); time.sleep(3)
    if f"{PKG}/" not in sh("dumpsys activity activities | grep -m1 topResumedActivity"):
        sh("am start -a android.settings.SETTINGS"); time.sleep(3)   # e.g. MIUI hosts the app list elsewhere
    dismissed = dismiss_system_dialogs()
    before = read_gfx()
    if monitor:
        orch.start_app_monitor(PKG, MONITOR_INTERVAL)
    t1, i1 = cpu_snap()
    workload()
    t2, i2 = cpu_snap()
    costs, duty = [], None
    if monitor:
        t_end = time.time()
        state = orch.stop_app_monitor()
        costs = [s.get("sample_cost_ms") or 0.0 for s in state["samples"]]
        # Measured duty: wall time spent sampling (the priming sample included) / wall time the monitor ran.
        duty = round(100.0 * (sum(costs) + state["prime_cost_ms"]) / 1000.0 / max(1e-6, t_end - state["started_ms"] / 1000.0), 1)
    after = read_gfx()
    frames = (after["total"] or 0) - (before["total"] or 0)
    janky = (after["janky"] or 0) - (before["janky"] or 0)
    hist = {ms: n - before["hist"].get(ms, 0) for ms, n in after["hist"].items()}
    ok = frames >= PerturbationOrchestrator.MIN_WINDOW_FRAMES
    return {
        "monitor": monitor,
        "frames": frames,
        "jank_pct": round(100.0 * janky / frames, 2) if ok else None,
        "p95_frame_ms": PerturbationOrchestrator._hist_percentile(hist, 0.95) if ok else None,
        "p50_frame_ms": PerturbationOrchestrator._hist_percentile(hist, 0.50) if ok else None,
        "device_cpu_busy_pct": round(100 * (1 - (i2 - i1) / max(1, t2 - t1)), 1),
        "system_dialog_dismissed": dismissed,
        "monitor_samples": len(costs),
        "mean_sample_cost_ms": round(statistics.mean(costs), 1) if costs else None,
        "monitor_duty_pct": duty,
    }


def summary(rows, key):
    vals = [r[key] for r in rows if r[key] is not None and r[key] == r[key]]
    if not vals:
        return {"mean": None, "stdev": None, "n": 0}
    return {"mean": round(statistics.mean(vals), 2),
            "stdev": round(statistics.stdev(vals), 2) if len(vals) > 1 else 0.0, "n": len(vals)}


def main():
    orch = PerturbationOrchestrator(log_path="overhead_events.json")
    orch.store = orch.logger.store = TelemetryStore(sqlite_path=":memory:")
    if orch.adb.is_simulated:
        sys.exit("No device attached: overhead can only be measured on a real device.")
    orch.reset_all()
    sh("settings put system accelerometer_rotation 0; settings put system user_rotation 0")

    rows, discarded, r = [], [], 0
    # Alternate conditions so drift over time hits both equally; a round where the app drew too
    # few frames (e.g. a system dialog ate the swipes) is discarded and repeated, up to 2x budget.
    while min(sum(1 for x in rows if x["monitor"] == m) for m in (False, True)) < ROUNDS and r < 2 * ROUNDS:
        for monitor in ((False, True) if r % 2 == 0 else (True, False)):
            row = run_round(orch, monitor)
            (rows if row["jank_pct"] is not None else discarded).append(row)
            print(f"round {r} monitor={monitor}: {row}", flush=True)
        r += 1
    if not any(x["monitor"] for x in rows) or all(x["monitor"] for x in rows):
        orch.reset_all()
        sys.exit(f"No usable rounds: {PKG} drew no frames. Either something covers it "
                 f"({sh('dumpsys window | grep -m1 mCurrentFocus')}) or adb input is blocked ({orch.system.rejection(sh('input keyevent 0')) or 'input allowed'}).")
    idle = [x for x in rows if not x["monitor"]][:ROUNDS]
    mon = [x for x in rows if x["monitor"]][:ROUNDS]

    # Injection dispatch latency per stressor (C1 call until the device command returned).
    dispatch = {}
    probes = [
        ("latency", lambda: orch.network.inject_latency(1200)),
        ("bandwidth", lambda: orch.network.set_bandwidth_profile("edge")),
        ("cpu", lambda: orch.system.set_cpu_load(50)),
        ("ram", lambda: orch.system.set_ram_pressure(60)),
        ("battery", lambda: orch.system.set_battery(15, True)),
        ("thermal", lambda: orch.system.set_thermal_state("Warn")),
        ("dark_mode", lambda: orch.context.set_dark_mode(True)),
        ("font_scale", lambda: orch.context.set_font_scale(1.3)),
        ("orientation", lambda: orch.context.set_orientation("landscape")),
        ("sms", lambda: orch.interruption.send_sms_banner("overhead probe")),
    ]
    for name, fn in probes:
        times = []
        for _ in range(5):
            t0 = time.perf_counter(); fn(); times.append((time.perf_counter() - t0) * 1000.0)
        dispatch[name] = {"median_ms": round(statistics.median(times), 1), "max_ms": round(max(times), 1)}
        orch.reset_all(); time.sleep(1)

    idle_p95, mon_p95 = summary(idle, "p95_frame_ms"), summary(mon, "p95_frame_ms")
    idle_jank, mon_jank = summary(idle, "jank_pct"), summary(mon, "jank_pct")
    cost = statistics.mean([x["mean_sample_cost_ms"] for x in mon if x["mean_sample_cost_ms"]])
    duty = max(x["monitor_duty_pct"] for x in mon)  # worst round

    def mwu(key):
        a = [x[key] for x in idle if x[key] is not None]
        b = [x[key] for x in mon if x[key] is not None]
        try:
            from scipy.stats import mannwhitneyu
            return round(float(mannwhitneyu(a, b, alternative="two-sided").pvalue), 4) if a and b else None
        except ImportError:
            return None

    def within(a, b):
        if a["mean"] is None or b["mean"] is None:
            return None
        allowed = max(0.10 * abs(a["mean"]), 2 * (a["stdev"] or 0.0))
        return abs(b["mean"] - a["mean"]) <= allowed

    latency_share = round(100.0 * dispatch["latency"]["median_ms"] / 1200.0, 1)
    verdict = {
        "monitor_duty_pct_worst_round": duty,
        "monitor_duty_ok": duty <= MAX_DUTY_PCT,
        "p95_frame_time_unchanged": within(idle_p95, mon_p95),
        "jank_unchanged": within(idle_jank, mon_jank),
        "latency_injection_dispatch_share_of_1200ms_pct": latency_share,
        "mann_whitney_p": {k: mwu(k) for k in ("p95_frame_ms", "p50_frame_ms", "jank_pct", "device_cpu_busy_pct")},
    }
    verdict["fr_c1_08_met"] = bool(verdict["monitor_duty_ok"] and verdict["p95_frame_time_unchanged"]
                                   and verdict["jank_unchanged"] is not False)
    report = {
        "device": orch.adb.device_id,
        "model": orch.adb.get_device_info().get("target_model"),
        "package": PKG,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "rounds_per_condition": ROUNDS,
        "monitor_interval_sec": MONITOR_INTERVAL,
        "thresholds": {
            "max_monitor_duty_pct": MAX_DUTY_PCT,
            "app_metric_tolerance": "max(10% of idle mean, 2 x idle stdev)",
        },
        "idle": {"p95_frame_ms": idle_p95, "p50_frame_ms": summary(idle, "p50_frame_ms"), "jank_pct": idle_jank,
                 "frames": summary(idle, "frames"), "device_cpu_busy_pct": summary(idle, "device_cpu_busy_pct")},
        "monitor_on": {"p95_frame_ms": mon_p95, "p50_frame_ms": summary(mon, "p50_frame_ms"), "jank_pct": mon_jank,
                       "frames": summary(mon, "frames"), "device_cpu_busy_pct": summary(mon, "device_cpu_busy_pct"),
                       "mean_sample_cost_ms": round(cost, 1)},
        "injection_dispatch": dispatch,
        "verdict": verdict,
        "rounds": rows,
        "discarded_rounds": discarded,
    }
    name = ("overhead_report.json" if ADBClient.is_emulator_serial(orch.adb.device_id) else
            f"overhead_report_physical_{re.sub(r'[^A-Za-z0-9]+', '_', sh('getprop ro.product.model'))}.json")
    out = os.path.join(ENV, "results", name)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    print(json.dumps({k: report[k] for k in ("idle", "monitor_on", "injection_dispatch", "verdict")}, indent=2))
    print(f"Report: {out}")
    orch.reset_all()


if __name__ == "__main__":
    main()
