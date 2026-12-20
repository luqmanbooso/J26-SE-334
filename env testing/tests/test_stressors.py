import pytest
from core.adb_client import ADBClient
from core.event_logger import EventLogger
from stressors.system_stressor import SystemStressor
from stressors.network_stressor import NetworkStressor
from stressors.interruption_stressor import InterruptionStressor
from stressors.context_stressor import ContextStressor

@pytest.fixture
def mock_context():
    adb = ADBClient(force_simulation=True)
    logger = EventLogger(output_path="test_event_log.json")
    return adb, logger

def test_system_stressor_cpu_and_thermal(mock_context):
    adb, logger = mock_context
    stressor = SystemStressor(adb, logger)

    stressor.set_cpu_load(target_pct=85)
    assert stressor.is_active is True
    assert stressor.current_state.get("cpu_pct") == 85

    stressor.set_thermal_state("Warn")
    assert stressor.current_state.get("thermal_state") == "Warn"

    stressor.set_ram_pressure(pressure_pct=90)
    assert stressor.current_state.get("ram_pct") == 90

    # Revert back to nominal and ensure CPU worker threads terminate cleanly
    workers = list(stressor._cpu_worker_threads)
    stressor.revert()
    assert stressor.is_active is False
    assert "cpu_pct" not in stressor.current_state
    assert all(not w.is_alive() for w in workers)

def test_network_stressor_modes_and_latency(mock_context):
    adb, logger = mock_context
    stressor = NetworkStressor(adb, logger)

    stressor.set_mode("offline")
    assert stressor.current_state.get("mode") == "offline"

    stressor.inject_latency(latency_ms=1500)
    assert stressor.current_state.get("latency_ms") == 1500

    stressor.inject_packet_loss(loss_pct=10)
    assert stressor.current_state.get("packet_loss_pct") == 10

    stressor.set_bandwidth_profile("edge")
    assert stressor.current_state.get("speed_profile") == "edge"

    stressor.revert()
    assert stressor.is_active is False
    assert stressor.current_state == {}

def test_interruption_stressor_calls_and_sms(mock_context):
    adb, logger = mock_context
    stressor = InterruptionStressor(adb, logger)

    stressor.trigger_incoming_call("15550192831")
    assert stressor.is_active is True
    assert stressor.active_call_number == "15550192831"

    stressor.accept_call()
    stressor.dismiss_call("15550192831")
    assert stressor.active_call_number is None

    stressor.send_sms_banner("Test SMS Verification Code: 994812")
    stressor.revert()
    assert stressor.is_active is False

def test_context_stressor_rotation_and_theme(mock_context):
    adb, logger = mock_context
    stressor = ContextStressor(adb, logger)

    stressor.set_orientation("landscape")
    assert stressor.current_state.get("orientation") == "landscape"

    stressor.set_dark_mode(True)
    assert stressor.current_state.get("dark_mode") is True

    stressor.set_font_scale(1.35)
    assert stressor.current_state.get("font_scale") == 1.35

    stressor.set_brightness(15)
    assert stressor.current_state.get("brightness") == 15

    stressor.revert()
    assert stressor.is_active is False
    assert stressor.current_state == {}


def test_relational_telemetry_store_roundtrip(tmp_path):
    from core.event_logger import EventLogger
    from core.telemetry_store import TelemetryStore

    db_path = str(tmp_path / "telemetry.db")
    store = TelemetryStore(sqlite_path=db_path)
    assert store.backend == "sqlite"
    logger = EventLogger(output_path=str(tmp_path / "log.json"), store=store)
    logger.record("NETWORK_LATENCY", "LATENCY_INJECTED", {"latency_ms": 1200}, injection_latency_ms=12.5)
    rows = store.query_events(limit=10)
    assert len(rows) == 1
    assert rows[0]["action"] == "LATENCY_INJECTED"
    assert rows[0]["injection_latency_ms"] == 12.5

    store.insert_attribution_report({
        "analysis_timestamp": "2026-11-26T16:00:00Z",
        "attributions": [{
            "failure_id": "F-100",
            "failure_type": "TIMEOUT",
            "primary_trigger": "LATENCY_INJECTED",
            "confidence": 0.91,
        }],
    })


def test_event_logger_does_not_count_inter_event_idle_time(tmp_path):
    import time
    from core.event_logger import EventLogger

    logger = EventLogger(output_path=str(tmp_path / "events.json"))
    logger.record("SYSTEM", "FIRST_OP", {})
    time.sleep(0.12)
    second = logger.record("SYSTEM", "SECOND_OP", {})
    assert second["injection_latency_ms"] == 0.0
    assert second["latency_compliant"] is True

    logger.begin_action()
    time.sleep(0.02)
    third = logger.record("SYSTEM", "TIMED_OP", {})
    assert 15.0 <= third["injection_latency_ms"] < 100.0

    # Latency provider supplies real ADB duration when stressor calls record() without explicit args
    sample_vals = iter([18.4, 22.1])
    provided_logger = EventLogger(output_path=str(tmp_path / "provided.json"), latency_provider=lambda: next(sample_vals, 0.0))
    ev_p = provided_logger.record("NETWORK", "STATE_TRANSITION", {"mode": "offline"})
    assert ev_p["injection_latency_ms"] == 18.4
    assert ev_p["latency_compliant"] is True

    logger.events[0]["host_overhead"]["cpu_percent"] = 25.0
    logger.events[1]["host_overhead"]["cpu_percent"] = 25.0
    logger.events[2]["host_overhead"]["cpu_percent"] = 25.0
    summary = logger.get_performance_summary()
    assert summary["overhead_compliant"] is False
    assert "avg_cycle_latency_ms" in summary
    assert "avg_host_mem_overhead" in summary


def test_corpus_findings_markdown_stays_synced(tmp_path):
    from run_corpus_benchmark import write_findings_markdown

    findings_doc = {
        "project_metadata": {
            "export_timestamp": "2026-11-24T13:59:40Z",
            "target_device": {"active_package": "org.fdroid.fdroid", "model": "Pixel_9_Pro", "device_id": "emulator-5554", "type": "Virtual AVD"},
        },
        "kpi_benchmarks": {"last_measured_latency_ms": 24.5, "rq1_compliant": True, "total_perturbations_recorded": 12},
        "attribution_summary": {"total_failures_analyzed": 0, "attributed_failures_count": 0, "attributions": []},
    }
    corpus_out = {
        "mode": "LIVE_DEVICE",
        "packages": ["org.fdroid.fdroid"],
        "regimes": {"1_BASELINE_NOMINAL": {"mean_latency_ms": 40.0, "mean_fps": 58.0, "jank_frame_drop_pct": 2.1, "failure_rate_pct": 0.0, "p_value_mann_whitney": 1.0}},
    }
    out_md = tmp_path / "findings.md"
    write_findings_markdown(findings_doc, corpus_out, str(out_md))
    text = out_md.read_text(encoding="utf-8")
    assert "2026-11-24T13:59:40Z" in text
    assert "org.fdroid.fdroid" in text
    assert "1_BASELINE_NOMINAL" in text


def test_system_stressor_cpu_zero_clears_load(mock_context):
    adb, logger = mock_context
    stressor = SystemStressor(adb, logger)
    stressor.set_cpu_load(target_pct=75)
    assert stressor.is_active is True
    assert stressor.current_state.get("cpu_pct") == 75
    workers = list(stressor._cpu_worker_threads)
    stressor.set_cpu_load(target_pct=0)
    assert stressor.is_active is False
    assert "cpu_pct" not in stressor.current_state
    assert all(not w.is_alive() for w in workers)


def test_network_handover_aliases(mock_context):
    adb, logger = mock_context
    stressor = NetworkStressor(adb, logger)
    stressor.simulate_handover("wifi", "4g", transition_delay_sec=0.0)
    assert stressor.current_state.get("mode") == "data_only"
    stressor.revert()
    assert stressor.is_active is False


def test_local_chaos_proxy_dns_and_latency():
    import socket, time
    from core.chaos_proxy import LocalChaosProxy

    proxy = LocalChaosProxy(host="127.0.0.1", port=0)
    port = proxy.start()
    try:
        proxy.configure(latency_ms=80, dns_failure=True, loss_pct=0, bandwidth_kbps=0)
        t0 = time.perf_counter()
        with socket.create_connection(("127.0.0.1", port), timeout=3.0) as s:
            s.sendall(b"GET http://example.com/ HTTP/1.1\r\nHost: example.com\r\n\r\n")
            resp = s.recv(1024).decode("latin-1", errors="replace")
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert "502 Bad Gateway" in resp
        assert elapsed_ms >= 65.0
    finally:
        proxy.stop()
        assert not proxy.is_running


def test_lightweight_avd_profile_and_cmd():
    import sys
    from core.avd_manager import LightweightAVDManager

    mgr = LightweightAVDManager()
    prof = mgr.compute_lightweight_profile(headless=True)
    assert 1536 <= prof["ram_mb"] <= 2048
    assert 2 <= prof["cores"] <= 4
    assert prof["headless"] is True

    expected_gpu = "auto-no-window"
    cmd_fast = mgr.build_launch_cmd("emulator.exe", "Pixel_9_Pro", prof, cold_boot=False)
    for flag in ("-no-window", "-no-audio", "-no-boot-anim", "-no-metrics", "-gpu", expected_gpu, "-memory", "-cores"):
        assert flag in cmd_fast
    assert "-no-snapshot-load" not in cmd_fast
    assert mgr.pick_best_avd(["Pixel_9_Pro", "Medium_Phone"]) == "Medium_Phone"

    cmd_cold = mgr.build_launch_cmd("emulator.exe", "Pixel_9_Pro", prof, cold_boot=True, gpu_override="swiftshader_indirect")
    assert "-no-snapshot-load" in cmd_cold
    assert "swiftshader_indirect" in cmd_cold


def test_avd_lock_cleanup_preserves_snapshot_by_default(tmp_path):
    from core.avd_manager import LightweightAVDManager

    avd_dir = tmp_path / "Pixel_9_Pro.avd"
    snap_dir = avd_dir / "snapshots" / "default_boot"
    snap_dir.mkdir(parents=True)
    lock_file = avd_dir / "hardware-qemu.ini.lock"
    lock_file.write_text("locked", encoding="utf-8")
    snap_file = snap_dir / "snap"
    snap_file.write_text("state", encoding="utf-8")

    mgr = LightweightAVDManager(avd_root=str(tmp_path))
    mgr.clean_avd_locks("Pixel_9_Pro", purge_snapshot=False)
    assert not lock_file.exists()
    assert snap_file.exists()

    lock_file.write_text("locked", encoding="utf-8")
    mgr.clean_avd_locks("Pixel_9_Pro", purge_snapshot=True)
    assert not lock_file.exists()
    assert not snap_dir.exists()


def test_mirror_touch_coordinate_mapping_dpi(monkeypatch):
    import sys
    import types
    from pathlib import Path

    root = str(Path(__file__).resolve().parents[2])
    if root not in sys.path:
        sys.path.insert(0, root)
    import heart_desktop_app as hda

    class _FakeWidget:
        def __init__(self, w, h):
            self._w = w
            self._h = h

        def winfo_width(self):
            return self._w

        def winfo_height(self):
            return self._h

    class _FakeCTkLabel(_FakeWidget):
        def __init__(self, w, h, inner):
            super().__init__(w, h)
            self._label = inner

    # Test 150% DPI scaling on outer _canvas (target 232x462 -> 348x693 actual px, centered in 400x750 box)
    monkeypatch.setattr(hda.ctk.ScalingTracker, "get_widget_scaling", staticmethod(lambda _w: 1.5))
    dummy = types.SimpleNamespace(_orig_w=720, _orig_h=1600)
    inner = _FakeWidget(348, 693)
    outer = _FakeCTkLabel(400, 750, inner)

    # Center of inner _label maps to exact center of 720x1600
    assert hda.HeartSimpleApp._map_widget_point_to_device(dummy, inner, outer, 174, 346.5, 232, 462) == (360, 800)
    # Center of outer canvas (with letterbox padding) also maps to exact center (360, 800)
    assert hda.HeartSimpleApp._map_widget_point_to_device(dummy, outer, outer, 200, 375, 232, 462) == (360, 800)
    # Top-left of scaled image inside outer canvas maps to (0, 0)
    assert hda.HeartSimpleApp._map_widget_point_to_device(dummy, outer, outer, 26, 28.5, 232, 462) == (0, 0)
    # Bottom-right clamps cleanly inside [0..orig-1]
    assert hda.HeartSimpleApp._map_widget_point_to_device(dummy, outer, outer, 399, 749, 232, 462) == (719, 1599)

    # Test 100% DPI scaling
    monkeypatch.setattr(hda.ctk.ScalingTracker, "get_widget_scaling", staticmethod(lambda _w: 1.0))
    canvas_100 = _FakeWidget(232, 462)
    outer_100 = _FakeCTkLabel(232, 462, _FakeWidget(232, 462))
    assert hda.HeartSimpleApp._map_widget_point_to_device(dummy, canvas_100, outer_100, 116, 231, 232, 462) == (360, 800)


def test_avd_manager_hides_windows_console_no_detached():
    from pathlib import Path

    src = (Path(__file__).resolve().parents[1] / "core" / "avd_manager.py").read_text(encoding="utf-8")
    assert "DETACHED_PROCESS" not in src
    assert "CREATE_NO_WINDOW" in src
    assert "STARTF_USESHOWWINDOW" in src
    assert "wShowWindow = 0" in src
    assert "netsimd.exe" in src


def test_normalize_swipe_gesture_amplifies_short_mouse_swipes():
    import sys
    from pathlib import Path

    root = str(Path(__file__).resolve().parents[2])
    if root not in sys.path:
        sys.path.insert(0, root)
    import heart_desktop_app as hda

    norm = hda.HeartSimpleApp._normalize_swipe_gesture

    # User's exact short mid-screen upward drag (260, 602) -> (201, 429) on 720x1600
    sx1, sy1, sx2, sy2, dur = norm(720, 1600, 260, 602, 201, 429, 0.2)
    assert sx1 == sx2
    assert sy1 >= 1200
    assert sy2 <= 400
    assert 240 <= dur <= 360

    # Top-edge pull down -> notification shade
    sx1, sy1, sx2, sy2, dur = norm(720, 1600, 360, 120, 360, 320, 0.2)
    assert sx1 == sx2
    assert sy1 <= 64
    assert sy2 >= 1000
    assert 240 <= dur <= 360

    # Short horizontal swipe left -> >= 60% width
    sx1, sy1, sx2, sy2, dur = norm(720, 1600, 420, 800, 320, 810, 0.2)
    assert sy1 == sy2
    assert (sx1 - sx2) >= 440
    assert 240 <= dur <= 360


def test_is_emulator_serial_handles_tcp_loopback():
    from core.adb_client import ADBClient

    assert ADBClient.is_emulator_serial("emulator-5554") is True
    assert ADBClient.is_emulator_serial("127.0.0.1:5555") is True
    assert ADBClient.is_emulator_serial("localhost:5555") is True
    assert ADBClient.is_emulator_serial(None) is True
    assert ADBClient.is_emulator_serial("R58M123456A") is False
