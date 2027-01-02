import time
import pytest
from attribution_engine import EnvironmentAttributionEngine

def test_failure_attribution_temporal_and_causal():
    engine = EnvironmentAttributionEngine()

    now_ms = int(time.time() * 1000)

    # Injected perturbations
    perturbation_events = [
        {
            "epoch_ms": now_ms - 2000,
            "category": "NETWORK_THROTTLE",
            "action": "BANDWIDTH_PROFILE_SET",
            "parameters": {"profile": "edge"}
        },
        {
            "epoch_ms": now_ms - 1500,
            "category": "NETWORK_LATENCY",
            "action": "LATENCY_INJECTED",
            "parameters": {"latency_ms": 2200}
        },
        {
            "epoch_ms": now_ms - 500,
            "category": "CONTEXT_ORIENTATION",
            "action": "ORIENTATION_CHANGED",
            "parameters": {"mode": "landscape"}
        }
    ]

    # Observed failures
    failures = [
        {
            "id": "F_NET_01",
            "type": "PAYMENT_GATEWAY_TIMEOUT",
            "description": "Network socket timeout during checkout commit.",
            "component": "CheckoutActivity",
            "epoch_ms": now_ms - 1400
        },
        {
            "id": "F_GUI_01",
            "type": "GUI_OVERFLOW_COLLISION",
            "description": "Button collided and clipped below screen border.",
            "component": "OrderSummaryFragment",
            "epoch_ms": now_ms - 400
        }
    ]

    report = engine.correlate(failures, perturbation_events, time_window_sec=2.5)

    assert report["total_failures_analyzed"] == 2
    assert report["attributed_failures_count"] == 2

    attr1 = report["attributions"][0]
    assert attr1["failure_id"] == "F_NET_01"
    assert attr1["confidence"] > 0.85
    assert "LATENCY" in attr1["primary_trigger"] or "BANDWIDTH" in attr1["primary_trigger"]

    attr2 = report["attributions"][1]
    assert attr2["failure_id"] == "F_GUI_01"
    assert attr2["confidence"] > 0.85
    assert "ORIENTATION" in attr2["primary_trigger"]


# ------------------------------------------------------------------ v2 ranking regressions
# Each was a wrong answer from the v1 engine on evaluation/attribution_benchmark.py.
def _e(t, cat, act, **params):
    return {"epoch_ms": t, "category": cat, "action": act, "parameters": params, "status": "APPLIED"}


T = 1_800_000_000_000


def test_description_is_matched_case_insensitively():
    """v1 lowercased the description but searched it for UPPERCASE terms, so a CRASH_RUNTIME whose
    message names the network was blamed on CPU load."""
    events = [_e(T - 20_000, "NETWORK_DNS", "DNS_RESOLUTION_FAILURE", active=True),
              _e(T - 1_000, "SYSTEM_CPU", "CPU_LOAD_INJECTED", target_cpu_pct=90)]
    a = EnvironmentAttributionEngine().correlate(
        [{"id": "F", "type": "CRASH_RUNTIME", "description": "java.net.UnknownHostException: network unreachable",
          "epoch_ms": T}], events)["attributions"][0]
    assert a["primary_trigger"] == "DNS_RESOLUTION_FAILURE"
    assert a["attribution_basis"] == "active_stressor"


def test_specific_family_beats_in_window_secondary_family():
    """A lifecycle failure while a call interruption is still active: an orientation change inside
    the window used to pre-empt it."""
    events = [_e(T - 15_000, "INTERRUPTION_CALL", "INCOMING_CALL_RINGING"),
              _e(T - 800, "CONTEXT_ORIENTATION", "ORIENTATION_CHANGED", mode="landscape")]
    a = EnvironmentAttributionEngine().correlate(
        [{"id": "F", "type": "ILLEGAL_STATE", "description": "after onSaveInstanceState", "epoch_ms": T}],
        events)["attributions"][0]
    assert a["primary_trigger"] == "INCOMING_CALL_RINGING"


def test_secondary_family_still_used_when_it_is_the_only_candidate():
    events = [_e(T - 800, "CONTEXT_ORIENTATION", "ORIENTATION_CHANGED", mode="landscape")]
    a = EnvironmentAttributionEngine().correlate(
        [{"id": "F", "type": "STATE_LOSS", "epoch_ms": T}], events)["attributions"][0]
    assert a["primary_trigger"] == "ORIENTATION_CHANGED"
    assert a["confidence"] == pytest.approx(0.89 * 0.9, abs=0.01)


def test_cleared_pulse_is_not_blamed_over_active_cause():
    events = [_e(T - 30_000, "NETWORK_PACKET_LOSS", "PACKET_LOSS_SIMULATED", loss_pct=7),
              _e(T - 20_000, "NETWORK_LATENCY", "LATENCY_INJECTED", latency_ms=1200),
              _e(T - 12_000, "NETWORK_LATENCY", "LATENCY_INJECTED", latency_ms=0)]
    a = EnvironmentAttributionEngine().correlate(
        [{"id": "F", "type": "NETWORK_TIMEOUT", "epoch_ms": T}], events)["attributions"][0]
    assert a["primary_trigger"] == "PACKET_LOSS_SIMULATED"


def test_session_fallback_only_when_failure_is_stamped_before_the_log():
    events = [_e(T - 60_000, "NETWORK_LATENCY", "LATENCY_INJECTED", latency_ms=1200),
              _e(T - 50_000, "NETWORK_LATENCY", "LATENCY_INJECTED", latency_ms=0),
              _e(T - 100, "APP_TELEMETRY", "APP_RESPONSE_SAMPLE", fps=30)]
    eng = EnvironmentAttributionEngine()
    inside = eng.correlate([{"id": "F", "type": "TIMEOUT", "epoch_ms": T}], events)["attributions"][0]
    assert inside["primary_trigger"] == EnvironmentAttributionEngine.UNCLASSIFIED   # stressor was cleared
    later = eng.correlate([{"id": "F", "type": "TIMEOUT", "epoch_ms": T + 3_600_000}], events)["attributions"][0]
    assert later["primary_trigger"] == EnvironmentAttributionEngine.UNCLASSIFIED    # and stays cleared
    outside = eng.correlate([{"id": "F", "type": "TIMEOUT", "epoch_ms": T - 3_600_000}], events)["attributions"][0]
    assert outside["attribution_basis"] == "session_fallback"
    assert outside["primary_trigger"] == "LATENCY_INJECTED" and outside["confidence"] < 0.5
