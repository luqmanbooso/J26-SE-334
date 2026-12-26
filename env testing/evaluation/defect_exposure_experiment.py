"""RQ3 (live device): does C1 expose real failures that the same random exploration misses?

For every third-party app on the device (the 18-app F-Droid corpus), two arms run the *same*
seeded Monkey segments (identical seeds, event counts and throttle):

  CONTROL   : segments on a nominal device
  TREATMENT : before each segment C1 applies one perturbation episode, kept in force during the
              segment and reverted afterwards (rotation, dark mode, font+RTL locale, background +
              trim, real RAM pressure across a background/resume, offline, slow network, CPU 90%,
              incoming call)

Arm order alternates per app. Monkey's own system keys, app switches and keyboard flips are off,
so the control arm never changes configuration or lifecycle by itself.

Failures are read from the device: logcat crash buffer (FATAL EXCEPTION blocks and native
tombstones for the package) and ANR reports. A failure signature is exception class + the first
stack frame in the app's own code. Each TREATMENT failure is attributed with C1's engine.

Validation: every signature seen only under TREATMENT is replayed up to 3 times with its
episode alone and 3 times without it (same Monkey seed). It is "environment-dependent" when it
reproduces with the episode and never without.

Each Monkey segment is capped at MONKEY_CAP_SEC in both arms.

Run:  python evaluation/defect_exposure_experiment.py [segment_events] [seed] [--resume]
Out:  results/defect_exposure_experiment.json
"""

import json
import os
import re
import sys
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from orchestrator import PerturbationOrchestrator  # noqa: E402

Episode = Tuple[str, Callable[[PerturbationOrchestrator, str], None], Callable[[PerturbationOrchestrator, str], None]]


def _bg_trim(o, p):
    o.interruption.background_app(0)
    o.system.inject_memory_pressure("COMPLETE", p)
    time.sleep(1.5)
    o.interruption.resume_app(p)


def _ram_kill(o, p):
    o.interruption.background_app(0)
    o.system.set_ram_pressure(85, p)
    time.sleep(3)
    o.interruption.resume_app(p)


def _call(o, p):
    o.interruption.trigger_incoming_call()
    time.sleep(3)
    o.interruption.dismiss_call()


def _slow_net(o, p):
    o.network.set_bandwidth_profile("edge")
    o.network.inject_latency(1500)
    o.network.inject_packet_loss(10)


EPISODES: List[Episode] = [
    ("ROTATE_LANDSCAPE", lambda o, p: o.context.set_orientation("landscape"),
     lambda o, p: o.context.set_orientation("portrait")),
    ("DARK_MODE", lambda o, p: o.context.set_dark_mode(True), lambda o, p: o.context.set_dark_mode(False)),
    ("FONT_1.3_RTL", lambda o, p: (o.context.set_font_scale(1.3), o.context.set_locale("ar-EG", p)),
     lambda o, p: o.context.revert()),
    ("BACKGROUND_TRIM", _bg_trim, lambda o, p: None),
    ("RAM_PRESSURE_85", _ram_kill, lambda o, p: o.system.set_ram_pressure(0, p)),
    ("OFFLINE", lambda o, p: o.network.set_mode("offline"), lambda o, p: o.network.set_mode("normal")),
    ("SLOW_NETWORK", _slow_net, lambda o, p: o.network.revert()),
    ("CPU_90", lambda o, p: o.system.set_cpu_load(90), lambda o, p: o.system.set_cpu_load(0)),
    ("INCOMING_CALL", _call, lambda o, p: None),
]

FATAL_RE = re.compile(r"^\s*(\d+\.\d+)\s+\d+\s+\d+\s+E AndroidRuntime:\s?(.*)$")
TOMB_RE = re.compile(r"^\s*(\d+\.\d+)\s+\d+\s+\d+\s+F DEBUG\s*:\s?(.*)$")
ANR_RE = re.compile(r"^\s*(\d+\.\d+)\s+\d+\s+\d+\s+E ActivityManager:\s+ANR in (\S+)")


MONKEY_CAP_SEC = 40   # same cap in both arms; a screen with no focused window makes Monkey wait ~5 s per key


def monkey(o: PerturbationOrchestrator, pkg: str, seed: int, events: int) -> None:
    o.adb.run_shell(
        f"timeout {MONKEY_CAP_SEC} monkey -p {pkg} -s {seed} --throttle 120 --pct-syskeys 0 --pct-appswitch 0 --pct-flip 0 "
        f"--ignore-crashes --ignore-timeouts --ignore-security-exceptions -v {events} >/dev/null 2>&1")


def read_failures(o: PerturbationOrchestrator, pkg: str) -> List[Dict[str, Any]]:
    """Fatal Java crashes, native crashes and ANRs of pkg since the last clear; clears the buffers."""
    crash = o.adb.run_shell("logcat -d -b crash -v epoch")
    main = o.adb.run_shell("logcat -d -b main,system -v epoch -s ActivityManager:E")
    o.adb.run_shell("logcat -b crash -b main -b system -c")
    out: List[Dict[str, Any]] = []
    block: Optional[Dict[str, Any]] = None
    root = ".".join(pkg.split(".")[:2])

    def close():
        if block and block["pkg"] == pkg:
            frame = next((f for f in block["frames"] if root in f), block["frames"][0] if block["frames"] else "")
            exc = block["exc"] or "UnknownException"
            out.append({"kind": "CRASH", "exception": exc.split(":")[0].strip(), "message": exc,
                        "frame": frame, "epoch_ms": int(block["t"] * 1000),
                        "signature": f"{exc.split(':')[0].strip()} @ {frame}"})

    for line in crash.splitlines():
        m = FATAL_RE.match(line)
        if not m:
            t = TOMB_RE.match(line)
            if t and f">>> {pkg} <<<" in t.group(2):
                out.append({"kind": "NATIVE_CRASH", "exception": "NativeCrash", "message": t.group(2),
                            "frame": "", "epoch_ms": int(float(t.group(1)) * 1000),
                            "signature": f"NativeCrash @ {pkg}"})
            continue
        t_s, msg = float(m.group(1)), m.group(2)
        if msg.startswith("FATAL EXCEPTION"):
            close()
            block = {"t": t_s, "pkg": None, "exc": None, "frames": []}
        elif block is not None:
            if msg.startswith("Process:"):
                block["pkg"] = msg.split("Process:")[1].split(",")[0].strip()
            elif msg.strip().startswith("at "):
                block["frames"].append(msg.strip()[3:])
            elif block["exc"] is None and msg.strip() and not msg.startswith("Caused by"):
                block["exc"] = msg.strip()
    close()
    for line in main.splitlines():
        m = ANR_RE.match(line)
        if m and m.group(2).split(":")[0] == pkg:
            out.append({"kind": "ANR", "exception": "ANR", "message": line.strip(), "frame": "",
                        "epoch_ms": int(float(m.group(1)) * 1000), "signature": f"ANR @ {pkg}"})
    return out


def fresh_launch(o: PerturbationOrchestrator, pkg: str) -> None:
    o.adb.run_shell(f"am force-stop {pkg}")
    o.adb.run_shell(f"monkey -p {pkg} -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1")
    time.sleep(2.0)


def run_arm(o: PerturbationOrchestrator, pkg: str, treatment: bool, seed: int, events: int) -> Dict[str, Any]:
    o.reset_all()
    read_failures(o, pkg)  # clear
    fresh_launch(o, pkg)
    failures: List[Dict[str, Any]] = []
    t0 = time.time()
    for i, (name, apply, revert) in enumerate(EPISODES):
        if treatment:
            apply(o, pkg)
        monkey(o, pkg, seed + i, events)
        for f in read_failures(o, pkg):
            f["segment"], f["episode"] = i, (name if treatment else None)
            failures.append(f)
        if treatment:
            revert(o, pkg)
        if not o.adb.run_shell(f"pidof {pkg}").strip():
            fresh_launch(o, pkg)
    o.reset_all()
    return {"failures": failures, "seconds": round(time.time() - t0, 1)}


def replay(o: PerturbationOrchestrator, pkg: str, ep_idx: int, signature: str, seed: int, events: int,
           with_episode: bool, tries: int = 3) -> int:
    name, apply, revert = EPISODES[ep_idx]
    hits = 0
    for _ in range(tries):
        o.reset_all()
        read_failures(o, pkg)
        fresh_launch(o, pkg)
        if with_episode:
            apply(o, pkg)
        monkey(o, pkg, seed + ep_idx, events)
        if any(f["signature"] == signature for f in read_failures(o, pkg)):
            hits += 1
        if with_episode:
            revert(o, pkg)
    o.reset_all()
    return hits


def main(events: int = 60, seed: int = 4242) -> Dict[str, Any]:
    o = PerturbationOrchestrator(log_path=os.path.join(ROOT, "results", "defect_exposure_events.json"))
    if o.adb.is_simulated:
        raise SystemExit("RQ3 needs a live device.")
    pkgs = [l.replace("package:", "").strip() for l in o.adb.run_shell("pm list packages -3").splitlines()
            if l.strip().startswith("package:")]
    pkgs = sorted(p for p in pkgs if p)
    print(f"[RQ3] {len(pkgs)} apps, {len(EPISODES)} segments x {events} events per arm")
    apps: Dict[str, Any] = {}
    out_path = os.path.join(ROOT, "results", "defect_exposure_experiment.json")
    if "--resume" in sys.argv and os.path.exists(out_path):
        prev = json.load(open(out_path, encoding="utf-8"))
        if prev.get("partial"):
            apps = prev["apps"]
            print(f"[RQ3] resuming: {len(apps)} apps already done")

    for n, pkg in enumerate(pkgs):
        if pkg in apps:
            continue
        order = [False, True] if n % 2 == 0 else [True, False]
        arms = {}
        for treat in order:
            arms["TREATMENT" if treat else "CONTROL"] = run_arm(o, pkg, treat, seed, events)
        ctrl_sigs = {f["signature"] for f in arms["CONTROL"]["failures"]}
        treat_fail = arms["TREATMENT"]["failures"]
        if treat_fail:
            rep = o.correlate_failures([{
                "id": f"{pkg}#{i}", "type": f["exception"].split(".")[-1].upper()
                if f["kind"] == "CRASH" else f["kind"], "description": f["message"],
                "component": pkg, "epoch_ms": f["epoch_ms"]} for i, f in enumerate(treat_fail)])
            for f, a in zip(treat_fail, rep["attributions"]):
                f["attributed_trigger"], f["confidence"] = a["primary_trigger"], a["confidence"]
                f["attribution_basis"] = a.get("attribution_basis")
        validations = []
        for sig in sorted({f["signature"] for f in treat_fail} - ctrl_sigs):
            f = next(x for x in treat_fail if x["signature"] == sig)
            w = replay(o, pkg, f["segment"], sig, seed, events, True)
            wo = replay(o, pkg, f["segment"], sig, seed, events, False)
            validations.append({"signature": sig, "episode": f["episode"], "repro_with_episode": f"{w}/3",
                                "repro_without_episode": f"{wo}/3", "environment_dependent": w > 0 and wo == 0})
        apps[pkg] = {
            "order": ["TREATMENT" if t else "CONTROL" for t in order],
            "control": arms["CONTROL"], "treatment": arms["TREATMENT"],
            "control_signatures": sorted(ctrl_sigs),
            "treatment_signatures": sorted({f["signature"] for f in treat_fail}),
            "treatment_only_validated": validations,
        }
        print(f"  [{n+1:02d}/{len(pkgs)}] {pkg:40s} control={len(ctrl_sigs)} "
              f"treatment={len(apps[pkg]['treatment_signatures'])} validated={validations}")
        with open(out_path, "w", encoding="utf-8") as fh:   # checkpoint after every app
            json.dump({"partial": True, "apps": apps}, fh, indent=2)

    total_c = sum(len(a["control_signatures"]) for a in apps.values())
    total_t = sum(len(a["treatment_signatures"]) for a in apps.values())
    union_t_only = sum(len(set(a["treatment_signatures"]) - set(a["control_signatures"])) for a in apps.values())
    env_dep = sum(v["environment_dependent"] for a in apps.values() for v in a["treatment_only_validated"])
    summary = {
        "apps": len(apps), "segments_per_arm": len(EPISODES), "events_per_segment": events, "seed": seed,
        "unique_failure_signatures_control": total_c,
        "unique_failure_signatures_treatment": total_t,
        "treatment_only_signatures": union_t_only,
        "environment_dependent_confirmed": env_dep,
        "apps_with_failure_control": sum(1 for a in apps.values() if a["control_signatures"]),
        "apps_with_failure_treatment": sum(1 for a in apps.values() if a["treatment_signatures"]),
        "failure_events_control": sum(len(a["control"]["failures"]) for a in apps.values()),
        "failure_events_treatment": sum(len(a["treatment"]["failures"]) for a in apps.values()),
    }
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump({"partial": False, "device": o.adb.device_id, "summary": summary, "apps": apps}, fh, indent=2)
    print(json.dumps(summary, indent=1))
    return summary


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    main(int(args[0]) if args else 60, int(args[1]) if len(args) > 1 else 4242)
