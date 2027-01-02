"""interruptionFreq: the repeating interruption schedule, its profile wiring, and per-stressor attribution clears."""
import time

import pytest
from fastapi.testclient import TestClient

from attribution_engine import EnvironmentAttributionEngine
from core.profile_parser import ProfileParser, ProfileValidationError
from orchestrator import PerturbationOrchestrator
from stressors.interruption_stressor import InterruptionStressor


@pytest.fixture
def fast(monkeypatch):
    """Lets a test run a schedule at sub-second gaps."""
    monkeypatch.setattr(InterruptionStressor, "SCHEDULE_MIN_GAP_SEC", 0.01)
    monkeypatch.setattr(InterruptionStressor, "SCHEDULE_MAX_PER_MINUTE", 6000)


@pytest.fixture
def orch(tmp_path):
    o = PerturbationOrchestrator(log_path=str(tmp_path / "events.json"), force_simulation=True)
    yield o
    o.interruption.stop_interruption_schedule()


def _actions(o, name):
    return [e for e in o.logger.events if e["action"] == name]


@pytest.mark.parametrize("itype,kinds", [
    ("Incoming Call", ["call"]),
    ("Incoming Call, Low Battery", ["call", "battery"]),
    ("Low Battery, Incoming Call", ["battery", "call"]),
    ("LMK Memory Pressure", ["trim"]),
    ("Low Memory Kill (LMK)", ["trim"]),
    ("SMS/Notification", ["sms"]),
    ("Airplane Mode Toggle", ["airplane"]),
    ("App Switch / Background", ["background"]),
    ("None", []),
    ("", []),
])
def test_schedule_kinds_from_interruption_type(itype, kinds):
    assert InterruptionStressor.schedule_kinds(itype) == kinds


def test_schedule_fires_full_calls_repeatedly_then_stops(orch, fast):
    st = orch.interruption.start_interruption_schedule("call", per_minute=600, first_delay_sec=0)
    assert st["running"] and st["mean_gap_sec"] == 0.1
    time.sleep(0.6)
    st = orch.interruption.stop_interruption_schedule()
    assert not st["running"] and st["fired"] >= 3
    ring, ended = _actions(orch, "INCOMING_CALL_RINGING"), _actions(orch, "CALL_TERMINATED")
    assert len(ring) == len(ended) >= 3          # every call was hung up, including the last
    assert orch.interruption.active_call_number is None
    assert orch.logger.events[-1]["action"] == "INTERRUPTION_SCHEDULE_CLEARED"
    n = st["fired"]
    time.sleep(0.3)
    assert orch.interruption.get_interruption_schedule()["fired"] == n   # really stopped


def test_schedule_rotates_kinds(orch, fast):
    orch.interruption.start_interruption_schedule(["sms", "battery"], per_minute=1200, first_delay_sec=0)
    time.sleep(0.5)
    orch.interruption.stop_interruption_schedule()
    kinds = [e["parameters"]["kind"] for e in _actions(orch, "SCHEDULED_INTERRUPTION_FIRED")]
    assert kinds[:4] == ["sms", "battery", "sms", "battery"]
    assert _actions(orch, "SMS_NOTIFICATION_BANNER")
    levels = [e["parameters"]["level"] for e in _actions(orch, "BATTERY_PRESSURE")]
    assert levels[:2] == [20, 4]                 # each dip crosses the low-battery threshold


def test_poisson_schedule_is_reproducible_with_seed(fast, tmp_path):
    gaps = []
    for run in range(2):
        o = PerturbationOrchestrator(log_path=str(tmp_path / f"e{run}.json"), force_simulation=True)
        o.interruption.start_interruption_schedule("sms", per_minute=1200, pattern="poisson", seed=7, first_delay_sec=0)
        time.sleep(0.4)
        o.interruption.stop_interruption_schedule()
        gaps.append([e["parameters"]["next_gap_sec"] for e in _actions(o, "SCHEDULED_INTERRUPTION_FIRED")][:3])
    assert len(gaps[0]) == 3 and gaps[0] == gaps[1]
    assert len(set(gaps[0])) > 1                 # not evenly spaced


def test_schedule_caps_rate_and_rejects_bad_input(orch):
    st = orch.interruption.start_interruption_schedule("call", per_minute=500)
    assert st["per_minute"] == 30 and st["mean_gap_sec"] == 2.0
    orch.interruption.stop_interruption_schedule()
    for bad in ({"kinds": "teleport"}, {"kinds": "call", "per_minute": 0}, {"kinds": "call", "pattern": "burst"}):
        st = orch.interruption.start_interruption_schedule(**bad)
        assert not st["running"]
        assert orch.logger.events[-1]["status"] == "FAILED"


def test_schedule_duration_expires(orch, fast):
    orch.interruption.start_interruption_schedule("sms", per_minute=600, duration_sec=0.25, first_delay_sec=0)
    time.sleep(0.6)
    assert not orch.interruption.get_interruption_schedule()["running"]
    assert _actions(orch, "INTERRUPTION_SCHEDULE_EXPIRED")


def test_airplane_pulse_restores_previous_mode(orch, monkeypatch):
    orch.network.set_mode("data_only")
    modes = []
    real = orch.network.set_mode
    monkeypatch.setattr(orch.network, "set_mode", lambda m: (modes.append(m), real(m)))
    orch._pulse_airplane(0.01)
    assert modes == ["offline", "data_only"]


def test_reset_stops_schedule(orch):
    orch.interruption.start_interruption_schedule("call", per_minute=10)
    orch.reset_all()
    assert not orch.interruption.get_interruption_schedule()["running"]


# ---------------------------------------------------------------- profiles
def test_profile_interruption_freq_starts_schedule(orch):
    orch.apply_profile({"name": "calls", "interruptionType": "Incoming Call, Low Battery", "interruptionFreq": 5})
    st = orch.interruption.get_interruption_schedule()
    assert st["running"] and st["kinds"] == ["call", "battery"] and st["per_minute"] == 5
    ev = _actions(orch, "PROFILE_APPLIED")[-1]["parameters"]
    assert "unapplied_fields" not in ev
    assert not _actions(orch, "INCOMING_CALL_RINGING")   # the schedule replaces the one-shot call


def test_profile_freq_without_type_is_reported_unapplied(orch):
    orch.apply_profile({"name": "p", "interruptionType": "None", "interruptionFreq": 3})
    assert not orch.interruption.get_interruption_schedule().get("running")
    assert _actions(orch, "PROFILE_APPLIED")[-1]["parameters"]["unapplied_fields"] == ["interruptionFreq"]


def test_bundled_profiles_now_apply_every_field(orch):
    import os
    for name in ("aggressive_multitasking_backgrounding", "compound_multi_factor_chaos", "thermal_throttling_battery_drain"):
        orch.load_profile_file(os.path.join(orch.profiles_dir, f"{name}.yaml"))
        assert "unapplied_fields" not in _actions(orch, "PROFILE_APPLIED")[-1]["parameters"], name
        assert orch.interruption.get_interruption_schedule()["running"], name
        orch.reset_all()


def test_timeline_compiles_schedule_instead_of_one_shot():
    tl = ProfileParser.compile_timeline({"name": "t", "interruptionType": "Incoming Call", "interruptionFreq": 4})
    acts = [e["action"] for e in tl]
    assert "interruption_schedule" in acts and "call" not in acts
    entry = next(e for e in tl if e["action"] == "interruption_schedule")
    assert entry["params"] == {"kinds": ["call"], "per_minute": 4}
    assert "call" in [e["action"] for e in ProfileParser.compile_timeline({"name": "t", "interruptionType": "Incoming Call"})]


def test_interruption_freq_range_validated():
    with pytest.raises(ProfileValidationError):
        ProfileParser.validate_schema({"interruptionFreq": 31})
    with pytest.raises(ProfileValidationError):
        ProfileParser.validate_schema({"interruptionFreq": -1})


# ---------------------------------------------------------------- attribution
def _ev(t, cat, act, **params):
    return {"epoch_ms": t, "category": cat, "action": act, "parameters": params}


def test_clearing_cpu_keeps_ram_active():
    active = EnvironmentAttributionEngine._active_stressor_events([
        _ev(1000, "SYSTEM_RAM", "LMK_MEMORY_PRESSURE", ram_pct=85),
        _ev(2000, "SYSTEM_CPU", "CPU_LOAD_INJECTED", target_cpu_pct=80),
        _ev(3000, "SYSTEM_CPU", "CPU_LOAD_CLEARED", target_cpu_pct=0),
    ], 10_000)
    assert [e["category"] for e in active] == ["SYSTEM_RAM"]


def test_ttl_expiry_only_ends_that_stressor():
    active = EnvironmentAttributionEngine._active_stressor_events([
        _ev(1000, "SYSTEM_RAM", "LMK_MEMORY_PRESSURE", ram_pct=85),
        _ev(2000, "SYSTEM_CPU", "CPU_LOAD_INJECTED", target_cpu_pct=80),
        _ev(3000, "SYSTEM", "STRESS_TTL_EXPIRED", expired="cpu"),
    ], 10_000)
    assert [e["category"] for e in active] == ["SYSTEM_RAM"]


def test_family_wide_reset_still_clears_family():
    active = EnvironmentAttributionEngine._active_stressor_events([
        _ev(1000, "SYSTEM_RAM", "LMK_MEMORY_PRESSURE", ram_pct=85),
        _ev(2000, "SYSTEM_CPU", "CPU_LOAD_INJECTED", target_cpu_pct=80),
        _ev(3000, "SYSTEM_HARDWARE", "SYSTEM_RESET_NOMINAL"),
    ], 10_000)
    assert active == []


def test_ended_call_does_not_end_the_schedule():
    active = EnvironmentAttributionEngine._active_stressor_events([
        _ev(1000, "INTERRUPTION_SCHEDULE", "INTERRUPTION_SCHEDULE_STARTED", kinds=["call"]),
        _ev(2000, "INTERRUPTION_CALL", "INCOMING_CALL_RINGING"),
        _ev(4000, "INTERRUPTION_CALL", "CALL_TERMINATED"),
    ], 10_000)
    assert [e["category"] for e in active] == ["INTERRUPTION_SCHEDULE"]
    active = EnvironmentAttributionEngine._active_stressor_events([
        _ev(1000, "INTERRUPTION_SCHEDULE", "INTERRUPTION_SCHEDULE_STARTED", kinds=["call"]),
        _ev(5000, "INTERRUPTION_SCHEDULE", "INTERRUPTION_SCHEDULE_CLEARED", fired=2),
    ], 10_000)
    assert active == []


def test_state_loss_attributed_to_running_schedule(orch):
    orch.interruption.start_interruption_schedule("call", per_minute=1)   # first call after 1 s
    time.sleep(5)                                                       # move out of the 3.5 s window
    rep = orch.correlate_failures([{"id": "F", "type": "STATE_LOSS", "epoch_ms": int(time.time() * 1000)}])
    a = rep["attributions"][0]
    assert "INTERRUPTION" in a["primary_trigger"] or "INCOMING_CALL" in a["primary_trigger"]
    assert a["attribution_basis"] in ("active_stressor", "causality_window")


# ---------------------------------------------------------------- REST
def test_rest_schedule_routes():
    import server
    client = TestClient(server.app)
    try:
        r = client.post("/api/stressor/interruption/schedule",
                        json={"interruption_type": "SMS/Notification", "per_minute": 6, "pattern": "poisson", "seed": 3})
        assert r.status_code == 200 and r.json()["status"] == "SCHEDULED" and r.json()["kinds"] == ["sms"]
        assert client.get("/api/stressor/interruption/schedule").json()["running"] is True
        assert client.post("/api/stressor/interruption/schedule/stop").json()["running"] is False
        assert client.post("/api/stressor/interruption/schedule", json={"kinds": ["teleport"]}).status_code == 422
    finally:
        server.orchestrator.interruption.stop_interruption_schedule()


def test_configuration_changes_are_made_and_undone(orch, monkeypatch):
    import orchestrator
    monkeypatch.setattr(orchestrator.time, "sleep", lambda s: None)
    kinds = InterruptionStressor.schedule_kinds("Rotation, Dark Mode, Font Size")
    assert kinds == ["rotate", "dark", "font"]
    for kind in kinds:
        orch.interruption._pulse(kind, 1.0, None)
    made = [(e["action"], *e["parameters"].values()) for e in orch.logger.events]
    assert [m[0] for m in made] == ["ORIENTATION_CHANGED"] * 2 + ["DARK_MODE_TOGGLED"] * 2 + ["FONT_SCALE_CHANGED"] * 2
    # Undone, so nothing is still in effect once the causality window has passed.
    assert orch.event_ids_in_effect(int(orch.logger.events[-1]["epoch_ms"]) + 60_000) == []
