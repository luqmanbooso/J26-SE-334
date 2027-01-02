"""RQ2 (live device): does step-armed injection land a perturbation inside the intended test step
more reliably than wall-clock scheduling?

A 5-step Settings journey (each step = one screen opened with `am start -W`, then a seeded,
log-normally distributed human think time). The perturbation (system dark mode on) must land
inside step 3, MID_TRANSACTION. Three schedulers:

  STEP_ARMED  : C1 arm_profile() + trigger_step("MID_TRANSACTION") called by the test at step 3
  TIME_OFFSET : a timer fired at the offset where step 3 began, on average, in calibration runs
                (start of step 3 + 25% of its mean duration), as fixed-offset chaos tools do
  RANDOM_TIME : a timer at a uniformly random time within the calibrated journey duration

Each scheduler runs under two device loads: NOMINAL and CPU70 (C1 holding 70% CPU). Calibration
uses NOMINAL only, as a time-based schedule is normally tuned on a quiet device. Conditions are
interleaved round-robin so device drift affects all equally.

A run is a hit when the injection completes inside [step-3 start, step-4 start). Lead error =
injection completion - step-3 start.

Run:  python evaluation/step_sync_experiment.py [runs_per_cell] [calibration_runs]
Out:  results/step_sync_experiment.json
"""

import json
import math
import os
import random
import statistics
import sys
import threading
import time
from typing import Any, Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from orchestrator import PerturbationOrchestrator  # noqa: E402

STEPS = [
    ("OPEN_SETTINGS", "android.settings.SETTINGS"),
    ("OPEN_NETWORK", "android.settings.WIRELESS_SETTINGS"),
    ("MID_TRANSACTION", "android.settings.DISPLAY_SETTINGS"),
    ("OPEN_SOUND", "android.settings.SOUND_SETTINGS"),
    ("OPEN_BATTERY", "android.intent.action.POWER_USAGE_SUMMARY"),
]
TARGET = 2
PROFILE = {"name": "RQ2 step-sync", "timeline": [
    {"offset_ms": 0, "step": "MID_TRANSACTION", "action": "dark_mode", "params": {"enabled": True}}]}


def think_time(rng: random.Random) -> float:
    """Human think time: log-normal, median 1.2 s, clipped to [0.3, 4] s."""
    return min(4.0, max(0.3, rng.lognormvariate(math.log(1.2), 0.5)))


def run_journey(orch: PerturbationOrchestrator, rng: random.Random, scheduler: str,
                offset_s: Optional[float] = None) -> Dict[str, Any]:
    orch.context.set_dark_mode(False)
    orch.adb.run_shell("am force-stop com.android.settings")
    time.sleep(0.8)
    inject_done: Dict[str, float] = {}

    def fire():
        orch.context.set_dark_mode(True)
        inject_done["t"] = time.time()

    if scheduler == "STEP_ARMED":
        orch.scheduler.reset()
        orch.arm_profile(PROFILE)
    t0 = time.time()
    timer = None
    if scheduler in ("TIME_OFFSET", "RANDOM_TIME"):
        timer = threading.Timer(offset_s, fire)
        timer.start()

    starts: List[float] = []
    dispatch_ms = None
    for i, (name, action) in enumerate(STEPS):
        starts.append(time.time())
        if scheduler == "STEP_ARMED" and i == TARGET:
            res = orch.trigger_step(name)
            inject_done["t"] = time.time()
            dispatch_ms = res["elapsed_ms"]
        orch.adb.run_shell(f"am start -W -a {action}")
        time.sleep(think_time(rng))
    t_end = time.time()
    if timer:
        timer.join(timeout=15)
    step_start, step_end = starts[TARGET], starts[TARGET + 1]
    t_inj = inject_done.get("t")
    return {
        "scheduler": scheduler,
        "step_starts_s": [round(s - t0, 3) for s in starts],
        "journey_s": round(t_end - t0, 3),
        "target_window_s": [round(step_start - t0, 3), round(step_end - t0, 3)],
        "inject_done_s": round(t_inj - t0, 3) if t_inj else None,
        "hit": bool(t_inj and step_start <= t_inj < step_end),
        "lead_error_ms": round((t_inj - step_start) * 1000.0, 1) if t_inj else None,
        "trigger_dispatch_ms": dispatch_ms,
    }


def main(runs_per_cell: int = 15, calib_runs: int = 8, seed: int = 2027) -> Dict[str, Any]:
    orch = PerturbationOrchestrator(log_path=os.path.join(ROOT, "results", "step_sync_events.json"))
    if orch.adb.is_simulated:
        raise SystemExit("RQ2 needs a live device (adb devices shows none).")
    rng = random.Random(seed)
    orch.reset_all()

    calib = [run_journey(orch, rng, "CALIBRATE") for _ in range(calib_runs)]
    s3 = statistics.mean(r["step_starts_s"][TARGET] for r in calib)
    d3 = statistics.mean(r["step_starts_s"][TARGET + 1] - r["step_starts_s"][TARGET] for r in calib)
    journey = statistics.mean(r["journey_s"] for r in calib)
    offset = s3 + 0.25 * d3
    print(f"[calibration] step3 start={s3:.2f}s dur={d3:.2f}s journey={journey:.2f}s -> offset {offset:.2f}s")

    runs: List[Dict[str, Any]] = []
    for load in ("NOMINAL", "CPU70"):
        if load == "CPU70":
            orch.system.set_cpu_load(70)
            time.sleep(3)
        for k in range(runs_per_cell):
            for sched in ("STEP_ARMED", "TIME_OFFSET", "RANDOM_TIME"):
                off = offset if sched == "TIME_OFFSET" else (rng.uniform(0, journey) if sched == "RANDOM_TIME" else None)
                r = run_journey(orch, rng, sched, off)
                r["load"] = load
                runs.append(r)
                print(f"  {load:7s} {sched:11s} #{k+1:02d} hit={r['hit']!s:5s} lead={r['lead_error_ms']} ms")
        if load == "CPU70":
            orch.system.set_cpu_load(0)
    orch.reset_all()

    summary: Dict[str, Any] = {}
    for load in ("NOMINAL", "CPU70"):
        for sched in ("STEP_ARMED", "TIME_OFFSET", "RANDOM_TIME"):
            cell = [r for r in runs if r["load"] == load and r["scheduler"] == sched]
            errs = [abs(r["lead_error_ms"]) for r in cell if r["lead_error_ms"] is not None]
            disp = [r["trigger_dispatch_ms"] for r in cell if r["trigger_dispatch_ms"] is not None]
            summary[f"{load}/{sched}"] = {
                "n": len(cell),
                "hits": sum(r["hit"] for r in cell),
                "hit_rate_pct": round(100.0 * sum(r["hit"] for r in cell) / max(1, len(cell)), 1),
                "median_abs_lead_error_ms": round(statistics.median(errs), 1) if errs else None,
                "median_step3_start_s": round(statistics.median(r["step_starts_s"][TARGET] for r in cell), 2),
                "sd_step3_start_s": round(statistics.pstdev([r["step_starts_s"][TARGET] for r in cell]), 2),
                "median_trigger_dispatch_ms": round(statistics.median(disp), 1) if disp else None,
            }

    # Fisher exact test, STEP_ARMED vs TIME_OFFSET hit counts per load (two-sided).
    def fisher(a, b, c, d):
        from math import comb
        n1, n2, k = a + b, c + d, a + c
        tot = comb(n1 + n2, k)
        p_obs = comb(n1, a) * comb(n2, c) / tot
        p = sum(comb(n1, x) * comb(n2, k - x) / tot for x in range(max(0, k - n2), min(k, n1) + 1)
                if comb(n1, x) * comb(n2, k - x) / tot <= p_obs + 1e-12)
        return round(min(1.0, p), 6)

    tests = {}
    for load in ("NOMINAL", "CPU70"):
        a_ = summary[f"{load}/STEP_ARMED"]; b_ = summary[f"{load}/TIME_OFFSET"]
        tests[load] = fisher(a_["hits"], a_["n"] - a_["hits"], b_["hits"], b_["n"] - b_["hits"])

    out = {
        "device": orch.adb.device_id, "seed": seed, "runs_per_cell": runs_per_cell,
        "calibration": {"runs": calib_runs, "step3_start_s": round(s3, 3), "step3_duration_s": round(d3, 3),
                        "journey_s": round(journey, 3), "time_offset_s": round(offset, 3)},
        "summary": summary, "fisher_p_step_armed_vs_time_offset": tests, "runs": runs, "calibration_runs": calib,
    }
    with open(os.path.join(ROOT, "results", "step_sync_experiment.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2)
    print(json.dumps(summary, indent=1))
    print("fisher:", tests)
    return out


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 15, int(sys.argv[2]) if len(sys.argv) > 2 else 8)
