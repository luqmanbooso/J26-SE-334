"""How much time the engine itself needs per action.

The proposal allows 50 ms of computation per action, the app's own time not
counted, and asks for at least 2 actions a second. The phone here is simulated
and its clock is not the real one, so nothing is waited for: what is timed is
the persona's decision, the gesture, the probe's judgement, the state update and
the record. Reading a screen is timed apart, on a saved dump of a real app.

    python measure_overhead.py            # writes results/exp-06/summary.json
"""
import json
import os
import platform
import time

import numpy as np

from bridge.frame_probe import FrameProbe
from bridge.hierarchy import (parse_hierarchy, scroll_view, structural_signature,
                              tappable_targets)
from engine.controller import AdaptiveFeedbackController
from models.profiles import PROFILES, build_engine
from simulation.fake_phone import HEALTHY, FakePhone, Reaction

OUT = "results/exp-06"
ACTIONS = 1000
LIMIT_MS, MIN_RATE = 50.0, 2.0
TARGET = {"id": "button", "x": 540, "y": 1200, "width": 300, "height": 120}


def _summary(seconds):
    ms = np.array(seconds) * 1000.0
    return {"n": len(ms), "mean_ms": round(float(ms.mean()), 3),
            "p95_ms": round(float(np.percentile(ms, 95)), 3),
            "max_ms": round(float(ms.max()), 3)}


def _time(step, n):
    out = []
    for _ in range(n):
        t = time.perf_counter()
        step()
        out.append(time.perf_counter() - t)
    return out


def actions(profile, reaction):
    phone = FakePhone(reaction)
    simulator, cognitive = build_engine(profile, seed=1)
    controller = AdaptiveFeedbackController(
        simulator, cognitive, FrameProbe(phone, "com.example", clock=phone.clock,
                                         sleep=phone.sleep),
        phone.tap, clock=phone.clock)
    return _time(lambda: controller.act(TARGET), ACTIONS)


def read_screen(dump):
    def step():
        tappable_targets(parse_hierarchy(dump))
        structural_signature(dump)
        scroll_view(dump)
    return step


def main():
    os.makedirs(OUT, exist_ok=True)
    slow = Reaction(blocked_s=2.0)
    runs = {f"{p}/{name}": _summary(actions(p, r)) for p in sorted(PROFILES)
            for name, r in (("healthy", HEALTHY), ("slow", slow))}
    screen = _summary(_time(read_screen("window_dump.xml"), 200))
    worst = max(r["mean_ms"] for r in runs.values()) + screen["mean_ms"]
    p95 = max(r["p95_ms"] for r in runs.values()) + screen["p95_ms"]
    summary = {
        "limit_ms": LIMIT_MS, "min_actions_per_s": MIN_RATE,
        "per_action": runs, "reading_a_screen": screen,
        "worst_mean_ms": round(worst, 3), "worst_p95_ms": round(p95, 3),
        "engine_actions_per_s": round(1000.0 / worst, 1),
        "checks": {"overhead_within_limit": p95 <= LIMIT_MS,
                   "rate_reached": 1000.0 / worst >= MIN_RATE},
        "machine": platform.processor() or platform.machine(),
        "note": "engine only; on a phone the app's reaction and adb take most of the time",
    }
    with open(f"{OUT}/summary.json", "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2)
    print(json.dumps({k: v for k, v in summary.items() if k != "per_action"}, indent=2))


if __name__ == "__main__":
    main()
