"""Regressions for defects found in the 27 Dec 2026 audit of C1.

Each test states what the code used to do. Most of them made C1 report something it had not
measured, blame the wrong stressor, or drop part of a profile without saying so.
"""
import json
import threading
import time
from pathlib import Path

import pytest

from attribution_engine import EnvironmentAttributionEngine
from core import contracts
from core.apk_parser import parse_apk_metadata
from core.benchmark_catalog import paired_t_test
from core.chaos_proxy import LocalChaosProxy
from core.failure_reader import parse_failures, to_attribution_input
from core.profile_parser import ProfileParser, ProfileValidationError
from core.scheduler import PerturbationScheduler
from orchestrator import PerturbationOrchestrator

T = 1_800_000_000_000
UNCLASSIFIED = EnvironmentAttributionEngine.UNCLASSIFIED


@pytest.fixture
def orch(tmp_path):
    o = PerturbationOrchestrator(log_path=str(tmp_path / "events.json"), force_simulation=True)
    yield o
    o.reset_all()


@pytest.fixture
def emulator(orch):
    """An orchestrator that believes it drives an emulator; commands are recorded, not sent."""
    sent = []
    orch.adb.is_simulated, orch.adb.device_id = False, "emulator-5554"
    orch.adb.run_shell = lambda cmd, timeout=None: (sent.append(cmd), "")[1]
    orch.adb.run_emulator_cmd = lambda cmd: (sent.append("emu " + cmd), "OK")[1]
    orch.adb.run_cmd = lambda cmd, timeout=12: ""
    orch.sent = sent
    yield orch
    orch.adb.is_simulated = True


def _e(t, cat, act, **params):
    return {"epoch_ms": t, "category": cat, "action": act, "parameters": params, "status": "APPLIED"}


def _blame(events, ftype, t=T):
    return EnvironmentAttributionEngine("missing.json").correlate(
        [{"id": "F", "type": ftype, "epoch_ms": t}], events)["attributions"][0]


# ------------------------------------------------------------------ attribution
def test_empty_session_is_not_blamed_on_a_previous_session(tmp_path):
    """`events or load_file()` read the last run's log when this run had injected nothing."""
    log = tmp_path / "old.json"
    log.write_text(json.dumps([_e(T - 1000, "NETWORK_LATENCY", "LATENCY_INJECTED", latency_ms=900)]))
    eng = EnvironmentAttributionEngine(str(log))
    failure = [{"id": "F", "type": "TIMEOUT", "epoch_ms": T}]
    a = eng.correlate(failure, [])["attributions"][0]
    assert a["primary_trigger"] == UNCLASSIFIED and a["attribution_basis"] == "none"
    assert eng.correlate(failure)["attributions"][0]["primary_trigger"] == "LATENCY_INJECTED"   # explicit file mode


@pytest.mark.parametrize("cat,act,on,off,ftype", [
    ("CONTEXT_ORIENTATION", "ORIENTATION_CHANGED", {"mode": "landscape"}, {"mode": "portrait"}, "VISUAL_BUG"),
    ("CONTEXT_DISPLAY", "FONT_SCALE_CHANGED", {"font_scale": 1.3}, {"font_scale": 1.0}, "VISUAL_BUG"),
    ("NETWORK_THROTTLE", "BANDWIDTH_PROFILE_SET", {"profile": "edge"}, {"profile": "full"}, "TIMEOUT"),
    ("SYSTEM_THERMAL", "THERMAL_THROTTLE_PROFILE", {"state": "Critical"}, {"state": "Normal"}, "ANR"),
])
def test_stressor_set_back_to_nominal_is_no_longer_active(cat, act, on, off, ftype):
    assert _blame([_e(T - 60_000, cat, act, **on)], ftype)["primary_trigger"] == act
    after = _blame([_e(T - 60_000, cat, act, **on), _e(T - 30_000, cat, act, **off)], ftype)
    assert after["primary_trigger"] == UNCLASSIFIED


def test_rotating_back_can_still_cause_a_crash_at_that_moment():
    events = [_e(T - 60_000, "CONTEXT_ORIENTATION", "ORIENTATION_CHANGED", mode="landscape"),
              _e(T - 500, "CONTEXT_ORIENTATION", "ORIENTATION_CHANGED", mode="portrait")]
    assert _blame(events, "STATE_LOSS")["attribution_basis"] == "causality_window"


def test_one_off_event_is_not_active_forever():
    # (An SMS banner served here until engine v3, which no longer blames one for a state failure.)
    trim = [_e(T - 600_000, "SYSTEM_RAM", "LMK_TRIM_BROADCAST", level="COMPLETE")]
    assert _blame(trim, "NULLPOINTER")["primary_trigger"] == UNCLASSIFIED
    assert _blame(trim, "NULLPOINTER", T - 599_000)["primary_trigger"] == "LMK_TRIM_BROADCAST"
    resumed = [_e(T - 60_000, "INTERRUPTION_LIFECYCLE", "APP_BACKGROUNDED"),
               _e(T - 50_000, "INTERRUPTION_LIFECYCLE", "APP_RESUMED")]
    assert _blame(resumed, "STATE_LOSS")["primary_trigger"] == UNCLASSIFIED


def test_failure_before_the_session_is_never_counted_as_attributed():
    """A match by type alone used to keep the full 0.94 confidence."""
    rep = EnvironmentAttributionEngine("missing.json").correlate(
        [{"id": "F", "type": "TIMEOUT", "epoch_ms": T - 3_600_000}],
        [_e(T, "NETWORK_LATENCY", "LATENCY_INJECTED", latency_ms=1200)])
    assert rep["attributions"][0]["attribution_basis"] == "session_fallback"
    assert rep["attributions"][0]["confidence"] < 0.5 and rep["attributed_failures_count"] == 0


# ------------------------------------------------------------------ network state
def test_full_bandwidth_keeps_injected_latency(emulator):
    """'4G' sent `network delay none` and re-enabled Wi-Fi while C1 still reported 1250 ms."""
    emulator.network.inject_latency(1250)
    emulator.sent.clear()
    emulator.network.set_bandwidth_profile("lte")
    assert "emu network delay none" not in emulator.sent
    assert any("svc wifi disable" in c for c in emulator.sent)


@pytest.mark.parametrize("change", [
    lambda n: n.inject_latency(0), lambda n: (n.set_mode("offline"), n.set_mode("normal"))])
def test_wifi_stays_off_while_bandwidth_is_throttled(emulator, change):
    emulator.network.set_bandwidth_profile("edge")
    emulator.sent.clear()
    change(emulator.network)
    assert not any("svc wifi enable" in c for c in emulator.sent)
    emulator.network.revert()
    assert any("svc wifi enable" in c for c in emulator.sent)


def test_network_is_active_reflects_every_fault(orch):
    for apply in (lambda: orch.network.inject_latency(500), lambda: orch.network.inject_packet_loss(5),
                  lambda: orch.network.simulate_dns_failure(True), lambda: orch.network.set_bandwidth_profile("edge")):
        apply()
        assert orch.network.get_state()["is_active"]
        orch.network.revert()
        assert not orch.network.get_state()["is_active"]


@pytest.mark.parametrize("reply,status", [("OK", "APPLIED"), ("", "FAILED"), ("KO: bad speed", "FAILED")])
def test_refused_console_command_is_logged_as_failed(emulator, reply, status):
    """The emulator was gone, the console refused the command, and the log still said APPLIED."""
    emulator.adb.run_emulator_cmd = lambda cmd: reply
    emulator.network.set_bandwidth_profile("edge")
    emulator.network.inject_latency(900)
    assert [e["status"] for e in emulator.logger.events[-2:]] == [status, status]


# ------------------------------------------------------------------ profiles
@pytest.mark.parametrize("label,expected", [
    ("3G Slow", ("bandwidth", {"profile": "hsdpa"})), ("LTE", ("bandwidth", {"profile": "lte"})),
    ("Edge Handover", ("bandwidth", {"profile": "edge"})), ("2G / EDGE", ("bandwidth", {"profile": "edge"})),
    ("Cellular Dead Zone", ("network_mode", {"mode": "offline"})), ("Nominal", None)])
def test_network_labels(label, expected):
    assert ProfileParser.resolve_network_profile(label) == expected
    assert ProfileParser.is_known_network_profile(label)


def test_every_bundled_profile_applies_its_network(orch):
    """The 3G and LTE templates named a network that neither code path recognised."""
    for t in orch.list_templates():
        label = t["profile"]["networkProfile"]
        assert ProfileParser.is_known_network_profile(label), t["filename"]
        if ProfileParser.resolve_network_profile(label) is None:
            continue                    # the normal network, asked for by name: nothing to inject
        actions = {e["action"] for e in ProfileParser.compile_timeline(t["profile"])}
        assert actions & {"bandwidth", "network_mode"}, t["filename"]


def test_unknown_network_label_is_reported(orch):
    orch.apply_profile({"name": "x", "networkProfile": "carrier pigeon"})
    assert orch.logger.events[-1]["parameters"]["unapplied_fields"] == ["networkProfile"]


def test_seed_makes_packet_loss_repeatable(orch):
    def run(seed):
        p = LocalChaosProxy()
        p.configure(loss_pct=30, seed=seed)
        return [p._should_drop(30) for _ in range(200)]
    assert run(7) == run(7) != run(8)
    assert 30 <= sum(run(7)) <= 90
    orch.apply_profile({"name": "x", "packetLoss": 10, "seed": 99})
    loss = next(e for e in orch.logger.events if e["action"] == "PACKET_LOSS_SIMULATED")
    assert loss["parameters"]["seed"] == 99
    with pytest.raises(ProfileValidationError):
        ProfileParser.validate_schema({"seed": "abc"})


# ------------------------------------------------------------------ scheduler
def test_hook_delays_count_from_the_start_of_the_step():
    """Delays accumulated: hooks at 0/100/200/300 ms fired at 0/100/300/600 ms."""
    s, fired, t0 = PerturbationScheduler(), [], time.perf_counter()
    for d in (0.3, 0.0, 0.2, 0.1):
        s.register_step_hook("S", lambda d=d: fired.append((d, time.perf_counter() - t0)), {}, delay_sec=d)
    s.trigger_step_detailed("S")
    assert [d for d, _ in fired] == [0.0, 0.1, 0.2, 0.3]
    assert all(d <= at < d + 0.09 for d, at in fired)


def test_timeline_reports_a_rejected_injection():
    out = PerturbationScheduler().run_timeline([{"offset_ms": 0, "action": "locale"}], {"locale": lambda: False})
    assert out[0]["status"] == "FAILED"


# ------------------------------------------------------------------ latency accounting
def test_latency_excludes_unrelated_adb_reads(orch):
    orch.adb._latency.ms = 5000.0        # read-backs and telemetry since the last event
    orch.context.set_dark_mode(True)
    assert orch.logger.events[-1]["injection_latency_ms"] < 100.0


def test_latency_is_kept_per_thread(orch):
    def monitor():
        orch.adb._latency.ms = 9000.0
    th = threading.Thread(target=monitor)
    th.start(); th.join()
    assert orch.adb.consume_latency_ms() < 100.0


def test_only_injections_count_towards_injection_latency(orch):
    """A 4 s APK install raised the average; monitor samples logged with 0 ms lowered it."""
    log = orch.logger
    log.record("SYSTEM_CPU", "CPU_LOAD_INJECTED", {"target_cpu_pct": 50}, injection_latency_ms=200.0)
    log.record("DEPLOYMENT", "APK_INSTALLED", {}, injection_latency_ms=4071.7)
    log.record("APP_TELEMETRY", "APP_RESPONSE_SAMPLE", {}, injection_latency_ms=0.0, status="OBSERVED")
    perf = log.get_performance_summary()
    assert perf["injection_events_count"] == 1
    assert perf["avg_injection_latency_ms"] == perf["max_injection_latency_ms"] == 200.0


def test_monitor_duty_cap_holds_when_samples_get_slower():
    """FR-C1-08: waits followed the previous sample's cost, so a slower next sample broke the 10% cap
    (12.0% measured on 27 Dec 2026), and the priming sample was not budgeted at all."""
    import random
    rng = random.Random(5)
    for _ in range(200):
        base = rng.uniform(0.15, 0.6)
        costs = [base * rng.uniform(0.8, 1.2)]      # the next sample is budgeted at 1.5 x the slowest recent one
        now = costs[0]
        for _ in range(20):
            now += PerturbationOrchestrator._monitor_wait(2.0, costs, now)
            costs.append(base * rng.uniform(0.8, 1.2))
            now += costs[-1]
            assert sum(costs) / now <= PerturbationOrchestrator.MAX_MONITOR_DUTY + 1e-9


# ------------------------------------------------------------------ real failures
CRASH = """\
 1800000001.500  900  900 E AndroidRuntime: FATAL EXCEPTION: main
 1800000001.500  900  900 E AndroidRuntime: Process: com.demo.app, PID: 900
 1800000001.500  900  900 E AndroidRuntime: java.lang.IllegalStateException: no view
 1800000001.500  900  900 E AndroidRuntime: \tat android.os.Handler.dispatch(Handler.java:1)
 1800000001.500  900  900 E AndroidRuntime: \tat com.demo.app.Cart.pay(Cart.java:42)
 1800000002.000  901  901 E AndroidRuntime: FATAL EXCEPTION: main
 1800000002.000  901  901 E AndroidRuntime: Process: com.other, PID: 901
 1800000002.000  901  901 E AndroidRuntime: java.lang.NullPointerException"""
ANR = " 1800000009.250  760  5002 E ActivityManager: ANR in com.demo.app (com.demo.app/.Main)"


def test_failures_keep_their_own_time_and_app():
    found = parse_failures(CRASH, ANR, "com.demo.app", clock_offset_ms=-250)
    assert [f["signature"] for f in found] == [
        "java.lang.IllegalStateException @ com.demo.app.Cart.pay(Cart.java:42)", "ANR @ com.demo.app"]
    assert [f["epoch_ms"] for f in found] == [T + 1250, T + 9000]
    assert [f["type"] for f in to_attribution_input(found, "com.demo.app")] == ["ILLEGALSTATEEXCEPTION", "ANR"]


def test_no_failure_means_no_failure(orch):
    orch.network.inject_latency(900)
    assert orch.collect_app_failures("com.demo.app") == []


def test_scenario_reports_only_what_it_observed(emulator, monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    assert emulator.run_stress_scenario("com.demo.app", {"battery_level": 3})["outcome"] == "APP_NOT_INSTALLED"
    crash_log = {"text": ""}

    def shell(cmd, timeout=None):
        if cmd.startswith("pm path"):
            return "package:/data/app/base.apk"
        if cmd.startswith("date"):
            return f"{time.time():.6f}"
        return crash_log["text"] if "-b crash" in cmd and "-d" in cmd else ""
    emulator.adb.run_shell = shell
    assert emulator.run_stress_scenario("com.demo.app", {"battery_level": 3})["outcome"] == "NO_FAILURE_OBSERVED"
    now = f"{time.time() + 1:.3f}"
    crash_log["text"] = CRASH.replace("1800000001.500", now)
    res = emulator.run_stress_scenario("com.demo.app", {"battery_level": 3})
    assert res["outcome"] == "FAILURE_OBSERVED" and len(res["failures"]) == 1
    assert res["attribution"]["total_failures_analyzed"] == 1


# ------------------------------------------------------------------ statistics
def test_paired_t_test_uses_the_t_distribution():
    """With n = 4 the normal approximation gave p = 0.0047 where the t-test gives 0.066."""
    t, p = paired_t_test([60, 62, 64, 63], [61, 64, 65, 67])
    assert t == pytest.approx(2.828, abs=1e-3) and p == pytest.approx(0.0663, abs=1e-4)


# ------------------------------------------------------------------ contracts (NFR-08)
def test_published_schemas_match_the_models():
    for name, model in contracts.PUBLISHED.items():
        text = (Path(contracts.CONTRACTS_DIR) / name).read_text(encoding="utf-8")
        assert text == contracts.published_schema(model), f"run: python -m core.contracts ({name})"


def test_everything_c1_logs_and_reports_fits_its_contract(orch):
    for template in orch.list_templates():
        orch.apply_profile({**template["profile"], "seed": 1})
        orch.interruption.stop_interruption_schedule()
    orch.arm_profile({"name": "p", "timeline": [{"step": "PAY", "action": "dark_mode", "params": {"enabled": True}}]})
    orch.trigger_step("PAY")
    orch.context.set_locale("not a tag!")
    report = orch.correlate_failures([{"type": "ANR"}, {"id": 5, "type": "TIMEOUT", "component": None}])
    for event in orch.logger.events:
        contracts.PerturbationEvent.model_validate(event)
    contracts.AttributionReport.model_validate(report)


# ------------------------------------------------------------------ API
@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    import server
    return TestClient(server.app)


def test_c4_seed_needs_a_real_failure(client):
    """Without failures the endpoint made up a TIMEOUT and handed it to C4."""
    assert client.post("/api/attribution/export_c4_seed", json={"package_name": "a.b"}).status_code == 422


def test_api_profile_keeps_locale_and_seed(client):
    import server
    r = client.post("/api/perturbation/apply", json={"name": "L", "locale": "ar-EG", "packetLoss": 5, "seed": 3})
    assert r.status_code == 200 and r.json()["telemetry"]["context_state"]["state"]["locale"] == "ar-EG"
    assert any(e["parameters"].get("seed") == 3 for e in server.orchestrator.logger.events)
    assert client.post("/api/perturbation/apply", json={"cpuStress": 400}).status_code == 422


def test_apk_upload_cannot_leave_the_upload_folder(client, tmp_path, monkeypatch):
    import server
    up = tmp_path / "a" / "uploads"
    up.mkdir(parents=True)
    monkeypatch.setattr(server, "UPLOAD_DIR", str(up))
    r = client.post("/api/apk/upload", files={"file": ("..\\..\\evil.apk", b"not a zip")})
    assert r.status_code == 200 and r.json()["apk_name"] == "evil.apk"
    assert (up / "evil.apk").exists() and not (tmp_path / "evil.apk").exists()


def test_apk_package_comes_from_the_manifest():
    uploads = Path(__file__).resolve().parents[1] / "uploads"
    apk = uploads / "com.fsck.k9_39047.apk"
    if not apk.exists():
        pytest.skip("corpus APKs are not in the repository (download_fdroid_corpus.py)")
    meta = parse_apk_metadata(str(apk))
    assert meta["package_name"] == "com.fsck.k9" and meta["main_activity"] == "net.thunderbird.app.common.MainActivity"
