"""False alarms at realistic bug rates (EXP-13).

A balanced test set (about half defective) hides false alarms: precision looks fine
because defects are common. In real apps defects are rare, so the false-alarm rate on
clean screens decides whether a tester trusts the oracle. This module turns:
  * scores on screens believed clean (e.g. unseen Rico apps), and
  * scores on known defects (the test set)
into a false-alarm rate with a 95% CI and precision at chosen bug rates.

Usage:
    python -m local_vision_oracle.false_alarms --clean <scores.json> --defects <test_scores.json> \
        --threshold 0.30075 --output report.json
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

PREVALENCES: Tuple[float, ...] = (0.52, 0.10, 0.05, 0.012)


def wilson_ci(k: int, n: int, z: float = 1.96) -> Tuple[float, float]:
    """95% Wilson score interval for a proportion k/n."""
    if n == 0:
        raise ValueError("n must be positive")
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def rate(scores: Sequence[float], threshold: float) -> Dict:
    """Share of scores at or above the threshold, with its Wilson CI."""
    k = sum(s >= threshold for s in scores)
    lo, hi = wilson_ci(k, len(scores))
    return {"k": k, "n": len(scores), "rate": k / len(scores), "ci95": [lo, hi]}


def precision_at(tpr: float, fpr: float, prevalence: float) -> Optional[float]:
    """Expected precision when a share ``prevalence`` of screens are defective."""
    tp, fp = prevalence * tpr, (1 - prevalence) * fpr
    return None if tp + fp == 0 else tp / (tp + fp)


def fpr_upper_from_contamination(flag_rate: float, defect_share: float, tpr: float) -> float:
    """False-alarm rate if a known share of the 'clean' pool is in fact defective.

    flag_rate = defect_share * tpr + (1 - defect_share) * fpr  =>  solve for fpr.
    With defect_share = 0 this returns the flag rate itself (the upper bound).
    """
    return max(0.0, (flag_rate - defect_share * tpr) / (1 - defect_share))


def sweep(clean: Sequence[float], defects: Sequence[float], thresholds: Iterable[float],
          prevalences: Sequence[float] = PREVALENCES) -> List[Dict]:
    rows = []
    for t in thresholds:
        f, r = rate(clean, t), rate(defects, t)
        rows.append({"threshold": round(t, 5), "false_alarm_rate": f["rate"], "false_alarm_ci95": f["ci95"],
                     "recall": r["rate"], "recall_ci95": r["ci95"],
                     "precision_at": {str(p): precision_at(r["rate"], f["rate"], p) for p in prevalences}})
    return rows


def lowest_threshold_for_precision(rows: List[Dict], prevalence: float, target: float) -> Optional[Dict]:
    """The highest-recall row whose precision at ``prevalence`` reaches ``target``."""
    ok = [r for r in rows if (r["precision_at"].get(str(prevalence)) or 0) >= target]
    return max(ok, key=lambda r: r["recall"]) if ok else None


def _scores(path: str, want_defect: Optional[bool]) -> List[float]:
    recs = json.loads(Path(path).read_text(encoding="utf-8"))["records"]
    if want_defect is not None:
        recs = [r for r in recs if bool(r["gold_has"]) == want_defect]
    return [float(r["p_defect"]) for r in recs]


def main(argv=None) -> Dict:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--clean", required=True, help="scores on screens believed clean")
    ap.add_argument("--defects", required=True, help="scores file whose gold_has=True records are known defects")
    ap.add_argument("--threshold", type=float, required=True, help="operating threshold chosen on validation")
    ap.add_argument("--assumed-defect-share", type=float, default=0.012,
                    help="share of the 'clean' pool that may be defective (OwlEye found about 1.2%% on Rico)")
    ap.add_argument("--output", required=True)
    a = ap.parse_args(argv)
    clean, defects = _scores(a.clean, None), _scores(a.defects, True)
    at = sweep(clean, defects, [a.threshold])[0]
    grid = sweep(clean, defects, [i / 100 for i in range(5, 100)])
    report = {
        "clean_file": a.clean, "defects_file": a.defects, "n_clean": len(clean), "n_defects": len(defects),
        "operating_point": at,
        "false_alarm_rate_if_pool_contaminated": fpr_upper_from_contamination(
            at["false_alarm_rate"], a.assumed_defect_share, at["recall"]),
        "assumed_defect_share": a.assumed_defect_share,
        "best_recall_with_precision_0.7": {str(p): lowest_threshold_for_precision(grid, p, 0.70) for p in PREVALENCES},
        "sweep": grid,
    }
    Path(a.output).write_text(json.dumps(report, indent=1), encoding="utf-8")
    return report


if __name__ == "__main__":
    r = main()
    op = r["operating_point"]
    print(f"clean screens {r['n_clean']}, flagged {op['false_alarm_rate']:.1%} "
          f"[{op['false_alarm_ci95'][0]:.1%}, {op['false_alarm_ci95'][1]:.1%}]; recall {op['recall']:.1%}")
    for p, v in op["precision_at"].items():
        print(f"  precision at {float(p):.1%} bug rate: {v:.1%}")
