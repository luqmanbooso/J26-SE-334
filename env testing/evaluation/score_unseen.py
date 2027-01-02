"""Scores attribution engines on the stored crashes of unseen_crash_experiment.py.

Every engine gets the same failure record and event log. An answer is correct when it names an event that
brings the crash back on its own, or "unclassified" when the crash needs no event. Crashes without an
established cause are not scored. Engines are read from git (COMMITS), so every version sees identical input;
v2 ignores the fields it does not know (stack, causes, process start).

Run:  python evaluation/score_unseen.py [--fdroid]
Out:  results/unseen_crash_scores.json         Themis rounds, v3 against v2
      results/unseen_crash_scores_fdroid.json  F-Droid round, v4 (the current file) against v3, and v2
"""
import json
import os
import subprocess
import sys
import types
from math import comb
from typing import Any, Dict, List

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [ROOT, HERE]

from attribution_engine import EnvironmentAttributionEngine  # noqa: E402
from unseen_crash_experiment import EVENTS, OUT, OUT2, OUT3  # noqa: E402

COMMITS = {"v2": "c08714a", "v3": "407e3a0"}
NONE = EnvironmentAttributionEngine.UNCLASSIFIED


def engine(version: str) -> Any:
    src = subprocess.run(["git", "show", f"{COMMITS[version]}:env testing/attribution_engine.py"], cwd=ROOT,
                         capture_output=True, check=True).stdout.decode("utf-8")
    mod = types.ModuleType(f"attribution_engine_{version}")
    exec(compile(src, f"attribution_engine_{version}.py", "exec"), mod.__dict__)
    return mod.EnvironmentAttributionEngine("missing.json")


def last_event(failure: Dict[str, Any], events: List[Dict[str, Any]]) -> str:
    """Baseline: blame the latest injected event before the crash."""
    actions = {a for _, names in EVENTS.values() for a in names}
    before = [e for e in events if e["action"] in actions and e["epoch_ms"] <= failure["epoch_ms"] + 500]
    return max(before, key=lambda e: e["epoch_ms"])["action"] if before else NONE


def wilson(k: int, n: int) -> List[float]:
    if not n:
        return [0.0, 0.0]
    z, p = 1.96, k / n
    mid, half = p + z * z / (2 * n), z * ((p * (1 - p) + z * z / (4 * n)) / n) ** 0.5
    return [round(100 * (mid - half) / (1 + z * z / n), 1), round(100 * (mid + half) / (1 + z * z / n), 1)]


def main(fdroid: bool = False) -> None:
    rounds = [json.load(open(p, encoding="utf-8")) for p in ((OUT3,) if fdroid else (OUT, OUT2)) if os.path.exists(p)]
    for i, d in enumerate(rounds, 1):
        for c in d["crashes"]:
            c["round"] = i
    data = {"apps": rounds[0]["apps"], "crashes": [c for d in rounds for c in d["crashes"]]}
    scored = [c for c in data["crashes"] if c["truth"]["causes"] is not None]
    engines = {"v3": engine("v3"), "v2": engine("v2")}
    if fdroid:
        engines = {"v4": EnvironmentAttributionEngine("missing.json"), **engines}
    answer = {n: (lambda c, e=e: e.correlate([c["failure"]], c["events"])["attributions"][0]["primary_trigger"])
              for n, e in engines.items()}
    answer["last_event"] = lambda c: last_event(c["failure"], c["events"])
    rows = []
    for c in scored:
        right = {a for ev in c["truth"]["causes"] for a in EVENTS[ev][1]} or {NONE}
        row = {"round": c["round"], "app": c["app"], "signature": c["signature"], "causes": c["truth"]["causes"]}
        for name, fn in answer.items():
            row[name] = fn(c)
            row[name + "_ok"] = row[name] in right
        rows.append(row)
    out: Dict[str, Any] = {"apps_tested": sum(a["installed"] for a in data["apps"].values()),
                           "distinct_crashes": len(data["crashes"]), "scored": len(rows),
                           "left_out": [{"app": c["app"], "signature": c["signature"], "why": c["truth"]["left_out"]}
                                        for c in data["crashes"] if c["truth"]["causes"] is None], "methods": {}}
    for name in answer:
        groups = {"all": rows, "caused_by_event": [r for r in rows if r["causes"]],
                  "no_event_needed": [r for r in rows if not r["causes"]],
                  "round_1": [r for r in rows if r["round"] == 1], "round_2": [r for r in rows if r["round"] == 2]}
        out["methods"][name] = {g: {"correct": sum(r[name + "_ok"] for r in rs), "n": len(rs),
                                    "ci95_pct": wilson(sum(r[name + "_ok"] for r in rs), len(rs))}
                                for g, rs in groups.items()}
    new, old = ("v4", "v3") if fdroid else ("v3", "v2")
    better = sum(r[new + "_ok"] and not r[old + "_ok"] for r in rows)
    worse = sum(r[old + "_ok"] and not r[new + "_ok"] for r in rows)
    n = better + worse
    p = min(1.0, 2 * sum(comb(n, k) for k in range(min(better, worse) + 1)) / 2 ** n) if n else 1.0
    out[f"{new}_vs_{old}"] = {f"only_{new}_right": better, f"only_{old}_right": worse, "mcnemar_exact_p": round(p, 4)}
    out["rows"] = rows
    json.dump(out, open(os.path.join(ROOT, "results", f"unseen_crash_scores{'_fdroid' if fdroid else ''}.json"), "w", encoding="utf-8"), indent=2)
    print(json.dumps({k: v for k, v in out.items() if k != "rows"}, indent=1))


if __name__ == "__main__":
    main("--fdroid" in sys.argv)
