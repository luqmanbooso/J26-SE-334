import os
import re
import time
from typing import Optional, Dict, Any, List
from core.adb_client import ADBClient
from core.event_logger import EventLogger
from core.scheduler import PerturbationScheduler
from core.profile_parser import ProfileParser
from core.telemetry_store import TelemetryStore
from stressors.system_stressor import SystemStressor
from stressors.network_stressor import NetworkStressor
from stressors.interruption_stressor import InterruptionStressor
from stressors.context_stressor import ContextStressor
from attribution_engine import EnvironmentAttributionEngine

class PerturbationOrchestrator:
    """Coordinates multi-factor environmental stressors, dynamic scheduling, and failure attribution."""

    def __init__(self, log_path: str = "perturbation_event_log.json", force_simulation: bool = False):
        self.adb = ADBClient(force_simulation=force_simulation)
        use_mem_db = force_simulation or ("pytest" in os.sys.modules) or bool(os.environ.get("PYTEST_CURRENT_TEST"))
        self.store = TelemetryStore(sqlite_path=":memory:") if use_mem_db else TelemetryStore()
        self.logger = EventLogger(
            log_path,
            latency_provider=self.adb.consume_latency_ms,
            store=self.store,
        )
        self.scheduler = PerturbationScheduler(logger=self.logger)

        self.system = SystemStressor(self.adb, self.logger)
        self.device = self.system  # Backward-compatible alias
        self.network = NetworkStressor(self.adb, self.logger)
        self.interruption = InterruptionStressor(self.adb, self.logger)
        self.context = ContextStressor(self.adb, self.logger)
        self.attribution_engine = EnvironmentAttributionEngine(perturbation_log_path=log_path)
        self.profiles_dir = os.path.join(os.path.dirname(__file__), "profiles")

    def apply_profile(self, profile: Dict[str, Any]) -> Dict[str, Any]:
        """Applies compound stress profile from frontend or test suite config."""
        start_t = time.time()
        validated = ProfileParser.validate_schema(profile)
        profile_name = validated.get("name", "Custom Perturbation Profile")
        print(f"\n[+] Applying Perturbation Profile: '{profile_name}'")

        # 1. Hardware Resource Knobs
        if "cpuStress" in validated:
            self.system.set_cpu_load(int(validated["cpuStress"]))
        if "ramStress" in validated:
            self.system.set_ram_pressure(int(validated["ramStress"]))
        if int(validated.get("diskIo", 0) or 0) > 0:
            self.system.inject_disk_io_bottleneck(max(10, int(validated["diskIo"]) // 2))
        if "thermalState" in validated and validated["thermalState"] != "None":
            self.system.set_thermal_state(validated["thermalState"])

        # 2. Network Perturbation Knobs
        if "latency" in validated:
            self.network.inject_latency(int(validated["latency"]))
        if "packetLoss" in validated:
            self.network.inject_packet_loss(int(validated["packetLoss"]))
        if validated.get("dnsFailure"):
            self.network.simulate_dns_failure(True)
        if "networkProfile" in validated:
            net_prof = validated["networkProfile"].lower()
            if "edge" in net_prof or "2g" in net_prof:
                self.network.set_bandwidth_profile("edge")
            elif "cellular dead zone" in net_prof or "offline" in net_prof:
                self.network.set_mode("offline")
            elif "4g" in net_prof:
                self.network.set_bandwidth_profile("lte")

        # 3. Interruption Triggers
        itype = validated.get("interruptionType", "")
        if "Call" in itype:
            self.interruption.trigger_incoming_call("15555215554")
        if "SMS" in itype or "Notification" in itype:
            self.interruption.send_sms_banner("One-Time Passcode: 882910")
        if "Low Battery" in itype:
            self.system.set_battery(level=3, unplugged=True)
        if "LMK" in itype:
            self.system.set_ram_pressure(95)
        if "Airplane" in itype:
            self.network.set_mode("offline")

        # 4. Context Knobs
        if validated.get("locale"):
            self.context.set_locale(validated["locale"], validated.get("localePackage") or None)

        # Fields the engine validates but has no injector for are reported, never silently dropped.
        unapplied = sorted(k for k in profile if k not in ProfileParser.KNOWN_FIELDS)
        if int(validated.get("interruptionFreq", 0) or 0) > 0:
            unapplied.append("interruptionFreq")

        injection_ms = round((time.time() - start_t) * 1000, 2)
        self.logger.record("ORCHESTRATOR", "PROFILE_APPLIED", {
            "profile_name": profile_name,
            "chaos_score": self.calculate_chaos_score(validated),
            **({"unapplied_fields": unapplied} if unapplied else {}),
        }, injection_latency_ms=injection_ms)
        return self.get_telemetry_snapshot()

    def load_profile_file(self, filepath: str) -> Dict[str, Any]:
        """Loads and applies profile from a YAML or JSON file."""
        parsed = ProfileParser.parse_file(filepath)
        return self.apply_profile(parsed)

    def list_templates(self) -> List[Dict[str, Any]]:
        """Lists pre-configured YAML stress scenario profiles."""
        if not os.path.exists(self.profiles_dir):
            return []
        templates = []
        for f in os.listdir(self.profiles_dir):
            if f.endswith((".yaml", ".yml")):
                path = os.path.join(self.profiles_dir, f)
                try:
                    data = ProfileParser.parse_file(path)
                    templates.append({
                        "filename": f,
                        "name": data.get("name", f),
                        "description": data.get("description", ""),
                        "profile": data
                    })
                except Exception as e:
                    pass
        return templates

    def calculate_chaos_score(self, profile: Dict[str, Any]) -> int:
        """Calculates aggregate environmental severity index (0 - 100)."""
        cpu = profile.get("cpuStress", 0)
        ram = profile.get("ramStress", 0)
        lat = min(profile.get("latency", 0), 2000)
        return int((cpu * 0.4) + (ram * 0.3) + (lat / 2000 * 30))

    def evaluate_signals(self, signals: Optional[Dict[str, float]] = None, package_name: Optional[str] = None) -> bool:
        """Adapts perturbation intensity according to runtime telemetry (FPS, Latency)."""
        if signals is None:
            sampled = self.sample_app_telemetry(package_name=package_name)
            signals = {
                "fps": sampled.get("fps") if sampled.get("fps") is not None else 60.0,
                "latency_ms": sampled.get("ui_delay_ms") if sampled.get("ui_delay_ms") is not None else 0.0,
                "cpu_pct": float(self.system.current_state.get("cpu_pct", 0.0)),
            }

        def _handle_escalation(escalation_type: str):
            if escalation_type == "HARDWARE_ESCALATION":
                self.system.set_cpu_load(95)
            elif escalation_type == "NETWORK_ESCALATION":
                self.network.inject_packet_loss(12)

        return self.scheduler.evaluate_performance_signals(signals, on_escalate=_handle_escalation)

    def sample_app_telemetry(self, package_name: Optional[str] = None) -> Dict[str, Any]:
        """Samples live Android app responsiveness telemetry (FR-C1-07): UI frame jank, p95 delay, ANR & logcat errors."""
        now_ms = int(time.time() * 1000)
        if self.adb.is_simulated:
            return {
                "timestamp": now_ms,
                "available": False,
                "mode": "simulated",
                "package_name": package_name,
                "app_alive": None,
                "fps": None,
                "jank_pct": None,
                "ui_delay_ms": None,
                "latency_ms": None,
                "frame_drops": 0,
                "anr_flag": False,
                "error_count": 0,
            }

        pkg = (package_name or "").strip()
        jank_pct: Optional[float] = None
        frame_drops = 0
        fps: Optional[float] = None
        ui_delay_ms: Optional[float] = None

        t0 = time.perf_counter()
        app_alive: Optional[bool] = None
        if pkg:
            app_alive = bool(self.adb.run_shell(f"pidof {pkg}").strip())
            gfx_out = self.adb.run_shell(f"dumpsys gfxinfo {pkg}") if app_alive else ""
            if app_alive and "Janky frames" not in gfx_out:
                # Under heavy stress the app may not have rendered yet; give it one more chance.
                time.sleep(1.0)
                gfx_out = self.adb.run_shell(f"dumpsys gfxinfo {pkg}")
            m_total = re.search(r"Total frames rendered:\s+(\d+)", gfx_out)
            m_jank = re.search(r"Janky frames:\s+(\d+)\s+\(([\d\.]+)%\)", gfx_out)
            m_p95 = re.search(r"95th percentile:\s+(\d+)ms", gfx_out)
            if m_jank:
                frame_drops = int(m_jank.group(1))
                jank_pct = float(m_jank.group(2))
                total_frames = int(m_total.group(1)) if m_total else max(1, frame_drops)
                if total_frames > 0:
                    fps = round(max(10.0, 60.0 * (1.0 - (jank_pct / 100.0))), 2)
            if m_p95:
                ui_delay_ms = float(m_p95.group(1))

        if ui_delay_ms is None and app_alive is not False:
            ui_delay_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        log_out = self.adb.run_shell("logcat -d -t 50 *:E")
        relevant_lines = [
            ln for ln in log_out.splitlines()
            if ("FATAL EXCEPTION" in ln or "ANR in" in ln or "AndroidRuntime" in ln or (pkg and pkg in ln))
        ]
        anr_flag = any(("ANR in" in ln or "isn't responding" in ln) for ln in relevant_lines)
        error_count = sum(1 for ln in relevant_lines if "FATAL EXCEPTION" in ln or "AndroidRuntime" in ln or "ANR in" in ln)

        return {
            "timestamp": now_ms,
            "available": True,
            "mode": "live_device",
            "package_name": pkg or None,
            # False = the app process is gone (e.g. killed by LMK under memory pressure):
            # a failure in itself, reported instead of silently returning no frame stats.
            "app_alive": app_alive,
            "fps": fps,
            "jank_pct": jank_pct,
            "ui_delay_ms": ui_delay_ms,
            "latency_ms": ui_delay_ms,
            "frame_drops": frame_drops,
            "anr_flag": anr_flag,
            "error_count": error_count,
        }

    def get_telemetry_snapshot(self) -> Dict[str, Any]:
        """Gathers real-time performance and environmental telemetry."""
        dev_info = self.adb.get_device_info()
        return {
            "timestamp_ms": int(time.time() * 1000),
            "device": dev_info,
            "system_state": self.system.get_state(),
            "network_state": self.network.get_state(),
            "context_state": self.context.get_state(),
            "interruption_state": self.interruption.get_state(),
            "event_count": len(self.logger.events),
            "performance": self.logger.get_performance_summary()
        }

    def get_action_registry(self) -> Dict[str, Any]:
        """Maps timeline action keys to bound stressor callables."""
        return {
            "cpu": self.system.set_cpu_load,
            "ram": self.system.set_ram_pressure,
            "disk_io": self.system.inject_disk_io_bottleneck,
            "battery": self.system.set_battery,
            "thermal": self.system.set_thermal_state,
            "latency": self.network.inject_latency,
            "packet_loss": self.network.inject_packet_loss,
            "dns_fail": self.network.simulate_dns_failure,
            "bandwidth": self.network.set_bandwidth_profile,
            "network_mode": self.network.set_mode,
            "call": self.interruption.trigger_incoming_call,
            "sms": self.interruption.send_sms_banner,
            "orientation": self.context.set_orientation,
            "dark_mode": self.context.set_dark_mode,
            "font_scale": self.context.set_font_scale,
            "brightness": self.context.set_brightness,
            "locale": self.context.set_locale,
            "gps": self.context.set_gps_location,
            "background": self.interruption.background_app,
            "doze": self.interruption.trigger_doze_mode,
        }

    def run_profile_timeline(self, profile: Dict[str, Any]) -> Dict[str, Any]:
        """Compiles a YAML/JSON stress profile into an asyncio timeline and dispatches it."""
        timeline = ProfileParser.compile_timeline(profile)
        dispatch_log = self.scheduler.run_timeline(timeline, action_registry=self.get_action_registry())
        return {
            "timeline_steps": len(timeline),
            "dispatched": dispatch_log,
            "telemetry": self.get_telemetry_snapshot(),
        }

    def correlate_failures(self, failures: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Generates failure attribution report from recorded perturbation event stream."""
        report = self.attribution_engine.correlate(failures, self.logger.events)
        self.attribution_engine.export_report(report)
        try:
            self.store.insert_attribution_report(report)
        except Exception:
            pass
        return report

    def reset_all(self) -> None:
        """Restores device, network, context, and interruption states back to nominal baseline."""
        print("\n[+] Resetting all environmental stressors back to baseline...")
        self.system.revert()
        self.network.revert()
        self.interruption.revert()
        self.context.revert()
        self.scheduler.reset()
        self.logger.record("SYSTEM", "ENVIRONMENT_FULL_RESET", {})
        self.logger.save()
