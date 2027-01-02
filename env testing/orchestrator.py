import os
import re
import threading
import time
from collections import deque
from typing import Optional, Dict, Any, List
from core.adb_client import ADBClient
from core.event_logger import EventLogger
from core.scheduler import PerturbationScheduler
from core.profile_parser import ProfileParser
from core.failure_reader import read_app_failures, to_attribution_input
from core.telemetry_store import TelemetryStore
from stressors.system_stressor import SystemStressor
from stressors.network_stressor import NetworkStressor
from stressors.interruption_stressor import InterruptionStressor
from stressors.context_stressor import ContextStressor
from attribution_engine import EnvironmentAttributionEngine

class PerturbationOrchestrator:
    """Coordinates multi-factor environmental stressors, dynamic scheduling, and failure attribution."""

    # FR-C1-08: the app monitor never samples faster than this. One sample (a single adb round
    # trip running dumpsys gfxinfo + logcat) measured 85-215 ms on a Pixel 9 Pro AVD, so 2 s keeps
    # C1's polling under 10% of the interval (see measure_overhead.py / results/overhead_report.json).
    MIN_MONITOR_INTERVAL_SEC = 2.0
    # Adaptive guard: if a sample gets slower (a loaded device), the interval stretches so that
    # sampling never occupies more than this share of wall time.
    MAX_MONITOR_DUTY = 0.10
    MONITOR_HISTORY = 600
    # A window with fewer frames has no meaningful percentile (e.g. one frame after an idle gap
    # lands in gfxinfo's 4950 ms overflow bucket), so its frame metrics are reported as None.
    MIN_WINDOW_FRAMES = 10
    _SEP = "__HRT_SEP__"

    def __init__(self, log_path: str = "perturbation_event_log.json", force_simulation: bool = False,
                 device_id: Optional[str] = None):
        self.adb = ADBClient(device_id=device_id, force_simulation=force_simulation)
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
        self.interruption.pulse_handlers.update({
            "trim": self._pulse_trim, "battery": self._pulse_low_battery, "airplane": self._pulse_airplane,
            "rotate": lambda hold: self._pulse_context(hold, self.context.set_orientation, "landscape", "portrait"),
            "dark": lambda hold: self._pulse_context(hold, self.context.set_dark_mode, True, False),
            "font": lambda hold: self._pulse_context(hold, self.context.set_font_scale, 1.3, 1.0),
        })
        self.attribution_engine = EnvironmentAttributionEngine(perturbation_log_path=log_path)
        self.profiles_dir = os.path.join(os.path.dirname(__file__), "profiles")
        self._monitor_thread: Optional[threading.Thread] = None
        self._monitor_stop = threading.Event()
        self._monitor_samples: deque = deque(maxlen=self.MONITOR_HISTORY)
        self._monitor_cfg: Dict[str, Any] = {}
        self._logcat_since: Optional[str] = None
        self._gfx_prev: Dict[str, Dict[str, Any]] = {}

    # Pulses for the interruption schedule (interruptionFreq) that need the other stressors.
    def _pulse_trim(self, hold_sec: float) -> None:
        """LMK-style pressure spike: a critical trim-memory signal to the app in the foreground."""
        self.system.inject_memory_pressure("RUNNING_CRITICAL", self.interruption._foreground_package())

    def _pulse_low_battery(self, hold_sec: float) -> None:
        """Drops the battery from 20% to 4%, crossing Android's low-battery warning threshold."""
        self.system.set_battery(level=20, unplugged=True)
        time.sleep(min(1.0, hold_sec))
        self.system.set_battery(level=4, unplugged=True)

    @staticmethod
    def _pulse_context(hold_sec: float, change: Any, to: Any, back: Any) -> None:
        """A configuration change for hold_sec, then back. Android recreates the activity each time."""
        change(to)
        time.sleep(hold_sec)
        change(back)

    def _pulse_airplane(self, hold_sec: float) -> None:
        """Connectivity drop for hold_sec, then back to the network mode that was active before."""
        previous = self.network.current_state.get("mode", "normal")
        self.network.set_mode("offline")
        time.sleep(hold_sec)
        self.network.set_mode(previous if previous != "offline" else "normal")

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
            # The trim signal has to reach the app under test, which is the one in front.
            self.system.set_ram_pressure(int(validated["ramStress"]), self.interruption._foreground_package())
        if int(validated.get("diskIo", 0) or 0) > 0:
            self.system.inject_disk_io_bottleneck(max(10, int(validated["diskIo"]) // 2))
        if "thermalState" in validated and validated["thermalState"] != "None":
            self.system.set_thermal_state(validated["thermalState"])

        # 2. Network Perturbation Knobs
        refused: List[str] = []   # knobs the device rejected
        if "latency" in validated and self.network.inject_latency(int(validated["latency"])) is False:
            refused.append("latency")
        if "packetLoss" in validated and self.network.inject_packet_loss(
                int(validated["packetLoss"]), seed=validated.get("seed")) is False:
            refused.append("packetLoss")
        if validated.get("dnsFailure") and self.network.simulate_dns_failure(True) is False:
            refused.append("dnsFailure")
        net = ProfileParser.resolve_network_profile(validated["networkProfile"])
        if net and self.get_action_registry()[net[0]](**net[1]) is False:
            refused.append("networkProfile")

        # 3. Interruption Triggers
        itype = validated.get("interruptionType", "")
        freq = int(validated.get("interruptionFreq", 0) or 0)
        sched_kinds = InterruptionStressor.schedule_kinds(itype) if freq > 0 else []
        if sched_kinds:
            # interruptionFreq = interruptions per minute; the schedule fires them repeatedly in
            # place of the one-shot triggers below.
            self.interruption.start_interruption_schedule(sched_kinds, per_minute=freq, seed=validated.get("seed"))
        elif "Call" in itype:
            self.interruption.trigger_incoming_call("15555215554")
        if not sched_kinds:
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
        if freq > 0 and not sched_kinds:   # e.g. interruptionType "None": nothing to repeat
            unapplied.append("interruptionFreq")
        if not ProfileParser.is_known_network_profile(validated["networkProfile"]):
            unapplied.append("networkProfile")

        injection_ms = round((time.time() - start_t) * 1000, 2)
        self.logger.record("ORCHESTRATOR", "PROFILE_APPLIED", {
            "profile_name": profile_name,
            "chaos_score": self.calculate_chaos_score(validated),
            **({"unapplied_fields": unapplied} if unapplied else {}),
            **({"refused_by_device": refused} if refused else {}),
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
            signals = {     # unmeasured values are neutral here: they must not trigger an escalation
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

    def sample_app_telemetry(self, package_name: Optional[str] = None, window: bool = False) -> Dict[str, Any]:
        """Samples live Android app responsiveness telemetry (FR-C1-07): UI frame jank, p95 delay, ANR & logcat errors.

        window=False: frame stats accumulated since the app started.
        window=True: stats for the interval since the previous windowed sample of this package,
        from the difference of gfxinfo's cumulative counters and frame-time histogram (counters
        are never reset, so other readers are unaffected), with logcat read only from the
        previous sample's device time. One adb round trip per sample.
        """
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
                "frames_rendered": 0,
                "anr_flag": False,
                "error_count": 0,
                "window": window,
                "sample_cost_ms": 0.0,
            }

        pkg = (package_name or "").strip()
        if window and pkg:
            return self._sample_window(pkg, now_ms)
        jank_pct: Optional[float] = None
        frame_drops = 0
        fps: Optional[float] = None
        ui_delay_ms: Optional[float] = None

        t0 = time.perf_counter()
        total_frames = 0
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
                if total_frames > 0:  # fps approximated from the janky-frame share of a 60 Hz budget
                    fps = round(max(10.0, 60.0 * (1.0 - (jank_pct / 100.0))), 2)
            if m_p95:
                ui_delay_ms = float(m_p95.group(1))
        # ui_delay_ms stays None when the app drew no frames: the old fallback reported the
        # duration of C1's own adb call as UI latency, mixing C1 overhead into the app metric.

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
            "frames_rendered": total_frames,
            "anr_flag": anr_flag,
            "error_count": error_count,
            "window": window,
            "sample_cost_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    @staticmethod
    def _parse_gfx(out: str) -> Dict[str, Any]:
        total = re.search(r"Total frames rendered:\s+(\d+)", out)
        janky = re.search(r"Janky frames:\s+(\d+)", out)
        hist_line = re.search(r"HISTOGRAM:(.*)", out)
        hist: Dict[int, int] = {}
        if hist_line:
            for ms, n in re.findall(r"(\d+)ms=(\d+)", hist_line.group(1)):
                hist[int(ms)] = int(n)
        return {"total": int(total.group(1)) if total else None,
                "janky": int(janky.group(1)) if janky else None, "hist": hist}

    @staticmethod
    def _hist_percentile(hist: Dict[int, int], q: float) -> Optional[float]:
        n = sum(hist.values())
        if n <= 0:
            return None
        rank, seen = q * n, 0
        for ms in sorted(hist):
            seen += hist[ms]
            if seen >= rank:
                return float(ms)
        return float(max(hist))

    @staticmethod
    def _relevant_log_lines(log_out: str, pkg: str) -> List[str]:
        return [ln for ln in log_out.splitlines()
                if "FATAL EXCEPTION" in ln or "ANR in" in ln or "AndroidRuntime" in ln or (pkg and pkg in ln)]

    def _sample_window(self, pkg: str, now_ms: int) -> Dict[str, Any]:
        """One windowed sample: pid, gfxinfo counters + histogram, device time, new logcat errors."""
        t0 = time.perf_counter()
        sep = self._SEP
        since = self._logcat_since
        cmd = (f"pidof {pkg}; echo {sep}; "
               f"dumpsys gfxinfo {pkg} | grep -E '^(Total frames rendered|Janky frames:|HISTOGRAM)'; echo {sep}; "
               f"date +%s.%N; echo {sep}; "
               + (f"logcat -d -t '{since}' '*:E'" if since else "true"))
        parts = (self.adb.run_shell(cmd) or "").split(sep)
        while len(parts) < 4:
            parts.append("")
        pid = parts[0].strip().split()[0] if parts[0].strip() else ""
        gfx = self._parse_gfx(parts[1])
        self._logcat_since = parts[2].strip()[:14] or since
        log_lines = self._relevant_log_lines(parts[3], pkg) if since else []

        prev = self._gfx_prev.get(pkg)
        frames = janky = None
        hist: Dict[int, int] = {}
        if pid and gfx["total"] is not None:
            if prev and prev["pid"] == pid and gfx["total"] >= prev["total"]:
                frames = gfx["total"] - prev["total"]
                janky = (gfx["janky"] or 0) - (prev["janky"] or 0)
                hist = {ms: n - prev["hist"].get(ms, 0) for ms, n in gfx["hist"].items()}
            elif prev:  # process restarted inside the window: everything it drew is new
                frames, janky, hist = gfx["total"], gfx["janky"] or 0, dict(gfx["hist"])
            self._gfx_prev[pkg] = {"pid": pid, **gfx}
        elif not pid:
            self._gfx_prev.pop(pkg, None)

        enough = frames is not None and frames >= self.MIN_WINDOW_FRAMES
        jank_pct = round(100.0 * janky / frames, 2) if enough and frames else None
        anr_flag = any("ANR in" in ln or "isn't responding" in ln for ln in log_lines)
        return {
            "timestamp": now_ms,
            "available": True,
            "mode": "live_device",
            "package_name": pkg,
            "app_alive": bool(pid),
            "fps": round(max(10.0, 60.0 * (1.0 - jank_pct / 100.0)), 2) if jank_pct is not None else None,
            "jank_pct": jank_pct,
            "ui_delay_ms": self._hist_percentile(hist, 0.95) if enough else None,
            "latency_ms": self._hist_percentile(hist, 0.95) if enough else None,
            "p50_frame_ms": self._hist_percentile(hist, 0.50) if enough else None,
            "frame_drops": janky if janky is not None else 0,
            "frames_rendered": frames or 0,
            "anr_flag": anr_flag,
            "error_count": sum(1 for ln in log_lines if "FATAL EXCEPTION" in ln or "AndroidRuntime" in ln or "ANR in" in ln),
            "window": True,
            "sample_cost_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    # ------------------------------------------------------------------ FR-C1-07 monitor
    def start_app_monitor(self, package_name: str, interval_sec: float = 2.0) -> Dict[str, Any]:
        """Samples app telemetry every interval in the background and writes each sample to the
        environment timeline (category APP_TELEMETRY), next to the perturbations that caused it.

        Samples with an ANR, a dead process or new fatal errors are recorded with status
        FAILURE_SIGNAL so failures_from_monitor() can feed them straight into attribution.
        """
        self.stop_app_monitor()
        interval = max(self.MIN_MONITOR_INTERVAL_SEC, float(interval_sec))
        self._monitor_cfg = {"package": package_name, "interval_sec": interval, "started_ms": int(time.time() * 1000)}
        self._monitor_samples.clear()
        self._logcat_since = None
        self._gfx_prev.pop(package_name, None)
        self._monitor_stop.clear()
        t_start = time.monotonic()
        prime = self.sample_app_telemetry(package_name, window=True)  # prime the window (discard)
        prime_cost_s = (prime.get("sample_cost_ms") or 0.0) / 1000.0
        self._monitor_cfg["prime_cost_ms"] = round(prime_cost_s * 1000.0, 1)
        costs = [prime_cost_s]       # every sample taken, the priming one included

        def _next_wait() -> float:
            return self._monitor_wait(interval, costs, time.monotonic() - t_start)

        first_wait = _next_wait()

        def _loop():
            wait = first_wait
            while not self._monitor_stop.wait(wait):
                try:
                    s = self.sample_app_telemetry(package_name, window=True)
                except Exception as exc:  # keep monitoring through transient adb errors
                    s = {"timestamp": int(time.time() * 1000), "available": False, "error": str(exc)}
                cost_s = (s.get("sample_cost_ms") or 0.0) / 1000.0
                costs.append(cost_s)
                wait = _next_wait()
                s["next_wait_sec"] = round(wait, 3)
                self._monitor_cfg["effective_interval_sec"] = round(wait + cost_s, 3)
                self._monitor_samples.append(s)
                failure = s.get("anr_flag") or s.get("app_alive") is False or (s.get("error_count") or 0) > 0
                self.logger.record("APP_TELEMETRY", "APP_RESPONSE_SAMPLE", {
                    k: s.get(k) for k in ("package_name", "app_alive", "fps", "jank_pct", "ui_delay_ms",
                                          "frame_drops", "frames_rendered", "anr_flag", "error_count", "sample_cost_ms")
                }, status="FAILURE_SIGNAL" if failure else "OBSERVED")

        self._monitor_thread = threading.Thread(target=_loop, daemon=True, name="c1-app-monitor")
        self._monitor_thread.start()
        self.logger.record("APP_TELEMETRY", "MONITOR_STARTED", dict(self._monitor_cfg))
        return self.get_app_monitor()

    @classmethod
    def _monitor_wait(cls, interval: float, costs: List[float], elapsed: float) -> float:
        """Seconds to wait before the next sample so that sampling stays within MAX_MONITOR_DUTY.

        The next sample is budgeted at 1.5 x the slowest of the last five, because basing the wait on
        the previous cost alone broke the cap whenever the next sample was slower. The cap holds both
        for this gap and for the whole time since the monitor started, unless a sample is slower still.
        """
        expected = 1.5 * max(costs[-5:])
        gap = expected / cls.MAX_MONITOR_DUTY - expected
        total = (sum(costs) + expected) / cls.MAX_MONITOR_DUTY - expected - elapsed
        return max(interval, gap, total)

    def stop_app_monitor(self) -> Dict[str, Any]:
        running = self._monitor_thread is not None and self._monitor_thread.is_alive()
        self._monitor_stop.set()
        if self._monitor_thread is not None:
            self._monitor_thread.join(timeout=15)
        self._monitor_thread = None
        if running:
            self.logger.record("APP_TELEMETRY", "MONITOR_STOPPED", {"samples": len(self._monitor_samples)})
        return self.get_app_monitor()

    def get_app_monitor(self, limit: int = 60) -> Dict[str, Any]:
        samples = list(self._monitor_samples)
        return {
            "running": self._monitor_thread is not None and self._monitor_thread.is_alive(),
            **self._monitor_cfg,
            "sample_count": len(samples),
            "latest": samples[-1] if samples else None,
            "samples": samples[-max(0, int(limit)):] if limit else [],
        }

    def failures_from_monitor(self) -> List[Dict[str, Any]]:
        """Turns monitor FAILURE_SIGNAL samples into failure records for correlate_failures()."""
        failures = []
        for i, s in enumerate(self._monitor_samples):
            if s.get("app_alive") is False:
                ftype, desc = "CRASH_LMK", "App process not running (killed or crashed) during monitoring"
            elif s.get("anr_flag"):
                ftype, desc = "ANR", "Application Not Responding reported in logcat"
            elif (s.get("error_count") or 0) > 0:
                ftype, desc = "CRASH_RUNTIME", f"{s['error_count']} fatal/runtime error line(s) in logcat"
            else:
                continue
            failures.append({
                "id": f"MON_{i}", "type": ftype, "description": desc,
                "component": s.get("package_name") or "app", "epoch_ms": s.get("timestamp"),
            })
        return failures

    # ------------------------------------------------------------------ FR-C1-05 named steps
    def arm_profile(self, profile: Dict[str, Any]) -> Dict[str, Any]:
        """Binds a profile's step-tagged actions to named test steps instead of wall-clock offsets.

        Entries tagged IMMEDIATE run now; every other step (PRE_INPUT, MID_TRANSACTION, CHECKOUT,
        ...) waits until the test calls trigger_step(<step>). Offsets within a step become delays
        relative to the first action of that step.
        """
        timeline = ProfileParser.compile_timeline(profile)
        registry = self.get_action_registry()
        immediate, unknown = [], []
        by_step: Dict[str, List[Dict[str, Any]]] = {}
        for entry in timeline:
            if entry["action"] not in registry:
                unknown.append(entry["action"])
                continue
            by_step.setdefault(str(entry.get("step", "IMMEDIATE")).upper(), []).append(entry)
        for step, entries in by_step.items():
            if step == "IMMEDIATE":
                immediate.extend(entries)
                continue
            base = min(e["offset_ms"] for e in entries)
            for e in entries:
                self.scheduler.register_step_hook(step, registry[e["action"]], e["params"],
                                                  delay_sec=(e["offset_ms"] - base) / 1000.0, name=e["action"])
        dispatched = self.scheduler.run_timeline(immediate, action_registry=registry) if immediate else []
        armed = self.scheduler.armed_steps()
        self.logger.record("ORCHESTRATOR", "PROFILE_ARMED", {
            "profile_name": profile.get("name", "Custom Perturbation Profile"),
            "armed_steps": {s: [h["action"] for h in hooks] for s, hooks in armed.items()},
            **({"unknown_actions": unknown} if unknown else {}),
        })
        return {"armed_steps": armed, "immediate": dispatched, "unknown_actions": unknown}

    def trigger_step(self, step: str, context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Called by the test (C2/C4 runner) when it reaches a named step; fires that step's armed hooks."""
        t0 = time.perf_counter()
        fired = self.scheduler.trigger_step_detailed(step, context)
        elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
        summary = [{k: f[k] for k in ("action", "params", "status", "dispatch_ms")} for f in fired]
        self.logger.record("SCHEDULER", "STEP_HOOK_FIRED", {"step": step.upper(), "fired": summary},
                           injection_latency_ms=elapsed)
        return {"step": step.upper(), "fired": summary, "elapsed_ms": elapsed}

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
            "interruption_schedule": self.interruption.start_interruption_schedule,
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

    def collect_app_failures(self, package_name: str, since_epoch_ms: Optional[int] = None) -> List[Dict[str, Any]]:
        """Crashes and ANRs of an app from the device log, stamped with the time they happened,
        ready for correlate_failures(). Empty when there were none or no device is attached."""
        return to_attribution_input(read_app_failures(self.adb, package_name, since_epoch_ms), package_name)

    def event_ids_in_effect(self, at_epoch_ms: Optional[int] = None) -> List[str]:
        """Ids of the perturbations in effect at a moment (now by default). C2 and C3 attach them to
        an action and its screenshot, so a finding can be traced to what C1 was doing."""
        at = int(time.time() * 1000) if at_epoch_ms is None else int(at_epoch_ms)
        return [e["event_id"] for e in self.attribution_engine.events_in_effect(list(self.logger.events), at)
                if e.get("event_id")]

    # What a hint of a c4.journey/1 seed can name -> (timeline action, its defaults, {its parameter: the
    # logged one}). C4's own rules name a family, C1's attribution the action it logged.
    _HINT_ACTIONS = {
        "NETWORK": ("latency", {"latency_ms": 1500}, {}),
        "MEMORY": ("ram", {"pressure_pct": 85}, {}),
        "CPU": ("cpu", {"target_pct": 90}, {}),
        "BATTERY_THERMAL": ("thermal", {"state": "Critical"}, {}),
        "LATENCY_INJECTED": ("latency", {}, {"latency_ms": "latency_ms"}),
        "PACKET_LOSS_SIMULATED": ("packet_loss", {}, {"loss_pct": "loss_pct", "seed": "seed"}),
        "DNS_RESOLUTION_FAILURE": ("dns_fail", {"enabled": True}, {}),
        "BANDWIDTH_PROFILE_SET": ("bandwidth", {}, {"profile": "profile"}),
        "STATE_TRANSITION": ("network_mode", {}, {"mode": "mode"}),
        "CPU_LOAD_INJECTED": ("cpu", {}, {"target_pct": "target_cpu_pct"}),
        "LMK_MEMORY_PRESSURE": ("ram", {}, {"pressure_pct": "ram_pct"}),
        "DISK_IO_BOTTLENECK": ("disk_io", {}, {"duration_mb": "bytes_mb"}),
        "BATTERY_PRESSURE": ("battery", {}, {"level": "level", "unplugged": "unplugged"}),
        "THERMAL_THROTTLE_PROFILE": ("thermal", {}, {"state": "state"}),
        "INCOMING_CALL_RINGING": ("call", {}, {"phone_number": "number"}),
        "APP_BACKGROUNDED": ("background", {"duration_sec": 3.0}, {}),
        "APP_RESUMED": ("background", {"duration_sec": 3.0}, {}),       # coming back needs leaving first
        "ORIENTATION_CHANGED": ("orientation", {}, {"mode": "mode"}),
        "DARK_MODE_TOGGLED": ("dark_mode", {}, {"enabled": "dark_mode"}),
        "FONT_SCALE_CHANGED": ("font_scale", {}, {"scale": "font_scale"}),
    }

    def arm_journey(self, journey: Dict[str, Any], package_name: Optional[str] = None) -> Dict[str, Any]:
        """Arms the perturbation hints of a c4.journey/1 document on its steps.

        The test fires each one with trigger_step("STEP_<index>"). A hint C1 cannot repeat (unknown
        name, or a logged action without the parameters it was logged with) is returned under
        "ignored", never guessed."""
        registry = self.get_action_registry()
        armed, ignored = [], []
        for hint in (journey.get("seed") or {}).get("perturbation_hints") or []:
            stressor = str(hint.get("stressor") or "")
            logged = hint.get("params") or {}
            action, defaults, names = self._HINT_ACTIONS.get(stressor.upper(), (None, {}, {}))
            params = {**defaults, **{ours: logged[theirs] for ours, theirs in names.items() if theirs in logged}}
            if action is None or (names and not params):
                ignored.append(stressor)
                continue
            if action == "background":
                params["package_name"] = package_name
            step = f"STEP_{int(hint.get('step_index') or 0)}"
            self.scheduler.register_step_hook(step, registry[action], params, name=action)
            armed.append({"step": step, "action": action, "params": params, "hint": stressor,
                          "basis": hint.get("basis", "heuristic")})
        self.logger.record("ORCHESTRATOR", "JOURNEY_ARMED", {
            "journey_id": journey.get("journey_id"), "armed": armed, **({"ignored": ignored} if ignored else {})})
        return {"armed": armed, "ignored": ignored}

    def correlate_failures(self, failures: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Generates failure attribution report from recorded perturbation event stream."""
        report = self.attribution_engine.correlate(failures, self.logger.events)
        self.attribution_engine.export_report(report)
        try:
            self.store.insert_attribution_report(report)
        except Exception:
            pass
        return report

    def run_stress_scenario(self, package_name: str, stress: Dict[str, Any], events: int = 60,
                            seed: int = 4242) -> Dict[str, Any]:
        """Tries one stress scenario on an installed app and reports what was actually observed.

        Launches the app, applies the stressors, explores it with a seeded Monkey, then reads the
        app's crashes and ANRs from logcat and attributes them. outcome is FAILURE_OBSERVED,
        NO_FAILURE_OBSERVED, APP_NOT_INSTALLED or SIMULATED (no device: nothing can be observed).
        """
        result: Dict[str, Any] = {"outcome": "SIMULATED", "failures": [], "attribution": None, "injection_latency_ms": None}
        live = not self.adb.is_simulated
        if live and "package:" not in self.adb.run_shell(f"pm path {package_name}"):
            return {**result, "outcome": "APP_NOT_INSTALLED"}
        self.reset_all()
        since_ms = int(time.time() * 1000)
        if live:
            self.adb.launch_app(package_name)
            time.sleep(2.0)

        t0 = time.perf_counter()
        if "battery_level" in stress:
            self.system.set_battery(stress["battery_level"], stress.get("unplugged", True))
        if "latency_ms" in stress:
            self.network.inject_latency(stress["latency_ms"])
        if "bandwidth" in stress:
            self.network.set_bandwidth_profile(stress["bandwidth"])
        if "packet_loss" in stress:
            self.network.inject_packet_loss(stress["packet_loss"], seed=seed)
        if "ram_stress" in stress:
            self.system.set_ram_pressure(stress["ram_stress"], package_name)
        if "cpu_stress" in stress:
            self.system.set_cpu_load(stress["cpu_stress"])
        if "thermal_level" in stress:
            self.system.set_thermal_state(stress["thermal_level"])
        if "phone_number" in stress:
            self.interruption.trigger_incoming_call(stress["phone_number"])
        result["injection_latency_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)

        if live:
            try:
                self.adb.run_shell(ADBClient.keep_rotation_lock(
                    f"timeout 40 monkey -p {package_name} -s {int(seed)} --throttle 120 --pct-syskeys 0 "
                    f"--ignore-crashes --ignore-timeouts -v {int(events)} >/dev/null 2>&1"))
                failures = read_app_failures(self.adb, package_name, since_ms)
                result["failures"] = failures
                result["outcome"] = "FAILURE_OBSERVED" if failures else "NO_FAILURE_OBSERVED"
                if failures:
                    result["attribution"] = self.correlate_failures(to_attribution_input(failures, package_name))
            finally:
                self.reset_all()
        return result

    def reset_all(self) -> None:
        """Restores device, network, context, and interruption states back to nominal baseline."""
        print("\n[+] Resetting all environmental stressors back to baseline...")
        self.system.revert()
        self.network.revert()
        self.interruption.revert()
        self.context.revert()
        self.scheduler.reset()  # also disarms profile step hooks; the app monitor keeps running
        self.logger.record("SYSTEM", "ENVIRONMENT_FULL_RESET", {})
        self.logger.save()
