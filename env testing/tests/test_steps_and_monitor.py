"""FR-C1-05 (named-step scheduling), FR-C1-07 (app monitor) and the scheduler context fix."""
import time

import pytest
from fastapi.testclient import TestClient

from attribution_engine import EnvironmentAttributionEngine
from orchestrator import PerturbationOrchestrator


@pytest.fixture
def orch(tmp_path):
    o = PerturbationOrchestrator(log_path=str(tmp_path / "events.json"), force_simulation=True)
    yield o
    o.stop_app_monitor()


PROFILE = {
    "name": "checkout under stress",
    "timeline": [
        {"offset_ms": 0, "step": "IMMEDIATE", "action": "dark_mode", "params": {"enabled": True}},
        {"offset_ms": 0, "step": "PRE_INPUT", "action": "font_scale", "params": {"scale": 1.3}},
        {"offset_ms": 0, "step": "MID_TRANSACTION", "action": "latency", "params": {"latency_ms": 2000}},
        {"offset_ms": 50, "step": "MID_TRANSACTION", "action": "packet_loss", "params": {"loss_pct": 20}},
        {"offset_ms": 0, "step": "CHECKOUT", "action": "no_such_action", "params": {}},
    ],
}


# ---------------------------------------------------------------- FR-C1-05
def test_arm_profile_waits_for_named_steps(orch):
    res = orch.arm_profile(PROFILE)
    assert set(res["armed_steps"]) == {"PRE_INPUT", "MID_TRANSACTION"}
    assert res["unknown_actions"] == ["no_such_action"]
    # IMMEDIATE ran now; step-bound actions did not
    assert orch.context.current_state.get("dark_mode") is True
    assert "font_scale" not in orch.context.current_state
    assert "latency_ms" not in orch.network.current_state


def test_trigger_step_fires_only_that_steps_hooks(orch):
    orch.arm_profile(PROFILE)
    out = orch.trigger_step("mid_transaction")
    assert [f["action"] for f in out["fired"]] == ["latency", "packet_loss"]
    assert all(f["status"] == "APPLIED" for f in out["fired"])
    assert orch.network.current_state["latency_ms"] == 2000
    assert orch.network.current_state["packet_loss_pct"] == 20
    assert "font_scale" not in orch.context.current_state
    assert out["elapsed_ms"] >= 50  # in-step offset honoured as a relative delay
    ev = orch.logger.events[-1]
    assert ev["action"] == "STEP_HOOK_FIRED" and ev["parameters"]["step"] == "MID_TRANSACTION"


def test_trigger_step_with_context_does_not_break_stressors(orch):
    # Stressor methods take no `_context`; passing one used to raise TypeError in every hook.
    orch.arm_profile(PROFILE)
    out = orch.trigger_step("PRE_INPUT", context={"screen": "Cart"})
    assert out["fired"][0]["status"] == "APPLIED"
    assert orch.context.current_state["font_scale"] == 1.3


def test_unarmed_step_fires_nothing(orch):
    assert orch.trigger_step("NEVER_ARMED")["fired"] == []


def test_reset_disarms(orch):
    orch.arm_profile(PROFILE)
    orch.reset_all()
    assert orch.scheduler.armed_steps() == {}


def test_rest_arm_then_trigger_uses_armed_profile():
    import server
    client = TestClient(server.app)
    client.post("/api/perturbation/reset")
    r = client.post("/api/scheduler/arm", json={"profile": {"name": "api", "timeline": [
        {"offset_ms": 0, "step": "LOGIN", "action": "orientation", "params": {"mode": "landscape"}}]}})
    assert r.status_code == 200 and "LOGIN" in r.json()["armed_steps"]
    assert "LOGIN" in client.get("/api/scheduler/armed").json()["armed_steps"]
    r = client.post("/api/scheduler/trigger_step", json={"step": "LOGIN"})
    body = r.json()
    assert body["source"] == "armed_profile"
    assert body["fired"][0]["action"] == "orientation"
    client.post("/api/perturbation/reset")


# ---------------------------------------------------------------- FR-C1-07
SEP = PerturbationOrchestrator._SEP


def _gfx(total, janky, hist):
    return (f"Total frames rendered: {total}\nJanky frames: {janky} ({100.0 * janky / max(1, total):.2f}%)\n"
            "HISTOGRAM: " + " ".join(f"{ms}ms={n}" for ms, n in hist.items()))


def _fake_device(orch, frames_seq=None, alive=True, logcat=""):
    """Fake device whose gfxinfo counters grow by the given cumulative snapshots."""
    orch.adb.is_simulated = False
    seq = list(frames_seq or [(100, 10, {16: 90, 48: 10})])
    calls = []

    def run_shell(cmd, *a, **k):
        calls.append(cmd)
        if SEP in cmd:  # combined windowed sample
            snap = seq.pop(0) if len(seq) > 1 else seq[0]
            gfx = _gfx(*snap) if alive else ""
            return f"{'4242' if alive else ''}\n{SEP}\n{gfx}\n{SEP}\n1798043821.184123456\n{SEP}\n{logcat}"
        if cmd.startswith("pidof"):
            return "4242" if alive else ""
        if cmd.startswith("dumpsys gfxinfo"):
            total, janky, hist = seq[0]
            return _gfx(total, janky, hist) + "\n95th percentile: 48ms"
        return ""
    orch.adb.run_shell = run_shell
    return calls


def test_window_uses_counter_and_histogram_deltas_without_reset(orch):
    calls = _fake_device(orch, [
        (100, 10, {16: 90, 48: 10}),
        (160, 40, {16: 120, 48: 10, 100: 30}),   # window: 60 frames, 30 janky, 30 of them at 100 ms
    ])
    first = orch.sample_app_telemetry("com.example", window=True)
    second = orch.sample_app_telemetry("com.example", window=True)
    assert first["frames_rendered"] == 0 and first["jank_pct"] is None      # baseline only
    assert second["frames_rendered"] == 60 and second["jank_pct"] == 50.0
    assert second["ui_delay_ms"] == 100.0 and second["p50_frame_ms"] == 16.0
    assert not any("reset" in c for c in calls)                              # counters untouched
    assert len(calls) == 2                                                   # one adb round trip each
    assert "logcat -d -t '1798043821.184'" in calls[1]


def test_window_with_too_few_frames_reports_none_not_4950(orch):
    _fake_device(orch, [(100, 10, {16: 100}), (101, 11, {16: 100, 4950: 1})])
    orch.sample_app_telemetry("com.example", window=True)
    s = orch.sample_app_telemetry("com.example", window=True)
    assert s["frames_rendered"] == 1 and s["ui_delay_ms"] is None and s["jank_pct"] is None


def test_window_new_logcat_errors_counted(orch):
    _fake_device(orch, logcat="12-23 E AndroidRuntime: FATAL EXCEPTION: main")
    orch.sample_app_telemetry("com.example", window=True)
    assert orch.sample_app_telemetry("com.example", window=True)["error_count"] == 1


def test_ui_delay_not_faked_from_adb_call_time(orch):
    orch.adb.is_simulated = False
    orch.adb.run_shell = lambda cmd, *a, **k: "4242" if cmd.startswith("pidof") else ""
    s = orch.sample_app_telemetry("com.example")
    assert s["ui_delay_ms"] is None and s["sample_cost_ms"] >= 0


def test_monitor_samples_into_timeline_and_flags_failures(orch, monkeypatch):
    monkeypatch.setattr(PerturbationOrchestrator, "MIN_MONITOR_INTERVAL_SEC", 0.05)
    _fake_device(orch, alive=False)
    orch.start_app_monitor("com.example", interval_sec=0.05)
    time.sleep(0.4)
    state = orch.stop_app_monitor()
    assert state["running"] is False and state["sample_count"] >= 2
    samples = [e for e in orch.logger.events if e["action"] == "APP_RESPONSE_SAMPLE"]
    assert samples and all(e["status"] == "FAILURE_SIGNAL" for e in samples)
    failures = orch.failures_from_monitor()
    assert failures and failures[0]["type"] == "CRASH_LMK"


def test_monitor_interval_is_clamped(orch):
    _fake_device(orch)
    st = orch.start_app_monitor("com.example", interval_sec=0.01)
    assert st["interval_sec"] == PerturbationOrchestrator.MIN_MONITOR_INTERVAL_SEC
    orch.stop_app_monitor()


def test_monitor_failure_attributed_to_active_stressor(orch, monkeypatch):
    monkeypatch.setattr(PerturbationOrchestrator, "MIN_MONITOR_INTERVAL_SEC", 0.05)
    orch.system.set_ram_pressure(95)          # injected while still simulated
    time.sleep(4)                              # move the injection outside the 3.5 s window
    _fake_device(orch, alive=False)
    orch.start_app_monitor("com.example", interval_sec=0.05)
    time.sleep(0.2)
    orch.stop_app_monitor()
    rep = orch.correlate_failures(orch.failures_from_monitor()[:1])
    a = rep["attributions"][0]
    assert a["primary_trigger"] == "LMK_MEMORY_PRESSURE"
    assert a["attribution_basis"] == "active_stressor"
    assert not any(f.startswith("APP_TELEMETRY") for f in a["compound_stress_factors"])


def test_app_telemetry_events_are_never_causes():
    now = int(time.time() * 1000)
    events = [{"epoch_ms": now - 100, "category": "APP_TELEMETRY", "action": "APP_RESPONSE_SAMPLE", "parameters": {}}]
    assert EnvironmentAttributionEngine._active_stressor_events(events, now) == []


def test_monitor_backs_off_when_sampling_is_slow(orch, monkeypatch):
    """FR-C1-08 guard: a sample costing 50 ms at a 0.05 s minimum interval must stretch the wait to ~0.45 s."""
    monkeypatch.setattr(PerturbationOrchestrator, "MIN_MONITOR_INTERVAL_SEC", 0.05)
    _fake_device(orch)
    fast = orch.adb.run_shell

    def slow(cmd, *a, **k):
        time.sleep(0.05)
        return fast(cmd, *a, **k)
    orch.adb.run_shell = slow
    orch.start_app_monitor("com.example", interval_sec=0.05)
    time.sleep(1.2)
    state = orch.stop_app_monitor()
    assert state["samples"][0]["next_wait_sec"] >= 0.4
    assert state["effective_interval_sec"] >= 0.45
    assert state["sample_count"] <= 3   # not 20+ as an unguarded 0.05 s loop would give


def test_first_wait_is_seeded_from_priming_sample_cost(orch, monkeypatch):
    """FR-C1-08 guard is proactive: a slow priming sample stretches the *first* wait too, so the
    first real sample cannot break the 10% duty cap (seen live on a loaded host: 16.6%)."""
    monkeypatch.setattr(PerturbationOrchestrator, "MIN_MONITOR_INTERVAL_SEC", 0.05)
    _fake_device(orch)
    fast = orch.adb.run_shell

    def slow(cmd, *a, **k):
        time.sleep(0.05)
        return fast(cmd, *a, **k)
    orch.adb.run_shell = slow
    t_start = time.time()
    orch.start_app_monitor("com.example", interval_sec=0.05)
    assert orch._monitor_cfg["prime_cost_ms"] >= 45
    time.sleep(0.3)   # an unseeded loop would have taken its first sample at ~0.05 s
    state = orch.stop_app_monitor()
    assert state["sample_count"] == 0, f"first sample after {time.time() - t_start:.2f}s broke the duty cap"


def test_locale_revert_reapplies_font_scale_clobbered_by_config_push(orch):
    """Android 16 race: a locale change can push a stale fontScale back into settings."""
    state = {"font": "1.3", "locale": "ar-EG", "clobber": True}

    def run_shell(cmd, *a, **k):
        if cmd.startswith("settings put system font_scale"):
            state["font"] = cmd.split()[-1]
        elif cmd == "settings get system font_scale":
            return state["font"]
        elif cmd.startswith("cmd locale set-device-locale"):
            state["locale"] = cmd.split()[-1]
            if state["clobber"]:          # the config push re-persists the old scale once
                state["font"], state["clobber"] = "1.3", False
        elif cmd == "cmd locale get-device-locale":
            return state["locale"]
        return ""
    ctx = orch.context
    ctx.adb.is_simulated = False
    ctx.adb.run_shell = run_shell
    ctx._original_device_locale = "en-US"
    ctx.revert()
    assert state["font"] == "1.0" and state["locale"] == "en-US"


def test_rest_monitor_routes_and_attribution(monkeypatch):
    import server
    monkeypatch.setattr(PerturbationOrchestrator, "MIN_MONITOR_INTERVAL_SEC", 0.05)
    client = TestClient(server.app)
    try:
        r = client.post("/api/telemetry/monitor/start", json={"package": "com.example", "interval_sec": 0.05})
        assert r.status_code == 200 and r.json()["running"] is True
        time.sleep(0.3)
        assert client.get("/api/telemetry/monitor?limit=5").json()["sample_count"] >= 1
        assert client.post("/api/telemetry/monitor/stop").json()["running"] is False
        # simulated samples are healthy: nothing to attribute
        body = client.post("/api/attribution/from_monitor").json()
        assert body["total_failures_analyzed"] == 0
    finally:
        server.orchestrator.stop_app_monitor()
