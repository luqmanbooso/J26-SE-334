import json

import pytest

from local_vision_oracle.false_alarms import (fpr_upper_from_contamination, lowest_threshold_for_precision, main,
                                              precision_at, rate, sweep, wilson_ci)


def test_wilson_matches_known_value():
    lo, hi = wilson_ci(50, 100)
    assert lo == pytest.approx(0.4038, abs=1e-3) and hi == pytest.approx(0.5962, abs=1e-3)


def test_wilson_zero_successes_has_positive_upper_bound():
    lo, hi = wilson_ci(0, 200)
    assert lo == 0 and 0 < hi < 0.02


def test_wilson_rejects_empty():
    with pytest.raises(ValueError):
        wilson_ci(0, 0)


def test_rate_counts_at_or_above_threshold():
    assert rate([0.1, 0.3, 0.5], 0.3)["k"] == 2


def test_precision_at_matches_hand_calculation():
    # recall 0.9, false alarms 0.5: at 50% prevalence 0.45 / (0.45 + 0.25)
    assert precision_at(0.9, 0.5, 0.5) == pytest.approx(0.6429, abs=1e-4)
    assert precision_at(0.9, 0.5, 0.012) == pytest.approx(0.0214, abs=1e-3)
    assert precision_at(0.0, 0.0, 0.5) is None


def test_contamination_lowers_false_alarm_estimate_and_is_identity_at_zero():
    assert fpr_upper_from_contamination(0.3, 0.0, 0.9) == pytest.approx(0.3)
    assert fpr_upper_from_contamination(0.3, 0.012, 0.9) < 0.3
    assert fpr_upper_from_contamination(0.005, 0.05, 0.9) == 0.0


def test_sweep_and_threshold_pick():
    # at 0.15: 55% false alarms, recall 1.0 -> precision at 52% = 0.663 (misses 0.7)
    # at 0.5 :  5% false alarms, recall 0.8 -> precision at 52% = 0.945
    clean = [0.1] * 45 + [0.3] * 50 + [0.6] * 5
    defects = [0.9] * 80 + [0.2] * 20
    rows = sweep(clean, defects, [0.15, 0.5])
    assert rows[1]["false_alarm_rate"] == 0.05 and rows[1]["recall"] == 0.8
    assert rows[0]["precision_at"]["0.52"] == pytest.approx(0.663, abs=1e-3)
    pick = lowest_threshold_for_precision(rows, 0.52, 0.7)
    assert pick["threshold"] == 0.5
    assert lowest_threshold_for_precision(rows, 0.012, 0.99) is None


def test_main_writes_report(tmp_path):
    c = tmp_path / "c.json"
    d = tmp_path / "d.json"
    c.write_text(json.dumps({"records": [{"p_defect": 0.1, "gold_has": False}] * 9 + [{"p_defect": 0.9, "gold_has": False}]}))
    d.write_text(json.dumps({"records": [{"p_defect": 0.8, "gold_has": True}, {"p_defect": 0.1, "gold_has": False}]}))
    r = main(["--clean", str(c), "--defects", str(d), "--threshold", "0.5", "--output", str(tmp_path / "r.json")])
    assert r["n_clean"] == 10 and r["n_defects"] == 1 and r["operating_point"]["false_alarm_rate"] == 0.1


def test_bootstrap_auc_ci_on_single_class_set_does_not_crash():
    # A clean-only set (all screens known to be defect-free) has no AUC; scoring it used to raise IndexError.
    from local_vision_oracle.contract_benchmark import bootstrap_auc_ci, roc_auc

    scores, labels = [0.1, 0.4, 0.9], [False, False, False]
    assert roc_auc(scores, labels) is None
    assert bootstrap_auc_ci(scores, labels, n=50) == []
