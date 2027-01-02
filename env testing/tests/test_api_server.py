import os
import sys
import time
import pytest
from fastapi.testclient import TestClient

# Ensure env testing directory is on Python path
CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
PARENT_DIR = os.path.dirname(CURRENT_DIR)
if PARENT_DIR not in sys.path:
    sys.path.insert(0, PARENT_DIR)

from server import app

client = TestClient(app)


@pytest.fixture(scope="module", autouse=True)
def _cleanup_orchestrator_threads():
    yield
    import server
    server.orchestrator.reset_all()


def _physical_device_attached():
    """True when adb reports a connected device.

    Four endpoints drive the real phone when one is attached, so their
    responses then depend on live device state and whoever else holds the
    connection — the failing set changes between runs. Agreed 2026-10-17:
    skip them in that situation so local runs and CI stay deterministic;
    on a device-free machine they run normally against simulation.
    """
    import subprocess
    try:
        out = subprocess.run(["adb", "devices"], capture_output=True,
                             text=True, timeout=10).stdout
    except Exception:
        return False
    return any(line.strip().endswith("\tdevice") for line in out.splitlines()[1:])


requires_quiet_device = pytest.mark.skipif(
    _physical_device_attached(),
    reason="physical device attached: response depends on live device state "
           "and ADB contention (agreed 2026-10-17)")

# =============================================================================
# 1. SYSTEM & DEVICE TELEMETRY TESTS
# =============================================================================

def test_root_endpoint():
    response = client.get("/")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ONLINE"
    assert data["project"] == "J26-SE-334"

def test_status_endpoint():
    response = client.get("/api/status")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "READY"
    assert "device" in data
    assert "target_model" in data

def test_telemetry_snapshot():
    response = client.get("/api/perturbation/telemetry")
    assert response.status_code == 200
    data = response.json()
    assert "timestamp_ms" in data
    assert "system_state" in data
    assert "network_state" in data
    assert "performance" in data

def test_recorded_events():
    response = client.get("/api/perturbation/events?limit=10")
    assert response.status_code == 200
    data = response.json()
    assert "events" in data
    assert isinstance(data["events"], list)

def test_performance_metrics_rq1_pass():
    response = client.get("/api/performance_metrics")
    assert response.status_code == 200
    data = response.json()
    assert "total_events" in data
    assert "avg_injection_latency_ms" in data
    assert "latency_compliance_rate" in data
    assert data["overhead_compliant"] is True

# =============================================================================
# 2. MULTI-FACTOR PERTURBATION CONTROL TESTS
# =============================================================================

def test_apply_perturbation_custom():
    payload = {
        "name": "Integration Test Profile",
        "targetModule": "Checkout Service",
        "cpuStress": 70,
        "ramStress": 60,
        "diskIo": 400,
        "latency": 900,
        "packetLoss": 3,
        "dnsFailure": False,
        "thermalState": "Warn",
        "networkProfile": "3G HSDPA"
    }
    response = client.post("/api/perturbation/apply", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "APPLIED"
    assert data["chaos_score"] > 0
    assert "telemetry" in data

def test_apply_preset_profile():
    response = client.post("/api/perturbation/profile?profile_name=Mid-Transaction%20Stress%20Test")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "APPLIED"
    assert data["profile"]["name"] == "Mid-Transaction Stress Test"

def test_apply_invalid_preset_profile():
    response = client.post("/api/perturbation/profile?profile_name=NonExistentProfileXYZ")
    assert response.status_code == 404

def test_reset_perturbations():
    response = client.post("/api/perturbation/reset")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "RESET_NOMINAL"

def test_attribution_correlation():
    client.post("/api/stressor/network/latency", json={"latency_ms": 900})
    payload = {
        "failures": [
            {
                "timestamp": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() + 1)),
                "component": "com.target.checkout.PaymentGateway",
                "error": "SocketTimeoutException: Connection timed out",
                "type": "TIMEOUT"
            }
        ]
    }
    response = client.post("/api/perturbation/attribution", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert "attributions" in data
    assert data["attributed_failures_count"] == 1
    assert data["attributions"][0]["primary_trigger"] == "LATENCY_INJECTED"

# =============================================================================
# 3. HARDWARE RESOURCE STARVATION (PILLAR 1) TESTS
# =============================================================================

def test_stressor_hardware_cpu():
    response = client.post("/api/stressor/hardware/cpu", json={"cpu_pct": 75})
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "APPLIED"
    assert data["cpu_pct"] == 75
    assert data["rq1_pass"] is True
    assert data["latency_ms"] < 100.0

@requires_quiet_device
def test_stressor_hardware_ram():
    payload = {
        "ram_pct": 80,
        "trim_level": "TRIM_MEMORY_RUNNING_CRITICAL",
        "package": "de.k3b.android.androFotoFinder"
    }
    response = client.post("/api/stressor/hardware/ram", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "APPLIED"
    assert data["rq1_pass"] is True

def test_stressor_hardware_thermal():
    response = client.post("/api/stressor/hardware/thermal", json={"state": "Severe"})
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "APPLIED"
    assert data["thermal_state"] == "Severe"
    assert data["rq1_pass"] is True

@requires_quiet_device
def test_stressor_hardware_battery():
    response = client.post("/api/stressor/hardware/battery", json={"level": 4, "unplugged": True})
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "APPLIED"
    assert data["level"] == 4
    assert data["unplugged"] is True
    assert data["rq1_pass"] is True

# =============================================================================
# 4. NETWORK CHAOS ENGINE (PILLAR 2) TESTS
# =============================================================================

def test_stressor_network_latency():
    response = client.post("/api/stressor/network/latency", json={"latency_ms": 1450})
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "APPLIED"
    assert data["latency_ms"] == 1450
    assert data["rq1_pass"] is True

def test_stressor_network_packet_loss():
    response = client.post("/api/stressor/network/packet_loss", json={"packet_loss_pct": 8})
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "APPLIED"
    assert data["packet_loss_pct"] == 8
    assert data["rq1_pass"] is True

def test_stressor_network_profile():
    response = client.post("/api/stressor/network/profile", json={"profile": "edge"})
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "APPLIED"
    assert data["rq1_pass"] is True

def test_stressor_network_dns_fail():
    response = client.post("/api/stressor/network/dns_fail", json={"enabled": True})
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "APPLIED"
    assert data["dns_failure"] is True
    assert data["rq1_pass"] is True

def test_stressor_network_handoff():
    response = client.post("/api/stressor/network/handoff", json={"handoff_type": "wifi_to_cellular"})
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "APPLIED"
    assert "handoff" in data

# =============================================================================
# 5. OS SYSTEM INTERRUPTIONS (PILLAR 3) TESTS
# =============================================================================

def test_stressor_interruption_call_cycle():
    # 1. Trigger Call
    call_res = client.post("/api/stressor/interruption/call", json={"number": "15550192831", "action": "ring"})
    assert call_res.status_code == 200
    assert call_res.json()["status"] == "RINGING"
    assert call_res.json()["rq1_pass"] is True

    # 2. Accept Call
    accept_res = client.post("/api/stressor/interruption/call_accept")
    assert accept_res.status_code == 200
    assert accept_res.json()["status"] == "ACCEPTED"

    # 3. Dismiss Call
    dismiss_res = client.post("/api/stressor/interruption/call_dismiss")
    assert dismiss_res.status_code == 200
    assert dismiss_res.json()["status"] == "TERMINATED"

def test_stressor_interruption_sms():
    payload = {
        "sender": "15550192831",
        "message": "Your verification code is 849-204."
    }
    response = client.post("/api/stressor/interruption/sms", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "SENT"
    assert data["rq1_pass"] is True

def test_stressor_interruption_lifecycle():
    payload = {
        "action": "background",
        "duration_sec": 1.0,
        "package_name": "de.k3b.android.androFotoFinder"
    }
    response = client.post("/api/stressor/interruption/lifecycle", json=payload)
    assert response.status_code == 200
    assert response.json()["status"] == "LIFECYCLE_EXECUTED"

def test_stressor_interruption_doze():
    response = client.post("/api/stressor/interruption/doze", json={"enabled": True})
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "APPLIED"
    assert data["doze_enabled"] is True

# =============================================================================
# 6. CONTEXT VARIATIONS (PILLAR 4) TESTS
# =============================================================================

def test_stressor_context_orientation():
    response = client.post("/api/stressor/context/orientation", json={"mode": "landscape"})
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "APPLIED"
    assert data["orientation"] == "landscape"

def test_stressor_context_dark_mode():
    response = client.post("/api/stressor/context/dark_mode", json={"enabled": True})
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "APPLIED"
    assert data["dark_mode"] is True

def test_stressor_context_font_scale():
    response = client.post("/api/stressor/context/font_scale", json={"scale": 1.35})
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "APPLIED"
    assert data["font_scale"] == 1.35

def test_stressor_context_gps():
    response = client.post("/api/stressor/context/gps", json={"lat": 6.9271, "lon": 79.8612})
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "APPLIED"
    assert data["latitude"] == 6.9271
    assert data["longitude"] == 79.8612

# =============================================================================
# 7. APK MANAGEMENT & TESTING TESTS
# =============================================================================

def test_apk_list():
    response = client.get("/api/apk/list")
    assert response.status_code == 200
    data = response.json()
    assert "apks" in data
    assert isinstance(data["apks"], list)

@requires_quiet_device
def test_apk_launch():
    response = client.post("/api/apk/launch", json={"package_name": "de.k3b.android.androFotoFinder"})
    assert response.status_code == 200
    data = response.json()
    assert data["success"] is True
    assert data["package_name"] == "de.k3b.android.androFotoFinder"

def test_apk_stress_test():
    payload = {
        "package_name": "de.k3b.android.androFotoFinder",
        "apk_name": "APhotoManager-0.6.4.apk",
        "profile": {
            "name": "Integration Stress Test",
            "cpuStress": 75,
            "ramStress": 70,
            "latency": 1200,
            "packetLoss": 4
        }
    }
    response = client.post("/api/apk/stress_test", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "EXECUTING_STRESS_TEST"
    assert data["target_package"] == "de.k3b.android.androFotoFinder"

# =============================================================================
# 8. DECLARATIVE YAML SCENARIO TESTS
# =============================================================================

def test_yaml_templates_list():
    response = client.get("/api/profiles/templates")
    assert response.status_code == 200
    data = response.json()
    assert "templates" in data
    assert data["count"] > 0

def test_yaml_apply_template():
    response = client.post("/api/profiles/apply_template/3g_network_drop.yaml")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "APPLIED"

def test_yaml_parse_and_validate():
    yaml_str = """name: "Automated Test Scenario"
description: "Integration test"
targetModule: "Payment Gateway"
cpuStress: 60
ramStress: 50
diskIo: 300
latency: 1000
packetLoss: 3
dnsFailure: false
thermalState: "Warn"
networkProfile: "3G"
interruptionType: "None"
interruptionFreq: 0
"""
    response = client.post("/api/profiles/parse_yaml", json={"yaml_content": yaml_str})
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "VALID"
    assert data["profile"]["name"] == "Automated Test Scenario"

# =============================================================================
# 9. STRESS SCENARIO TESTS
# =============================================================================

def test_stress_scenarios_catalog():
    data = client.get("/api/scenarios").json()
    assert data["count"] == len(data["benchmarks"]) > 0
    assert "not recorded results" in data["provenance"]
    # Results may only come from a run, never from the catalog.
    for scenario in data["benchmarks"]:
        assert not {"attribution_score", "reproduction_rate", "failure_log"} & set(scenario)

@requires_quiet_device
def test_every_scenario_runs_and_claims_nothing_without_a_device():
    for scenario in client.get("/api/scenarios").json()["benchmarks"]:
        response = client.post(f"/api/scenarios/{scenario['id']}/run")
        assert response.status_code == 200, scenario["id"]
        data = response.json()
        assert data["status"] == "SIMULATED"
        assert data["observed_failures"] == [] and data["attribution"] is None

@requires_quiet_device
def test_old_themis_routes_still_answer():
    assert client.get("/api/themis/benchmarks").status_code == 200
    assert client.post("/api/themis/reproduce/THEMIS-ANKI-01").json()["bug_id"] == "SCN-ANKI-01"

def test_themis_reproduce_nonexistent_bug():
    response = client.post("/api/themis/reproduce/THEMIS-FAKE-999")
    assert response.status_code == 404

# =============================================================================
# 10. SCHEDULER & SIGNALS TESTS
# =============================================================================

@requires_quiet_device
def test_scheduler_trigger_step():
    response = client.post("/api/scheduler/trigger_step", json={"step": "MID_TRANSACTION"})
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "STEP_FIRED"
    assert data["step"] == "MID_TRANSACTION"
    assert data["rq1_pass"] is True

def test_scheduler_evaluate_signals():
    payload = {"fps": 24.0, "latency_ms": 1600.0, "cpu_pct": 80.0}
    response = client.post("/api/scheduler/evaluate_signals", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "EVALUATED"

# =============================================================================
# 11. AUDIT & ACADEMIC REPORT TESTS
# =============================================================================

@requires_quiet_device
def test_audit_report_gives_no_latency_verdict_without_a_device():
    client.post("/api/stressor/context/dark_mode", json={"enabled": True})
    data = client.get("/api/audit/report").json()
    assert data["project_metadata"]["project_id"] == "J26-SE-334"
    assert data["target_environment"]["adb_status"] == "SIMULATED"
    latency = data["rq1_empirical_compliance"]["injection_latency"]
    assert latency["compliance_verdict"] is None and latency["mean_ms"] is None

def test_audit_report_uses_the_logged_latencies(monkeypatch):
    import server
    from core.event_logger import EventLogger
    logger = EventLogger("unused.json")
    for ms in (50.0, 350.0):
        logger.record("SYSTEM_CPU", "CPU_LOAD_INJECTED", {"target_cpu_pct": 50}, injection_latency_ms=ms)
    monkeypatch.setattr(server.orchestrator, "logger", logger)
    monkeypatch.setattr(server.orchestrator.adb, "get_device_info", lambda: {
        "device_id": "emulator-5554", "is_simulated": False, "target_model": "Test", "state": {}})
    latency = client.get("/api/audit/report").json()["rq1_empirical_compliance"]["injection_latency"]
    assert latency["mean_ms"] == 200.0 and latency["max_ms"] == 350.0 and latency["sample_count"] == 2
    assert latency["compliance_verdict"] is False

def test_attribution_report():
    response = client.get("/api/attribution/report")
    assert response.status_code == 200
    data = response.json()
    assert "attributions" in data
    assert "total_failures_analyzed" in data

def test_execution_history_reports_logged_events_only():
    client.post("/api/perturbation/apply", json={"name": "History Probe", "cpuStress": 20})
    data = client.get("/api/executions/history").json()
    run = data["runs"][-1]
    assert run["profile"] == "History Probe" and run["status"] == "APPLIED"
    assert "duration" not in run and all(x["status"] != "HEALED" for x in data["runs"])

def test_research_benchmark_data():
    response = client.get("/api/research/benchmark_data")
    assert response.status_code == 200
    data = response.json()
    assert "1_BASELINE_NOMINAL" in data
    assert "5_COMPOUND_MULTI_FACTOR" in data

# =============================================================================
# 12. AUTHENTICATION & USER MANAGEMENT TESTS
# =============================================================================

def test_auth_login_success():
    payload = {"email": "admin@heart.io", "password": "password123"}
    response = client.post("/api/auth/login", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "AUTHENTICATED"
    assert "token" in data
    assert data["user"]["email"] == "admin@heart.io"

def test_auth_login_invalid():
    payload = {"email": "admin@heart.io", "password": "wrongpassword"}
    response = client.post("/api/auth/login", json=payload)
    assert response.status_code == 401

def test_auth_get_users():
    response = client.get("/api/auth/users")
    assert response.status_code == 200
    data = response.json()
    assert "users" in data
    assert len(data["users"]) > 0


# =============================================================================
# 13. RUNTIME APP TELEMETRY (FR-C1-07) & STATISTICAL BENCHMARK TESTS
# =============================================================================

def test_app_runtime_telemetry_endpoint():
    response = client.get("/api/telemetry/app?package=com.android.settings")
    assert response.status_code == 200
    data = response.json()
    assert data["package_name"] == "com.android.settings"
    assert "anr_flag" in data
    assert "error_count" in data
    assert "mode" in data


def test_orchestrator_live_gfxinfo_parsing(monkeypatch):
    from orchestrator import PerturbationOrchestrator
    orch = PerturbationOrchestrator(force_simulation=True)
    orch.adb.is_simulated = False

    def fake_shell(cmd, *args, **kwargs):
        if cmd.startswith("pidof"):
            return "12345"
        if "gfxinfo" in cmd:
            return (
                "Total frames rendered: 120\n"
                "Janky frames: 24 (20.00%)\n"
                "95th percentile: 42ms\n"
            )
        if "logcat" in cmd:
            return "E AndroidRuntime: FATAL EXCEPTION: main\n"
        return ""

    monkeypatch.setattr(orch.adb, "run_shell", fake_shell)
    telem = orch.sample_app_telemetry("com.example.app")
    assert telem["available"] is True
    assert telem["jank_pct"] == 20.0
    assert telem["frame_drops"] == 24
    assert telem["ui_delay_ms"] == 42.0
    assert telem["fps"] == 48.0
    assert telem["error_count"] >= 1
    assert telem["app_alive"] is True


def test_orchestrator_live_telemetry_reports_killed_app(monkeypatch):
    from orchestrator import PerturbationOrchestrator
    orch = PerturbationOrchestrator(force_simulation=True)
    orch.adb.is_simulated = False
    calls = []

    def fake_shell(cmd, *args, **kwargs):
        calls.append(cmd)
        return ""  # pidof finds no process: the app was killed (e.g. by LMK)

    monkeypatch.setattr(orch.adb, "run_shell", fake_shell)
    telem = orch.sample_app_telemetry("com.example.app")
    assert telem["app_alive"] is False
    assert telem["fps"] is None and telem["ui_delay_ms"] is None
    assert not any("gfxinfo" in c for c in calls)


def test_mann_whitney_u_separates_distributions():
    from experiment_perturbation_impact import mann_whitney_u
    nominal = [60.0, 62.0, 64.0, 65.0, 66.0, 68.0, 70.0, 72.0]
    chaos = [1500.0, 1620.0, 1740.0, 1810.0, 1920.0, 2050.0, 2100.0, 2240.0]
    u_stat, p_val = mann_whitney_u(nominal, chaos)
    assert u_stat == 0.0
    assert p_val < 0.01


def test_c4_seed_handoff_endpoint_and_schema(tmp_path, monkeypatch):
    import sys
    from pathlib import Path
    import server
    monkeypatch.setattr(server, "RESULTS_DIR", str(tmp_path))
    resp = client.post("/api/attribution/export_c4_seed", json={
        "package_name": "com.example.checkout",
        "failures": [{"id": "F1", "type": "TIMEOUT", "component": "PayBtn", "description": "SocketTimeoutException under 3G"}]
    })
    assert resp.status_code == 200
    seed_doc = resp.json()
    assert seed_doc["schema_version"] == "c4.journey/1"
    assert seed_doc["source"] == "trace"
    hints = seed_doc["seed"]["perturbation_hints"]
    assert len(hints) >= 1
    assert set(hints[0].keys()) == {"stressor", "step_index", "reason", "basis", "params"}
    assert hints[0]["step_index"] == 0
    assert hints[0]["basis"] == "c1_attribution"
    assert seed_doc["seed"]["targets"][0]["locator"]["text"] == "PayBtn"
    assert (tmp_path / "c1_to_c4_seed.json").exists()

    c4_src = Path(__file__).resolve().parents[2] / "component4" / "src"
    if c4_src.exists():
        if str(c4_src) not in sys.path:
            sys.path.insert(0, str(c4_src))
        from c4.schemas.journey_doc import JourneyDocument, document_to_journey
        doc = JourneyDocument.model_validate(seed_doc)
        journey = document_to_journey(doc)
        assert journey.journey_id == seed_doc["journey_id"]


def test_wilcoxon_signed_rank_separates_pairs():
    from run_corpus_benchmark import wilcoxon_signed_rank
    before = [60.0, 62.0, 65.0, 61.0, 64.0, 63.0, 66.0, 60.0]
    after = [150.0, 165.0, 180.0, 170.0, 190.0, 175.0, 185.0, 195.0]
    assert wilcoxon_signed_rank(before, after) < 0.02


def test_brightness_timeline_and_full_scenario_list():
    b_resp = client.post("/api/stressor/context/brightness", json={"level": 18})
    assert b_resp.status_code == 200
    assert b_resp.json()["brightness"] == 18

    tl_resp = client.post("/api/scheduler/run_timeline", json={
        "profile": {"name": "Async Timeline", "cpuStress": 65, "latency": 800, "packetLoss": 4}
    })
    assert tl_resp.status_code == 200
    assert tl_resp.json()["status"] == "TIMELINE_COMPLETED"
    assert tl_resp.json()["steps_executed"] >= 3

    scn_data = client.get("/api/scenarios?full=true").json()
    pairs = {(b["package"], b["bug_type"]) for b in scn_data["benchmarks"]}
    assert scn_data["count"] == len(pairs)      # no scenario is counted twice
    assert scn_data["fdroid_corpus_count"] == 25

    from core.benchmark_catalog import paired_t_test
    t_stat, p_val = paired_t_test([60.0, 62.0, 64.0, 63.0], [180.0, 195.0, 210.0, 200.0])
    assert t_stat > 10.0
    assert p_val < 0.001
