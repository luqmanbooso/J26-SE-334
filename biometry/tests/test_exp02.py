"""EXP-02's order of runs and its statistics."""
import json
import sys

import pytest

import analyze_exp02 as an
from run_exp02 import ARMS, device_name, schedule


def test_every_run_has_every_arm_once_with_the_runs_own_seed():
    plan = schedule(ARMS, 5, 2026)
    assert len(plan) == 15
    for run in range(1, 6):
        block = [(s, a) for r, s, a in plan if r == run]
        assert {a for _, a in block} == set(ARMS) and {s for s, _ in block} == {2025 + run}


def test_the_order_varies_between_runs_and_can_be_repeated():
    plan = schedule(ARMS, 8, 1)
    orders = {tuple(a for r, _, a in plan if r == run) for run in range(1, 9)}
    assert len(orders) > 1 and plan == schedule(ARMS, 8, 1)


def test_results_name_the_phone_without_its_serial_number():
    class Bridge:
        device_id = "SERIAL123"

        class device:
            @staticmethod
            def shell(*args):
                return {"ro.product.model": "SM-X\n", "ro.build.version.release": "14\n"}[args[1]]

    assert device_name(Bridge) == "SM-X, Android 14"


def test_the_correction_counts_every_comparison():
    def one(p): return {"measures": {"m": {"p": p}}}
    both = [one(0.01), one(0.02), {"note": "one run per arm: nothing to test"}]
    an.correct(both)
    assert both[0]["measures"]["m"]["p_holm"] == pytest.approx(0.02)


def test_effect_size_and_exact_p():
    assert an.a12([4, 5, 6], [1, 2, 3]) == 1.0
    assert an.a12([1, 2], [1, 2]) == 0.5
    # Five runs against five, fully apart: 2 of the 252 ways to split them.
    assert an.exact_p([6, 7, 8, 9, 10], [1, 2, 3, 4, 5]) == pytest.approx(2 / 252)
    assert an.exact_p([1, 1, 1], [1, 1, 1]) == 1.0
    assert an.exact_p(list(range(30)), list(range(30))) is None


def test_exact_p_agrees_with_scipy():
    stats = pytest.importorskip("scipy.stats")
    a, b = [3.1, 4.2, 5.5, 6.1, 2.0], [1.0, 2.5, 3.0, 1.5, 4.0]
    expected = stats.mannwhitneyu(a, b, alternative="two-sided", method="exact").pvalue
    assert an.exact_p(a, b) == pytest.approx(expected)


def test_holm_correction():
    assert an.holm([0.01, 0.04, None, 0.03]) == pytest.approx([0.03, 0.06, None, 0.06])


def _record(stress, error, hit):
    return {"stress_s": stress, "hit_flag": hit, "error_px": error, "ui_delay_ms": 20.0,
            "responded": True, "signal": "smooth", "faults": [], "rage_taps": 0,
            "hesitation_s": 0, "contended": False}


@pytest.mark.parametrize("runs", [1, 3])
def test_a_session_is_analysed_by_run(tmp_path, monkeypatch, runs):
    arms = []
    for run in range(1, runs + 1):
        for arm, level in ARMS.items():
            name = f"{arm}_run{run}_timeline.json"
            error = 10 + run + (20 if arm == "full-adaptive" else 0)
            records = [_record(level or 0.8, error, i % 4 > 0) for i in range(8)]
            (tmp_path / name).write_text(json.dumps({"records": records}))
            arms.append({"arm": arm, "run": run, "fixed_stress": level, "timeline": name})
    (tmp_path / "manifest.json").write_text(json.dumps({"session": "t", "arms": arms}))
    (tmp_path / "perturbation_event_log.json").write_text("[]")
    monkeypatch.setattr(sys, "argv", ["analyze_exp02.py", str(tmp_path)])
    an.main()
    out = json.loads((tmp_path / "analysis.json").read_text())
    result = out["comparison"]["full-adaptive vs noise-only"]
    assert (tmp_path / "analysis.png").exists() and len(out["arms"]) == 3 * runs
    if runs == 1:
        assert "nothing to test" in result["note"]
    else:
        assert result["measures"]["mean_error_px"]["a12"] == 1.0
        assert result["measures"]["mean_error_px"]["p"] == pytest.approx(2 / 20)
        assert result["measures"]["miss_rate"]["p"] == 1.0
        # Two comparisons of six measures: twelve tests, not six.
        assert result["measures"]["mean_error_px"]["p_holm"] == 1.0
