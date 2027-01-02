"""EXP-02's order of runs and its statistics."""
import json
import sys

import pytest

import analyze_exp02 as an
from bridge.checked_device import PhoneGone
from run_exp02 import (ARMS, DEFAULT_RUNS, SAME, battery_celsius, code_version,
                       device_name, pause_every, resumed, run_plan, schedule)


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


def _session(drops, back=True):
    """Run a two-run plan where the listed attempts lose the phone."""
    plan, tries, saves = schedule(ARMS, 2, 1), [], []
    manifest = {"arms": [], "interrupted": []}

    def one_arm(run, seed, name):
        tries.append((run, name))
        if len(tries) in drops:
            raise PhoneGone("adb shell input tap")
        return {"run": run, "arm": name}

    try:
        run_plan(plan, manifest, one_arm, lambda: back, lambda: saves.append(1))
        stopped = False
    except SystemExit:
        stopped = True
    return plan, manifest, tries, stopped


def test_an_arm_that_lost_the_phone_is_done_again_and_the_loss_is_written_down():
    plan, manifest, tries, stopped = _session(drops={2})
    assert not stopped and len(tries) == 7
    assert [(a["run"], a["arm"]) for a in manifest["arms"]] == [(r, n) for r, _, n in plan]
    assert [(i["run"], i["arm"]) for i in manifest["interrupted"]] == [tries[1]]


def test_a_session_stops_when_the_phone_stays_away_or_keeps_dropping():
    assert _session(drops={3}, back=False)[3]
    _, manifest, tries, stopped = _session(drops={2, 3, 4})
    assert stopped and len(tries) == 4 and len(manifest["arms"]) == 1


def test_a_stopped_session_goes_on_with_the_arms_still_missing():
    plan, manifest, _, _ = _session(drops={3}, back=False)
    asked = []
    run_plan(plan, manifest, lambda r, s, n: asked.append((r, n)) or {"run": r, "arm": n},
             lambda: True, lambda: None)
    assert asked == [(r, n) for r, _, n in plan[2:]] and len(manifest["arms"]) == 6


def test_a_session_is_not_resumed_with_other_settings():
    before = {k: 1 for k in SAME}
    assert resumed(dict(before), before) is before
    with pytest.raises(SystemExit, match="strength was 1, now 2"):
        resumed({**before, "strength": 2}, before)
    with pytest.raises(SystemExit, match="baseline was"):
        resumed({**before, "baseline": {"response_s": 0.9}}, before)
    with pytest.raises(SystemExit, match="complete"):
        resumed(before, {**before, "finished_utc": "x"})


class _Battery:
    """A phone that answers `dumpsys battery` and nothing else."""

    def __init__(self, text):
        self.device = self
        self.shell = lambda *args: text if args == ("dumpsys", "battery") else ""


def test_the_battery_temperature_is_read_in_degrees():
    assert battery_celsius(_Battery("  level: 80\n  temperature: 312\n")) == 31.2
    assert battery_celsius(_Battery("")) is None


def test_a_session_waits_between_runs_but_never_inside_one():
    plan, done, log = schedule(ARMS, 5, 1), {"arms": [], "interrupted": []}, []
    pause = pause_every(2, _Battery("temperature: 300"), ask=lambda _: log.append("pause"))
    run_plan(plan, done, lambda r, s, n: log.append(r) or {"run": r, "arm": n},
             lambda: True, lambda: None, pause)
    assert log == [1] * 3 + [2] * 3 + ["pause"] + [3] * 3 + [4] * 3 + ["pause"] + [5] * 3


def test_each_pause_names_another_file_for_c1s_log(capsys):
    pause = pause_every(2, _Battery(""), ask=lambda _: None)
    pause(2), pause(4)
    said = capsys.readouterr().out
    assert "perturbation_event_log_2.json" in said and "perturbation_event_log_4.json" in said


def test_a_resumed_session_does_not_wait_before_its_first_arm():
    plan = schedule(ARMS, 3, 1)
    done = {"arms": [{"run": r, "arm": n} for r, _, n in plan[:3]], "interrupted": []}
    waits = []
    run_plan(plan, done, lambda r, s, n: {"run": r, "arm": n}, lambda: True,
             lambda: None, waits.append)
    assert waits == [2]


def test_a_pause_nobody_can_answer_stops_the_session():
    def nobody(_):
        raise EOFError
    with pytest.raises(SystemExit, match="--resume"):
        pause_every(1, _Battery(""), ask=nobody)(1)


def test_the_commit_is_written_down():
    assert code_version().removesuffix("+changes").isalnum()


def test_a_fault_that_switched_itself_off_is_not_taken_for_one_still_on():
    applied = {"action": "PROFILE_APPLIED", "epoch_ms": 1000,
               "parameters": {"profile_name": "cpu"}}
    expired = {"action": "STRESS_TTL_EXPIRED", "epoch_ms": 5000}
    assert an.governing_profile([applied, expired], 4000)["profile_name"] == "cpu"
    assert an.governing_profile([applied, expired], 6000) is None


def test_the_end_of_a_fault_is_worked_out_when_c1_did_not_log_it():
    def fault(at): return {"action": "CPU_LOAD_INJECTED", "epoch_ms": at,
                           "category": "SYSTEM_CPU",
                           "parameters": {"target_cpu_pct": 92, "ttl_sec": 3600.0}}
    applied = {"action": "PROFILE_APPLIED", "epoch_ms": 1100,
               "parameters": {"profile_name": "cpu"}}
    # Applying a CPU-only profile also clears the kinds of fault it does not use.
    others = [{"action": a, "category": c, "epoch_ms": 1050, "parameters": {}} for a, c in
              (("RAM_PRESSURE_CLEARED", "SYSTEM_RAM"), ("INTERRUPTIONS_CLEARED", "INTERRUPTION"),
               ("NETWORK_RESET_NOMINAL", "NETWORK"))]
    log = an.with_time_limits([fault(1000), *others, applied])
    assert an.governing_profile(log, 3_600_000)["profile_name"] == "cpu"
    assert an.governing_profile(log, 3_602_000) is None
    # Started again, or reset, before the limit: only the last start can run out.
    again = an.with_time_limits([fault(1000), applied, fault(3_000_000)])
    assert [e["epoch_ms"] for e in again if e["action"] == "STRESS_TTL_EXPIRED"] == [6_600_000]
    reset = {"action": "ENVIRONMENT_FULL_RESET", "epoch_ms": 2000, "parameters": {}}
    assert an.with_time_limits([fault(1000), applied, reset]) == [fault(1000), applied, reset]
    cleared = {"action": "CPU_LOAD_CLEARED", "category": "SYSTEM_CPU", "epoch_ms": 2000}
    assert an.with_time_limits([fault(1000), cleared]) == [fault(1000), cleared]


def test_the_share_of_slow_taps_leaves_out_taps_that_say_nothing():
    assert an.provoked_share([{"provocation": p} for p in (0.0, 0.5, 0.4, None, 0.1)]) == 0.5
    assert an.provoked_share([{}]) is None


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


def test_the_default_number_of_runs_can_show_a_difference_and_five_could_not():
    def best(n):
        low, high = list(range(n)), list(range(n, 2 * n))
        rows = [{"measures": {m: {"p": an.exact_p(high, low)} for m in an.MEASURES}}
                for _ in range(2)]
        an.correct(rows)
        return rows[0]["measures"]["miss_rate"]["p_holm"]
    assert best(5) > 0.05 and best(DEFAULT_RUNS) < 0.01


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
            arms.append({"arm": arm, "run": run, "fixed_stress": level, "timeline": name,
                         "started_epoch_ms": 600 if run == 1 else 1000, "elapsed_s": 0.1})
    (tmp_path / "manifest.json").write_text(json.dumps({"session": "t", "arms": arms}))
    # Two logs, as when C1's tool was started again in a pause.
    for part, at in (("", 500), ("_2", 900)):
        (tmp_path / f"perturbation_event_log{part}.json").write_text(json.dumps([
            {"action": "PROFILE_APPLIED", "category": "ORCHESTRATOR", "epoch_ms": at,
             "parameters": {"profile_name": f"cpu{part}"}},
            {"action": "ENVIRONMENT_FULL_RESET", "category": "ORCHESTRATOR", "epoch_ms": at + 300}]))
    monkeypatch.setattr(sys, "argv", ["analyze_exp02.py", str(tmp_path)])
    an.main()
    out = json.loads((tmp_path / "analysis.json").read_text())
    held = {n: a["c1_governing_profile"]["profile_name"] for n, a in out["arms"].items()}
    assert all(v == ("cpu" if runs == 1 or n.endswith("#1") else "cpu_2") for n, v in held.items())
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
