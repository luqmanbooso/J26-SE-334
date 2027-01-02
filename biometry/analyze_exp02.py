"""EXP-02 analysis: turn a session's raw timelines into comparable evidence.

    ../.venv/bin/python analyze_exp02.py results/exp-02/mon-3g

Reads the session's manifest and per-arm timelines, aligns them against C1's
perturbation log when one is present (epoch_ms in his events vs each arm's
started_epoch_ms + t_ms here), and writes analysis.json + analysis.png back
into the session folder.

Runs are compared, not taps. The taps of one run share a persona's mood and an
app's state, so they are not independent, and testing them as if they were makes
any small difference look certain. With several runs per arm each run gives one
number per measure, and full-adaptive is compared with each other arm by Vargha and Delaney's A12 (the
chance that a run of one arm scores higher than a run of the other; 0.5 is no
difference) and an exact Mann-Whitney test, Holm-corrected over every test made.

The script computes; it does not conclude. Whether the numbers support,
partially support or refute the coupling pillar of CLAIM-01 is written by the
researcher into the experiment note, from these outputs.

Pre-registered expectations (written 2026-10-17, before any session ran):
  - full-adaptive: stress should RISE while the app degrades under C1's
    profile and track it — misses, bursts and stalls increasing with it.
  - static arms: by construction their stress cannot move; any behavioural
    drift there measures the environment, not the model.
  - REFUTATION: if full-adaptive's behaviour is indistinguishable from
    noise-only under degradation, the coupling pillar fails. Say so.
"""
import argparse
import itertools
import json
import math
import statistics
import sys
from pathlib import Path

from models.cognitive import CognitiveStateModel

RESET_ACTIONS = {"ENVIRONMENT_FULL_RESET", "SYSTEM_RESET_NOMINAL",
                 "NETWORK_RESET_NOMINAL", "CONTEXT_RESET_DEFAULTS",
                 "INTERRUPTIONS_CLEARED", "CALL_TERMINATED",
                 "CPU_LOAD_CLEARED", "RAM_PRESSURE_CLEARED",
                 # A CPU or RAM fault that reached its time limit and switched itself off.
                 "STRESS_TTL_EXPIRED"}


def load_arm(path):
    data = json.loads(Path(path).read_text())
    # An inconclusive action (an unreadable screen) says nothing about either arm.
    return [r for r in data["records"] if r.get("signal") != "inconclusive"]


def _froze(record):
    """The app did not answer. Runs from before `signal` existed could not tell
    that from a tap with nothing to show, so there every quiet window counts."""
    if "signal" in record:
        return record["signal"] == "frozen"
    return not record["responded"]


# What runs are compared on. Stress itself is reported per arm but not tested:
# the static arms have it pinned, so a difference there is by construction.
MEASURES = ("miss_rate", "mean_error_px", "rage_bursts", "hesitations", "stalls",
            "faults")


def a12(a, b):
    """Chance that a value from `a` is higher than one from `b`, ties half."""
    return sum((x > y) + 0.5 * (x == y) for x in a for y in b) / (len(a) * len(b))


def exact_p(a, b, most=200_000):
    """Two-sided exact Mann-Whitney p, ties allowed: the share of all ways to
    split the pooled runs that separate the arms at least as much. None if there
    are too many ways to try."""
    pooled, k = list(a) + list(b), len(a)
    if math.comb(len(pooled), k) > most:
        return None
    seen = abs(a12(a, b) - 0.5)
    ways = hits = 0
    for chosen in itertools.combinations(range(len(pooled)), k):
        inside = set(chosen)
        first = [pooled[i] for i in chosen]
        second = [v for i, v in enumerate(pooled) if i not in inside]
        ways += 1
        hits += abs(a12(first, second) - 0.5) >= seen - 1e-12
    return hits / ways


def holm(ps):
    """Holm-corrected p-values, in the order given; None stays None."""
    known = sorted((p, i) for i, p in enumerate(ps) if p is not None)
    out, worst = [None] * len(ps), 0.0
    for rank, (p, i) in enumerate(known):
        worst = max(worst, min(1.0, p * (len(known) - rank)))
        out[i] = worst
    return out


def compare_runs(a, b):
    """Two arms, each a list of one metrics dict per run."""
    if min(len(a), len(b)) < 2:
        return {"note": "one run per arm: nothing to test"}
    rows = {}
    for m in MEASURES:
        x, y = [r[m] for r in a], [r[m] for r in b]
        rows[m] = {"median": [statistics.median(x), statistics.median(y)],
                   "a12": round(a12(x, y), 3), "p": exact_p(x, y)}
    return {"runs": [len(a), len(b)], "measures": rows}


def correct(comparisons):
    """Add Holm-corrected p-values over the tests of all comparisons together."""
    rows = [row for c in comparisons for row in c.get("measures", {}).values()]
    for row, p in zip(rows, holm([r["p"] for r in rows])):
        row["p_holm"] = p


def provoked_share(records):
    """Share of the taps saying anything about the app that found it clearly slow.

    In the noise-only arm, with and without C1's fault, this tells whether the
    fault reached the app at all. Reported, not tested.
    """
    said = [r["provocation"] for r in records if r.get("provocation") is not None]
    return (round(sum(p >= CognitiveStateModel.PROVOKING for p in said) / len(said), 3)
            if said else None)


def arm_metrics(records):
    ui = [r["ui_delay_ms"] for r in records if r.get("ui_delay_ms") is not None]
    stresses = [r["stress_s"] for r in records]
    return {
        "actions": len(records),
        "mean_stress": round(statistics.fmean(stresses), 3),
        "final_stress": round(stresses[-1], 3),
        "miss_rate": round(sum(not r["hit_flag"] for r in records) / len(records), 3),
        "mean_error_px": round(statistics.fmean(r["error_px"] for r in records), 1),
        "stalls": sum(_froze(r) for r in records),
        "faults": sum(len(r.get("faults", ())) for r in records),
        "rage_bursts": sum(1 for r in records if r.get("rage_taps", 0)),
        "rage_extra_taps": sum(r.get("rage_taps", 0) for r in records),
        "hesitations": sum(1 for r in records if r.get("hesitation_s", 0) > 0),
        "mean_ui_delay_ms": round(statistics.fmean(ui), 1) if ui else None,
        "provoked_share": provoked_share(records),
        "contended": sum(1 for r in records if r.get("contended")),
    }


def with_time_limits(events):
    """C1's log plus the moment each fault reached its time limit.

    The phone ends a CPU fault by itself after `ttl_sec`, and C1 logs that only if
    its state is asked for afterwards. A fault cleared or started again before its
    limit gets no entry here. Clearing another kind of fault changes nothing: C1
    does that while it applies a profile. C1 logs no limit with a RAM fault, so
    the end of one is not worked out.
    """
    cleared = {"ENVIRONMENT_FULL_RESET", "SYSTEM_RESET_NOMINAL"}
    ends = []
    for e in events:
        limit = (e.get("parameters") or {}).get("ttl_sec")
        if not limit:
            continue
        end = e["epoch_ms"] + int(float(limit) * 1000)
        if not any(e["epoch_ms"] < o.get("epoch_ms", 0) <= end
                   and (o["action"] in cleared or o.get("category") == e.get("category"))
                   for o in events):
            ends.append({"epoch_ms": end, "category": "SYSTEM",
                         "action": "STRESS_TTL_EXPIRED", "parameters": {"from_limit": limit}})
    return sorted(events + ends, key=lambda e: e.get("epoch_ms", 0))


def c1_events_during(events, start_ms, end_ms):
    """C1 log entries whose epoch falls inside one arm's run window."""
    return [e for e in events if start_ms <= e.get("epoch_ms", 0) <= end_ms]


# Reset/clear actions end a held perturbation.
_PROFILE_APPLY = "PROFILE_APPLIED"


def governing_profile(events, arm_start_ms):
    """The profile HELD while an arm ran, not events inside its window.

    C1's --exec wrapper applies a profile *before* the arm, holds it *during*
    (a continuous state that logs nothing), and resets *after*. So the arm runs
    in the quiet gap between apply and reset, and 'events inside the window' is
    empty by construction. The real correlation is: the last PROFILE_APPLIED
    at or before the arm started, provided no full reset landed between that
    apply and the arm start.
    """
    applied = [e for e in events
               if e.get("action") == _PROFILE_APPLY
               and e.get("epoch_ms", 0) <= arm_start_ms]
    if not applied:
        return None
    last = max(applied, key=lambda e: e["epoch_ms"])
    reset_between = any(e.get("action") in RESET_ACTIONS
                        and last["epoch_ms"] < e.get("epoch_ms", 0) <= arm_start_ms
                        for e in events)
    if reset_between:
        return None
    return {"profile_name": last.get("parameters", {}).get("profile_name"),
            "chaos_score": last.get("parameters", {}).get("chaos_score"),
            "applied_t_offset_s": round((last["epoch_ms"] - arm_start_ms) / 1000, 1)}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("session", help="session folder, e.g. results/exp-02/mon-3g")
    args = ap.parse_args()

    session = Path(args.session)
    manifest = json.loads((session / "manifest.json").read_text())

    # C1's log: prefer the copies inside the session folder (provenance), fall
    # back to the repo-root live file with a warning. C1's tool begins an empty
    # log at every start, so a session may hold several: perturbation_event_log*.json.
    logs = sorted(session.glob("perturbation_event_log*.json"))
    live = Path(__file__).resolve().parent.parent / "perturbation_event_log.json"
    if not logs and live.exists():
        logs = [live]
        print(f"[warn] using repo-root C1 log ({live}) — copy it into "
              f"the session folder for provenance")
    events = with_time_limits([e for log in logs for e in json.loads(log.read_text())])
    if not events:
        print("[warn] no C1 perturbation log found — arm comparison only")

    arms, series, runs = {}, {}, {}
    several = max(sum(a["arm"] == b["arm"] for b in manifest["arms"])
                  for a in manifest["arms"]) > 1
    for arm in manifest["arms"]:
        name = f"{arm['arm']} #{arm['run']}" if several else arm["arm"]
        records = load_arm(session / Path(arm["timeline"]).name)
        arms[name] = arm_metrics(records)
        runs.setdefault(arm["arm"], []).append(arms[name])
        arms[name]["fixed_stress"] = arm.get("fixed_stress")
        series[name] = [r["stress_s"] for r in records]

        start = arm.get("started_epoch_ms")
        if start is not None and events:
            end = start + int(arm.get("elapsed_s", 0) * 1000) + 1000
            during = c1_events_during(events, start, end)
            arms[name]["c1_governing_profile"] = governing_profile(events, start)
            arms[name]["c1_events_during_arm"] = [
                {"t_offset_s": round((e["epoch_ms"] - start) / 1000, 1),
                 "action": e["action"], "category": e["category"]}
                for e in during]
            arms[name]["c1_resets_during_arm"] = sum(
                e["action"] in RESET_ACTIONS for e in during)

    # The comparisons the pre-registration names.
    comparison = {}
    for other in ("noise-only", "static-stress"):
        if "full-adaptive" in runs and other in runs:
            comparison[f"full-adaptive vs {other}"] = compare_runs(
                runs["full-adaptive"], runs[other])
    correct(list(comparison.values()))
    if "full-adaptive" in arms and "noise-only" in arms:
        a, n = arms["full-adaptive"], arms["noise-only"]
        comparison["adaptive_vs_noise"] = {
            "stress_separation": round(a["mean_stress"] - n["mean_stress"], 3),
            "miss_rate_delta": round(a["miss_rate"] - n["miss_rate"], 3),
            "error_px_delta": round(a["mean_error_px"] - n["mean_error_px"], 1),
            "bursts_delta": a["rage_bursts"] - n["rage_bursts"],
        }

    out = {"experiment": "EXP-02 coupling ablation",
           "session": manifest.get("session"),
           "stressor": manifest.get("stressor"),
           "package": manifest.get("package"),
           "device": manifest.get("device"),
           "seed": manifest.get("seed"),
           "arms": arms,
           "comparison": comparison}
    (session / "analysis.json").write_text(json.dumps(out, indent=2))

    # --- figure: stress trajectories + behaviour counts --------------------
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    colours = {"noise-only": "#9aa0a6", "static-stress": "#e8a33d",
               "full-adaptive": "#0E7C86"}
    fig, (top, bottom) = plt.subplots(2, 1, figsize=(11, 8))
    for name, s in series.items():
        arm = name.split(" #")[0]
        first = name in (arm, f"{arm} #1")
        top.plot(range(len(s)), s, label=arm if first else None,
                 color=colours.get(arm), linewidth=2 if not several else 1.2,
                 alpha=1.0 if not several else 0.6)
    top.set_ylabel("stress $s$"); top.set_xlabel("action #")
    top.set_ylim(-0.02, 1.02); top.legend()
    top.set_title(f"EXP-02 {manifest.get('session')} — {manifest.get('stressor')}")

    names = list(runs)
    keys = ["miss_rate", "mean_stress"]
    for i, key in enumerate(keys):
        bottom.bar([x + i * 0.35 for x in range(len(names))],
                   [statistics.fmean(r[key] for r in runs[n]) for n in names], width=0.35,
                   label=key, color=["#0E7C86", "#e8a33d"][i])
    bottom.set_xticks([x + 0.17 for x in range(len(names))])
    bottom.set_xticklabels(names); bottom.legend()
    fig.tight_layout()
    fig.savefig(session / "analysis.png", dpi=130)

    print(json.dumps(out, indent=2))
    print(f"\nwrote {session}/analysis.json and {session}/analysis.png")


if __name__ == "__main__":
    main()
