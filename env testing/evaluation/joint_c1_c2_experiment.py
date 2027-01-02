"""Joint C1 + C2 experiment: does C2's adaptive stress chain respond to C1's perturbations?

This drives C2's own live EXP-02 harness (biometry/run_exp02.py, three arms:
noise-only, static-stress, full-adaptive) on the Dialer dialpad, once with the
device nominal and once while C1 holds a compound CPU + RAM stressor, and
repeats that pair in ABBA order so neither condition always runs first or warm.

C2's pre-registered expectation (analyze_exp02.py, written before any session):
full-adaptive stress should rise while the app degrades under C1 and stay flat
otherwise; if full-adaptive is indistinguishable from noise-only under
degradation, the coupling claim is refuted. This script only produces the
sessions; C2's analyze_exp02.py computes the per-arm metrics.

Run:  python evaluation/joint_c1_c2_experiment.py [replicates] [actions]
JOINT_TAG names the session folders (default "joint"). C2's harness never overwrites a session, so a
rerun needs a new tag.

Output: biometry/results/exp-02/<tag>-<cond>-<n>-<arm>/ and results/joint_c1_c2_experiment.json
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                       # env testing/
REPO = os.path.dirname(ROOT)
BIOMETRY = os.path.join(REPO, "biometry")
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from orchestrator import PerturbationOrchestrator  # noqa: E402

PKG = "com.google.android.dialer"
EXCLUDE = "Call,Home,Contacts,Voicemail,*,0,#,dialpad_view"   # keep arms on the dialpad; the bottom row sits above Call, so a scattered miss there dials
STRESSOR = "C1 compound: CPU 90% (nice-19 workers) + RAM pressure 85%"
TAG = os.environ.get("JOINT_TAG", "joint")
LOG = os.path.join(ROOT, "results", "joint_c1_c2_events.json")


def device_load(o: PerturbationOrchestrator) -> dict:
    top = o.adb.run_shell("top -b -n1 -m 1 | sed -n 4p")
    mem = o.adb.run_shell("grep -E 'MemTotal|MemAvailable' /proc/meminfo")
    idle = next((float(t[:-5]) for t in top.split() if t.endswith("%idle")), None)
    vals = [int(x.split()[1]) for x in mem.splitlines() if len(x.split()) > 1]
    return {"cpu_busy_pct_of_400": None if idle is None else round(400 - idle, 1),
            "mem_available_mb": round(vals[1] / 1024) if len(vals) > 1 else None}


def open_dialpad(o: PerturbationOrchestrator) -> None:
    """Fresh Dialer on the dialpad, with the digit keys on screen (identical start for every arm)."""
    for _ in range(4):
        o.adb.run_shell("input keyevent KEYCODE_ENDCALL; svc power stayon true; input keyevent KEYCODE_WAKEUP; wm dismiss-keyguard")
        o.adb.run_shell(f"am force-stop {PKG}")
        o.adb.run_shell("am start -a android.intent.action.DIAL")
        time.sleep(4)
        focus = o.adb.run_shell("dumpsys window | grep mCurrentFocus")
        if PKG in focus:
            o.adb.run_shell("uiautomator dump /sdcard/hrt_ui.xml >/dev/null 2>&1")
            if "5,JKL" in o.adb.run_shell("cat /sdcard/hrt_ui.xml"):
                return
        if "Not Responding" in focus:
            o.adb.run_shell("input keyevent KEYCODE_BACK")
        time.sleep(10)
    raise SystemExit(f"dialpad never took focus: {focus}")


def run_session(o: PerturbationOrchestrator, cond: str, n: int, actions: int) -> dict:
    o.reset_all()
    time.sleep(20)
    open_dialpad(o)
    before = device_load(o)
    if cond == "STRESS":
        o.system.set_cpu_load(90, duration_sec=600)
        o.system.set_ram_pressure(85, PKG)
        time.sleep(15)                              # let both stressors take hold
        open_dialpad(o)                             # RAM pressure may have trimmed it
    during = device_load(o)
    env = dict(os.environ, OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1",
               PATH=os.path.join(REPO, "platform-tools") + os.pathsep + os.environ["PATH"])
    arms, in_call, t0 = {}, {}, time.time()
    for arm in ("noise-only", "static-stress", "full-adaptive"):
        open_dialpad(o)                             # same starting screen for every arm
        session = f"{TAG}-{cond.lower()}-{n}-{arm}"
        proc = subprocess.run(
            [sys.executable, "run_exp02.py", "--actions", str(actions), "--seed", "2026", "--arms", arm,
             "--package", PKG, "--exclude", EXCLUDE, "--session", session, "--settle", "0",
             "--stressor", STRESSOR if cond == "STRESS" else "none (nominal device)"],
            cwd=BIOMETRY, env=env, capture_output=True, text=True, timeout=900)
        sess_dir = os.path.join(BIOMETRY, "results", "exp-02", session)
        if proc.returncode != 0:
            print(proc.stdout[-2000:], proc.stderr[-2000:])
            raise SystemExit(f"{session}: run_exp02 failed")
        in_call[arm] = "InCallActivity" in o.adb.run_shell("dumpsys window | grep mCurrentFocus")
        o.adb.run_shell("input keyevent KEYCODE_ENDCALL; input keyevent KEYCODE_WAKEUP")   # with no call, ENDCALL turns the screen off
        shutil.copy(LOG, os.path.join(sess_dir, "perturbation_event_log.json"))
        ana = subprocess.run([sys.executable, "analyze_exp02.py", os.path.join("results", "exp-02", session)],
                             cwd=BIOMETRY, env=env, capture_output=True, text=True, timeout=300)
        if ana.returncode != 0:
            print(ana.stderr[-1500:])
        arms[arm] = json.load(open(os.path.join(sess_dir, "analysis.json"), encoding="utf-8"))["arms"][arm]
    elapsed = time.time() - t0
    if o.adb.run_shell("echo alive").strip() != "alive":
        raise SystemExit(f"device lost during {cond}#{n}; the session is not saved. Continue with --resume.")
    after = device_load(o)
    o.reset_all()
    print(f"  [{cond:7}#{n}] {elapsed:5.0f}s cpu={during['cpu_busy_pct_of_400']} "
          f"memAvail={during['mem_available_mb']}MB  " +
          "  ".join(f"{a}: s={m['mean_stress']:.2f} miss={m['miss_rate']:.2f} ui={m['mean_ui_delay_ms']} stalls={m['stalls']}"
                    for a, m in arms.items()) + f"  in_call={in_call}", flush=True)
    return {"condition": cond, "replicate": n, "elapsed_s": round(elapsed, 1),
            "in_call_after_arm": in_call, "device_before": before, "device_during": during, "device_after": after,
            "arms": arms}


def main(replicates: int = 3, actions: int = 60, resume: bool = False) -> None:
    o = PerturbationOrchestrator(log_path=LOG)
    order = []
    for r in range(1, replicates + 1):
        order += [("NOMINAL", r), ("STRESS", r)] if r % 2 else [("STRESS", r), ("NOMINAL", r)]
    out = {"design": {"package": PKG, "excluded_targets": EXCLUDE, "stressor": STRESSOR,
                      "actions_per_arm": actions, "seed": 2026, "order": order, "session_tag": TAG}, "sessions": []}
    path = os.path.join(ROOT, "results", "joint_c1_c2_experiment.json")
    if resume and os.path.exists(path):                 # keep finished sessions of the same design
        with open(path, encoding="utf-8") as f:
            saved = json.load(f)
        if saved["design"] != json.loads(json.dumps(out["design"])):
            raise SystemExit("--resume: the saved file has a different design")
        out["sessions"] = saved["sessions"]
    done = {(s["condition"], s["replicate"]) for s in out["sessions"]}
    for cond, n in order:
        if (cond, n) in done:
            continue
        out["sessions"].append(run_session(o, cond, n, actions))
        json.dump(out, open(path, "w", encoding="utf-8"), indent=2)
    print(f"[JOINT] wrote {path}")


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--resume"]
    main(int(args[0]) if args else 3, int(args[1]) if len(args) > 1 else 60, resume="--resume" in sys.argv)
