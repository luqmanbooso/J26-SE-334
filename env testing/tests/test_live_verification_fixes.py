"""Regression tests for defects found by live verification on emulator-5554 (2026-12-23).

Each test pins one behaviour that was wrong on a real device:
CPU load silently expiring and missing its target, trim levels Android rejects,
RAM pressure that allocated nothing, missing locale support, and attribution
blaming stressors injected after the failure or missing ones still active.
"""
import time

import pytest

from attribution_engine import EnvironmentAttributionEngine
from core.adb_client import ADBClient
from core.event_logger import EventLogger
from core.profile_parser import ProfileParser
from orchestrator import PerturbationOrchestrator
from stressors.context_stressor import ContextStressor
from stressors.system_stressor import SystemStressor


@pytest.fixture
def sim():
    return ADBClient(force_simulation=True), EventLogger(output_path="test_event_log.json")


# ---------------------------------------------------------------- CPU
@pytest.mark.parametrize("cores,pct,full,frac", [
    (4, 85, 3, 0.4),   # was 2 workers (~50%) before the fix
    (4, 50, 2, 0.0),
    (4, 98, 3, 0.92),
    (8, 30, 2, 0.4),
    (4, 100, 4, 0.0),
])
def test_cpu_plan_meets_whole_device_target(cores, pct, full, frac):
    plan = SystemStressor.plan_cpu_workers(cores, pct)
    assert plan["full_workers"] == full
    assert plan["duty_fraction"] == pytest.approx(frac)
    assert (plan["full_workers"] + plan["duty_fraction"]) / cores == pytest.approx(pct / 100.0)


def test_cpu_state_clears_when_ttl_expires(sim):
    adb, logger = sim
    s = SystemStressor(adb, logger)
    s.set_cpu_load(80, duration_sec=0.05)
    assert s.get_state()["state"]["cpu_pct"] == 80
    time.sleep(0.1)
    state = s.get_state()
    assert "cpu_pct" not in state["state"]
    assert state["is_active"] is False
    assert any(e["action"] == "STRESS_TTL_EXPIRED" for e in logger.events)
    s.revert()


def test_cpu_default_ttl_is_long_not_60s(sim):
    adb, logger = sim
    s = SystemStressor(adb, logger)
    s.set_cpu_load(70)
    assert s.current_state["cpu_expires_at"] - time.time() > 3000
    s.revert()


def test_device_kill_commands_never_use_pkill_and_cannot_match_themselves():
    # toybox 0.8.12 `pkill -f` kills the calling shell even with no match, aborting the
    # rest of a one-off `adb shell` command; pgrep with a bracketed pattern is safe.
    import re as _re
    for cmd in (SystemStressor._KILL_CPU, SystemStressor._KILL_RAM):
        assert "pkill" not in cmd
        patterns = _re.findall(r"pgrep -f '([^']+)'", cmd)
        assert patterns
        for pat in patterns:
            assert pat.startswith("[") and not _re.search(pat, cmd), pat


# ---------------------------------------------------------------- RAM
@pytest.mark.parametrize("raw,expected", [
    ("TRIM_MEMORY_RUNNING_LOW", "RUNNING_LOW"),
    ("running_critical", "RUNNING_CRITICAL"),
    ("COMPLETE", "COMPLETE"),
    ("NOT_A_LEVEL", None),
    (None, None),
])
def test_trim_level_normalised_to_values_am_accepts(raw, expected):
    assert SystemStressor.normalize_trim_level(raw) == expected


def test_inject_memory_pressure_sends_bare_level(sim):
    adb, logger = sim
    s = SystemStressor(adb, logger)
    s.inject_memory_pressure("TRIM_MEMORY_RUNNING_LOW", "com.example")
    ev = logger.events[-1]
    assert ev["parameters"]["trim_level"] == "RUNNING_LOW"
    assert ev["status"] == "APPLIED"


def test_inject_memory_pressure_rejects_unknown_level(sim):
    adb, logger = sim
    SystemStressor(adb, logger).inject_memory_pressure("BOGUS")
    assert logger.events[-1]["status"] == "FAILED"


class _FakeLiveAdb:
    """Records shell commands and answers meminfo like a 3 GB device with 1.4 GB available."""
    is_simulated = False
    device_id = "emulator-5554"

    def __init__(self):
        self.cmds = []

    def run_shell(self, cmd):
        self.cmds.append(cmd)
        if "meminfo" in cmd:
            return "MemTotal:        3042740 kB\nMemAvailable:    1466984 kB"
        return ""

    def consume_latency_ms(self):
        return 0.0


def test_ram_pressure_allocates_real_memory_to_target():
    adb = _FakeLiveAdb()
    logger = EventLogger(output_path="test_event_log.json")
    s = SystemStressor(adb, logger)
    s.set_ram_pressure(70)
    # target available = 30% of 2971 MB = 891 MB -> allocate ~541 MB = 8 x 64 MB chunks
    holders = [c for c in adb.cmds if "heart_ram_holder.sh 64" in c]
    assert holders and holders[-1].count("heart_ram_holder.sh 64") == 8
    assert s.current_state["ram_held_mb"] == 512
    assert logger.events[-1]["parameters"]["allocated_mb"] == 512


def test_ram_pressure_respects_safety_floor():
    adb = _FakeLiveAdb()
    s = SystemStressor(adb, EventLogger(output_path="test_event_log.json"))
    s.set_ram_pressure(100)
    # 1432 MB available - 200 MB floor = 1232 MB -> 19 chunks, never all of it
    assert s.current_state["ram_held_mb"] == 19 * 64


def test_ram_pressure_zero_releases(sim):
    adb, logger = sim
    s = SystemStressor(adb, logger)
    s.set_ram_pressure(80)
    s.set_ram_pressure(0)
    assert "ram_pct" not in s.current_state
    assert logger.events[-1]["action"] == "RAM_PRESSURE_CLEARED"


# ---------------------------------------------------------------- Locale
def test_locale_simulated_and_reverted(sim):
    adb, logger = sim
    c = ContextStressor(adb, logger)
    assert c.set_locale("ar-EG") is True
    assert c.current_state["locale"] == "ar-EG"
    c.revert()
    assert "locale" not in c.current_state


def test_locale_rejects_invalid_tag(sim):
    adb, logger = sim
    assert ContextStressor(adb, logger).set_locale("not a locale!") is False
    assert logger.events[-1]["status"] == "FAILED"


def test_profile_locale_compiles_to_timeline():
    tl = ProfileParser.compile_timeline({"name": "rtl", "locale": "ar-EG", "localePackage": "com.example"})
    assert {"offset_ms": 0, "step": "PRE_INPUT", "action": "locale",
            "params": {"locale": "ar-EG", "package_name": "com.example"}} in tl


def test_profile_airplane_and_sms_interruptions_compile():
    tl = ProfileParser.compile_timeline({"name": "x", "interruptionType": "Airplane Mode Toggle, SMS"})
    actions = {e["action"] for e in tl}
    assert {"network_mode", "sms"} <= actions


def test_profile_reports_unapplied_fields(tmp_path):
    from orchestrator import PerturbationOrchestrator
    orch = PerturbationOrchestrator(log_path=str(tmp_path / "events.json"), force_simulation=True)
    orch.apply_profile({"name": "p", "interruptionFreq": 4, "mysteryKnob": 1})
    ev = [e for e in orch.logger.events if e["action"] == "PROFILE_APPLIED"][-1]
    assert ev["parameters"]["unapplied_fields"] == ["mysteryKnob", "interruptionFreq"]
    orch.reset_all()


# ---------------------------------------------------------------- Attribution
def _ev(t, cat, act, **params):
    return {"epoch_ms": t, "category": cat, "action": act, "parameters": params}


def test_stressor_injected_after_failure_is_not_in_causality_window():
    now = int(time.time() * 1000)
    events = [
        _ev(now - 1000, "CONTEXT_DISPLAY", "BRIGHTNESS_CHANGED", brightness=40),
        _ev(now + 2000, "NETWORK_LATENCY", "LATENCY_INJECTED", latency_ms=2400),
    ]
    a = EnvironmentAttributionEngine().correlate(
        [{"id": "F", "type": "TIMEOUT", "epoch_ms": now}], events, time_window_sec=3.5)["attributions"][0]
    # Before the fix abs() put the later latency event in the window and blamed it at 0.94.
    assert a["primary_trigger"] == EnvironmentAttributionEngine.UNCLASSIFIED
    assert "NETWORK_LATENCY:LATENCY_INJECTED" not in a["compound_stress_factors"]


@pytest.mark.parametrize("failure,expected_ms", [
    ({"epoch_ms": 1_700_000_000_123}, 1_700_000_000_123),
    ({"failure_timestamp": 1729851604.5}, 1729851604500),
    ({"timestamp": 1729851604}, 1729851604000),
])
def test_failure_time_fields_are_read(failure, expected_ms):
    assert EnvironmentAttributionEngine._failure_epoch_ms(failure) == expected_ms


def test_failure_timestamp_string_is_parsed():
    from datetime import datetime
    got = EnvironmentAttributionEngine._failure_epoch_ms({"timestamp": "2026-10-10 22:30:15"})
    assert got == int(datetime(2026, 10, 10, 22, 30, 15).timestamp() * 1000)


def test_active_stressor_found_despite_unrelated_nearby_event():
    now = int(time.time() * 1000)
    events = [
        _ev(now - 10_000, "NETWORK_LATENCY", "LATENCY_INJECTED", latency_ms=2400),
        _ev(now - 500, "CONTEXT_DISPLAY", "BRIGHTNESS_CHANGED", brightness=40),
    ]
    a = EnvironmentAttributionEngine().correlate(
        [{"id": "F", "type": "TIMEOUT", "epoch_ms": now}], events)["attributions"][0]
    assert a["primary_trigger"] == "LATENCY_INJECTED"
    assert a["attribution_basis"] == "active_stressor"
    assert a["confidence"] == pytest.approx(0.94 * 0.9, abs=0.01)


def test_cleared_stressor_is_not_active():
    now = int(time.time() * 1000)
    events = [
        _ev(now - 10_000, "NETWORK_LATENCY", "LATENCY_INJECTED", latency_ms=2400),
        _ev(now - 8_000, "NETWORK_LATENCY", "LATENCY_INJECTED", latency_ms=0),
        _ev(now - 500, "CONTEXT_DISPLAY", "BRIGHTNESS_CHANGED", brightness=40),
    ]
    a = EnvironmentAttributionEngine().correlate(
        [{"id": "F", "type": "TIMEOUT", "epoch_ms": now}], events)["attributions"][0]
    assert a["primary_trigger"] == EnvironmentAttributionEngine.UNCLASSIFIED


def test_reset_clears_active_stressors():
    now = int(time.time() * 1000)
    events = [
        _ev(now - 10_000, "NETWORK_LATENCY", "LATENCY_INJECTED", latency_ms=2400),
        _ev(now - 9_000, "SYSTEM", "ENVIRONMENT_FULL_RESET"),
        _ev(now - 500, "CONTEXT_DISPLAY", "BRIGHTNESS_CHANGED", brightness=40),
    ]
    assert EnvironmentAttributionEngine._active_stressor_events(events, now) == [events[2]]


class _SwappingFakeAdb(_FakeLiveAdb):
    """Each 64 MB holder only lowers MemAvailable by 32 MB: the kernel swaps other pages out."""

    def __init__(self):
        super().__init__()
        self.avail_kb = 1466984

    def run_shell(self, cmd):
        self.cmds.append(cmd)
        if "meminfo" in cmd:
            return f"MemTotal:        3042740 kB\nMemAvailable:    {self.avail_kb} kB"
        n = cmd.count("heart_ram_holder.sh 64")
        self.avail_kb -= n * 32 * 1024
        return ""


def test_ram_pressure_tops_up_until_target_reached(monkeypatch, tmp_path):
    monkeypatch.setattr(SystemStressor, "RAM_TOPUP_SETTLE_SEC", 0.01)
    adb = _SwappingFakeAdb()
    s = SystemStressor(adb, EventLogger(output_path=str(tmp_path / "e.json")))
    s.set_ram_pressure(70)
    deadline = time.time() + 3
    while "ram_used_pct_reached" not in s.current_state and time.time() < deadline:
        time.sleep(0.02)
    # one-shot sizing would stop at 8 chunks (~56% used); the loop keeps going toward 70%
    assert s.current_state["ram_held_mb"] > 8 * 64
    assert s.current_state["ram_used_pct_reached"] >= 67.0


def test_ram_topup_stops_after_clear(monkeypatch, tmp_path):
    monkeypatch.setattr(SystemStressor, "RAM_TOPUP_SETTLE_SEC", 0.2)
    adb = _SwappingFakeAdb()
    s = SystemStressor(adb, EventLogger(output_path=str(tmp_path / "e.json")))
    s.set_ram_pressure(70)
    s.revert_ram()
    launched = sum(c.count("heart_ram_holder.sh 64") for c in adb.cmds)
    time.sleep(0.6)
    assert sum(c.count("heart_ram_holder.sh 64") for c in adb.cmds) == launched


def test_ending_a_call_does_not_press_the_end_key(tmp_path):
    """Found in a live run: with the call already cancelled, that key turned the screen off."""
    orch = PerturbationOrchestrator(log_path=str(tmp_path / "log.json"), force_simulation=True)
    sent = []
    orch.adb.run_shell = lambda cmd, *a, **k: sent.append(cmd) or ""
    orch.interruption.trigger_incoming_call()
    orch.interruption.dismiss_call()
    assert not [c for c in sent if "keyevent 6" in c or "ENDCALL" in c]


def test_memory_pressure_of_a_profile_is_aimed_at_the_app_in_front(tmp_path):
    orch = PerturbationOrchestrator(log_path=str(tmp_path / "log.json"), force_simulation=True)
    orch.interruption._foreground_package = lambda: "com.app.under.test"
    orch.apply_profile({"name": "p", "ramStress": 70})
    [event] = [e for e in orch.logger.events if e["category"] == "SYSTEM_RAM" and e["parameters"].get("trim_level")]
    assert event["parameters"]["target_package"] == "com.app.under.test"


@pytest.mark.parametrize("line", ["    mResumedActivity: ActivityRecord{2504ea1 u0 com.app/.Main t628}",      # Android 11
                                  "    topResumedActivity=ActivityRecord{83 u0 com.app/.Main t9}"])
def test_the_app_in_front_is_found_on_old_and_new_android(line):
    from stressors.interruption_stressor import InterruptionStressor
    stressor = InterruptionStressor.__new__(InterruptionStressor)
    stressor.adb = type("Adb", (), {"is_simulated": False, "run_shell": lambda self, cmd: line if all(
        n in cmd for n in ("mResumedActivity", "topResumedActivity")) else ""})()
    assert stressor._foreground_package() == "com.app"
