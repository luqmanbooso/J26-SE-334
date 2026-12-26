"""RQ4: ground-truth benchmark for the environment-to-failure attribution engine.

Generates perturbation sessions in the exact event format C1's stressors log, plants one failure
per session whose cause is known, and scores the engine against three baselines:

  B1  last-event        : blame the most recent injection before the failure
  B2  type-matched last : most recent injection whose family matches the failure class
  B3  window-only       : the C1 engine without active-stressor replay (ablation)
  C1  full engine       : causality window + replay of stressors still active at failure time

Each session holds 3-8 stressor episodes (some cleared again), decoy stressors from other
families, and APP_TELEMETRY / SCHEDULER noise every 2 s. The causal stressor is the only stressor
of its family active at failure time. Its effect lags the injection either briefly (0.2-3.0 s, as
for a dropped socket) or long (4-60 s, as for a memory kill or a timeout under sustained latency).
20% of sessions are null cases: no stressor of the failure's family is active, so the correct
answer is "unclassified".

What this does and does not test: the failure-class -> stressor-family table is the engine's own,
so the benchmark measures the temporal reasoning (windowing, clear/revert tracking, decoy and
noise rejection, null rejection), not whether that table is right for real apps. RQ3 checks real
crashes on a device.

Run:  python evaluation/attribution_benchmark.py [sessions] [seed]
Out:  results/attribution_benchmark[_tag]_seed<seed>.json   (args: sessions seed tag)
"""

import json
import os
import random
import sys
from typing import Any, Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from attribution_engine import EnvironmentAttributionEngine  # noqa: E402

# (family, category, action, params, clear_event(category, action, params))
TEMPLATES: List[Tuple[str, str, str, Dict[str, Any], Tuple[str, str, Dict[str, Any]]]] = [
    ("NET", "NETWORK_LATENCY", "LATENCY_INJECTED", {"latency_ms": 1200},
     ("NETWORK_LATENCY", "LATENCY_INJECTED", {"latency_ms": 0})),
    ("NET", "NETWORK_PACKET_LOSS", "PACKET_LOSS_SIMULATED", {"loss_pct": 7},
     ("NETWORK_PACKET_LOSS", "PACKET_LOSS_SIMULATED", {"loss_pct": 0})),
    ("NET", "NETWORK_THROTTLE", "BANDWIDTH_PROFILE_SET", {"profile": "edge"},
     ("NETWORK", "NETWORK_RESET_NOMINAL", {})),
    ("NET", "NETWORK_DNS", "DNS_RESOLUTION_FAILURE", {"active": True},
     ("NETWORK_DNS", "DNS_RESOLUTION_FAILURE", {"active": False})),
    ("SYS", "SYSTEM_CPU", "CPU_LOAD_INJECTED", {"target_cpu_pct": 90},
     ("SYSTEM_CPU", "CPU_LOAD_CLEARED", {})),
    ("SYS", "SYSTEM_RAM", "LMK_MEMORY_PRESSURE", {"ram_pct": 85},
     ("SYSTEM_RAM", "RAM_PRESSURE_CLEARED", {})),
    ("SYS", "SYSTEM_THERMAL", "THERMAL_THROTTLE_PROFILE", {"state": "Critical"},
     ("SYSTEM_HARDWARE", "SYSTEM_RESET_NOMINAL", {})),
    ("CTX", "CONTEXT_ORIENTATION", "ORIENTATION_CHANGED", {"mode": "landscape"},
     ("CONTEXT", "CONTEXT_RESET_DEFAULTS", {})),
    ("CTX", "CONTEXT_DISPLAY", "FONT_SCALE_CHANGED", {"scale": 1.3},
     ("CONTEXT", "CONTEXT_RESET_DEFAULTS", {})),
    ("CTX", "CONTEXT_LOCALE", "LOCALE_CHANGED", {"locale": "ar-EG"},
     ("CONTEXT", "CONTEXT_RESET_DEFAULTS", {})),
    ("INT", "INTERRUPTION_CALL", "INCOMING_CALL_RINGING", {"number": "15555215554"},
     ("INTERRUPTION_CALL", "CALL_TERMINATED", {})),
    ("INT", "INTERRUPTION_LIFECYCLE", "APP_BACKGROUNDED", {"duration_sec": 3},
     ("INTERRUPTION", "INTERRUPTIONS_CLEARED", {})),
]

# Failure classes each family can cause (engine vocabulary: type + description).
FAILURE_CLASSES = {
    "NET": [("NETWORK_TIMEOUT", "SocketTimeoutException while syncing"),
            ("CRASH_RUNTIME", "java.net.UnknownHostException: network unreachable")],
    "SYS": [("ANR", "Input dispatching timed out"),
            ("CRASH_LMK", "App process killed under memory pressure")],
    "CTX": [("LAYOUT_OVERFLOW", "Text truncation after configuration change"),
            ("VISUAL_BUG", "Widget collision in landscape")],
    "INT": [("ILLEGAL_STATE", "IllegalStateException: Can not perform this action after onSaveInstanceState"),
            ("STATE_LOSS", "Form state lost on resume")],
}
FAMILY_PREFIX = {"NET": "NETWORK", "SYS": "SYSTEM", "CTX": "CONTEXT", "INT": "INTERRUPTION"}
ACTION_FAMILY = {t[2]: t[0] for t in TEMPLATES}
UNCLASSIFIED = EnvironmentAttributionEngine.UNCLASSIFIED
WINDOW_MS = 3500


class WindowOnlyEngine(EnvironmentAttributionEngine):
    """Ablation: the C1 engine with active-stressor replay switched off."""

    @classmethod
    def _active_stressor_events(cls, events, fail_epoch):  # type: ignore[override]
        return []


def _ev(t_ms: int, cat: str, act: str, params: Dict[str, Any]) -> Dict[str, Any]:
    return {"epoch_ms": t_ms, "category": cat, "action": act, "parameters": params, "status": "APPLIED"}


def _active_at(episodes: List[Dict[str, Any]], t: int) -> List[Dict[str, Any]]:
    return [e for e in episodes if e["t_on"] <= t and (e["t_off"] is None or e["t_off"] > t)]


def make_session(rng: random.Random, null_case: bool, t0: int = 1_800_000_000_000) -> Dict[str, Any]:
    """One session: event log, failure record, and the ground-truth cause (None for null cases)."""
    duration = rng.randint(60_000, 180_000)
    t_fail = t0 + rng.randint(int(duration * 0.5), duration)
    fail_family = rng.choice(list(FAILURE_CLASSES))
    episodes: List[Dict[str, Any]] = []

    cause = None
    if not null_case:
        tpl = rng.choice([t for t in TEMPLATES if t[0] == fail_family])
        long_lag = rng.random() < 0.5
        lag = rng.randint(4_000, 60_000) if long_lag else rng.randint(200, 3_000)
        cause = {"tpl": tpl, "t_on": t_fail - lag, "t_off": None, "lag_ms": lag, "causal": True}
        episodes.append(cause)

    # Same-family stressors that ended before the failure (well before the window, so they are
    # unambiguously not the cause), and other-family decoys that may still be active or fall
    # inside the window.
    for _ in range(rng.randint(3, 8)):
        tpl = rng.choice(TEMPLATES)
        if tpl[0] == fail_family:
            # Ends before the window opens and before the cause is injected: a family-wide reset
            # (NETWORK_RESET_NOMINAL, ...) after the cause would otherwise switch the cause off.
            latest_off = t_fail - WINDOW_MS - 1_000
            if cause:
                latest_off = min(latest_off, cause["t_on"] - 1_000)
            off = latest_off - rng.randint(0, 30_000)
            on = off - rng.randint(2_000, 30_000)
            episodes.append({"tpl": tpl, "t_on": on, "t_off": off, "causal": False})
        else:
            on = t0 + rng.randint(0, t_fail - t0 - 200)
            if rng.random() < 0.3:
                on = t_fail - rng.randint(200, WINDOW_MS)  # decoy injected right before failure
            off = None if rng.random() < 0.5 else on + rng.randint(1_000, 40_000)
            episodes.append({"tpl": tpl, "t_on": on, "t_off": off, "causal": False})

    # Pulse: a second stressor of the cause's family switched on after the cause and off again
    # before the window opens (as an interruption schedule or a latency spike does). It is the
    # most recent same-family injection but is not in effect at failure time.
    if cause is not None and cause["lag_ms"] > WINDOW_MS + 4_000 and rng.random() < 0.4:
        pulses = [t for t in TEMPLATES if t[0] == fail_family and t[2] != cause["tpl"][2]
                  and t[4][0] == t[1]]  # only stressors with their own, non-family-wide clear
        if pulses:
            tpl = rng.choice(pulses)
            on = rng.randint(cause["t_on"] + 500, t_fail - WINDOW_MS - 2_500)
            off = rng.randint(on + 500, t_fail - WINDOW_MS - 500)
            episodes.append({"tpl": tpl, "t_on": on, "t_off": off, "causal": False, "pulse": True})

    events: List[Dict[str, Any]] = []
    for e in episodes:
        fam, cat, act, params, clr = e["tpl"]
        events.append(_ev(e["t_on"], cat, act, dict(params)))
        if e["t_off"] is not None:
            events.append(_ev(e["t_off"], clr[0], clr[1], dict(clr[2])))
    for t in range(t0, t_fail + 2_000, 2_000):           # monitor + scheduler noise
        events.append(_ev(t + rng.randint(0, 300), "APP_TELEMETRY", "APP_RESPONSE_SAMPLE", {"fps": 30}))
        if rng.random() < 0.1:
            events.append(_ev(t + 700, "SCHEDULER", "STEP_HOOK_FIRED", {"step": "MID_TRANSACTION"}))
    events.sort(key=lambda ev: ev["epoch_ms"])

    ftype, fdesc = rng.choice(FAILURE_CLASSES[fail_family])
    failure = {"id": "F", "type": ftype, "description": fdesc, "component": "app", "epoch_ms": t_fail}

    # Ground-truth sanity: with a cause, it must be the only active stressor of its family.
    if cause is not None:
        same = [e for e in _active_at(episodes, t_fail) if e["tpl"][0] == fail_family]
        assert same == [cause], "generator invariant broken"
    return {
        "events": events, "failure": failure, "family": fail_family,
        "truth": cause["tpl"][2] if cause else None,
        "lag_ms": cause["lag_ms"] if cause else None,
        "pulse": any(e.get("pulse") for e in episodes),
    }


def _causal_injections(events: List[Dict[str, Any]], t_fail: int) -> List[Dict[str, Any]]:
    skip = EnvironmentAttributionEngine.NON_CAUSAL_CATEGORIES
    out = []
    for e in events:
        if e["epoch_ms"] > t_fail or e["category"] in skip:
            continue
        a = e["action"]
        if any(w in a for w in ("RESET", "CLEARED", "TERMINATED")):
            continue
        if any(e["parameters"].get(k, object()) == v for k, v in EnvironmentAttributionEngine._OFF_PARAMS):
            continue
        out.append(e)
    return out


def baseline_last_event(s: Dict[str, Any]) -> Optional[str]:
    inj = _causal_injections(s["events"], s["failure"]["epoch_ms"])
    return inj[-1]["action"] if inj else None


def baseline_type_matched_last(s: Dict[str, Any]) -> Optional[str]:
    prefix = FAMILY_PREFIX[s["family"]]
    inj = [e for e in _causal_injections(s["events"], s["failure"]["epoch_ms"]) if e["category"].startswith(prefix)]
    return inj[-1]["action"] if inj else None


def _engine_answer(engine: EnvironmentAttributionEngine, s: Dict[str, Any]) -> Tuple[Optional[str], str]:
    rep = engine.correlate([s["failure"]], s["events"])["attributions"][0]
    trig = rep["primary_trigger"]
    return (None if trig == UNCLASSIFIED else trig), rep.get("attribution_basis", "")


def run(n_sessions: int = 2000, seed: int = 7) -> Dict[str, Any]:
    rng = random.Random(seed)
    full, window_only = EnvironmentAttributionEngine("unused.json"), WindowOnlyEngine("unused.json")
    methods = ["B1_last_event", "B2_type_matched_last", "B3_window_only", "C1_full_engine"]
    tallies = {m: {"causal_short": [0, 0], "causal_long": [0, 0], "null": [0, 0], "pulse": [0, 0],
                   "family_level": [0, 0],
                   "per_family": {f: [0, 0] for f in FAILURE_CLASSES}} for m in methods}
    basis_counts: Dict[str, int] = {}

    for i in range(n_sessions):
        s = make_session(rng, null_case=(rng.random() < 0.2))
        c1_ans, basis = _engine_answer(full, s)
        basis_counts[basis] = basis_counts.get(basis, 0) + 1
        answers = {
            "B1_last_event": baseline_last_event(s),
            "B2_type_matched_last": baseline_type_matched_last(s),
            "B3_window_only": _engine_answer(window_only, s)[0],
            "C1_full_engine": c1_ans,
        }
        for m, ans in answers.items():
            ok = ans == s["truth"]
            if s["truth"] is None:
                bucket = "null"
            else:
                bucket = "causal_short" if s["lag_ms"] <= WINDOW_MS else "causal_long"
                tallies[m]["per_family"][s["family"]][0] += ok
                tallies[m]["per_family"][s["family"]][1] += 1
                tallies[m]["family_level"][0] += ACTION_FAMILY.get(ans) == s["family"]
                tallies[m]["family_level"][1] += 1
                if s["pulse"]:
                    tallies[m]["pulse"][0] += ok
                    tallies[m]["pulse"][1] += 1
            tallies[m][bucket][0] += ok
            tallies[m][bucket][1] += 1

    def pct(a: List[int]) -> float:
        return round(100.0 * a[0] / a[1], 1) if a[1] else 0.0

    summary: Dict[str, Any] = {}
    for m in methods:
        t = tallies[m]
        causal = [t["causal_short"][0] + t["causal_long"][0], t["causal_short"][1] + t["causal_long"][1]]
        overall = [causal[0] + t["null"][0], causal[1] + t["null"][1]]
        summary[m] = {
            "accuracy_overall_pct": pct(overall),
            "accuracy_causal_pct": pct(causal),
            "accuracy_short_lag_pct": pct(t["causal_short"]),
            "accuracy_long_lag_pct": pct(t["causal_long"]),
            "accuracy_pulse_sessions_pct": pct(t["pulse"]),
            "family_level_accuracy_causal_pct": pct(t["family_level"]),
            "null_correct_rejection_pct": pct(t["null"]),
            "per_family_accuracy_pct": {f: pct(v) for f, v in t["per_family"].items()},
            "n": {"short": t["causal_short"][1], "long": t["causal_long"][1], "null": t["null"][1],
                  "pulse": t["pulse"][1]},
        }
    return {"sessions": n_sessions, "seed": seed, "window_ms": WINDOW_MS,
            "c1_attribution_basis_counts": basis_counts, "methods": summary}


if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 2000
    sd = int(sys.argv[2]) if len(sys.argv) > 2 else 7
    tag = sys.argv[3] if len(sys.argv) > 3 else ""
    out = run(n, sd)
    os.makedirs(os.path.join(ROOT, "results"), exist_ok=True)
    path = os.path.join(ROOT, "results", f"attribution_benchmark{('_' + tag) if tag else ''}_seed{sd}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2)
    print(json.dumps(out["methods"], indent=1))
    print("basis:", out["c1_attribution_basis_counts"])
    print(f"[+] {path}")
