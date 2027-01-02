import threading
import time
from typing import Optional, Dict, Any, List
from core.base import BaseStressor, injection
from core.adb_client import ADBClient
from core.chaos_proxy import LocalChaosProxy
from core.event_logger import EventLogger


class NetworkStressor(BaseStressor):
    """Controls network perturbations on AVDs (QEMU modem) and physical USB phones (local adb-reverse proxy)."""

    _BW_KBPS_MAP = {
        "gprs": 80,
        "gsm": 64,
        "edge": 250,
        "umts": 384,
        "hsdpa": 2000,
        "3g": 2000,
        "lte": 0,
        "full": 0,
    }

    def __init__(self, adb: ADBClient, logger: EventLogger):
        super().__init__(adb, logger, category="NETWORK_CHAOS")
        self._proxy: Optional[LocalChaosProxy] = None
        self._proxy_attached: bool = False
        self._loss_seed: Optional[int] = None
        self._original_proxy: Optional[str] = None      # the phone's own proxy, if it had one
        self._original_links: Optional[List[str]] = None  # a phone's [airplane, wifi, mobile data]
        # A profile timeline fires latency, loss and bandwidth concurrently; each one reads the
        # others' state to decide the interface routing, so they must not interleave.
        self._lock = threading.RLock()

    _THROTTLED_PROFILES = ("hsdpa", "edge", "gprs", "gsm", "umts")

    def _throttled(self) -> bool:
        """True while latency or a slow bandwidth profile is in force."""
        return (int(self.current_state.get("latency_ms", 0) or 0) > 0
                or self.current_state.get("speed_profile") in self._THROTTLED_PROFILES)

    def _refresh_active(self) -> None:
        st = self.current_state
        self.is_active = bool(st.get("mode", "normal") != "normal" or self._throttled()
                              or int(st.get("packet_loss_pct", 0) or 0) > 0 or st.get("dns_failure"))

    def _wifi_state(self) -> str:
        """The emulator console shapes the cellular link only, so Wi-Fi stays off while throttled;
        otherwise traffic would bypass the latency C1 reports as active."""
        return "disable" if self._is_emulator() and self._throttled() else "enable"

    def _is_emulator(self) -> bool:
        return not self.adb.is_simulated and ADBClient.is_emulator_serial(self.adb.device_id)

    def _sync_device_proxy(self) -> Optional[str]:
        """Attaches or detaches local TCP chaos proxy so non-rooted USB phones feel real network chaos.

        Returns why the device could not be attached, or None.
        """
        if self.adb.is_simulated:
            return None
        is_emu = self._is_emulator()
        latency = int(self.current_state.get("latency_ms", 0) or 0)
        bw_prof = str(self.current_state.get("speed_profile", "full")).lower()
        bw_kbps = int(self._BW_KBPS_MAP.get(bw_prof, 0))
        loss = int(self.current_state.get("packet_loss_pct", 0) or 0)
        dns_fail = bool(self.current_state.get("dns_failure", False))

        need_proxy = (not is_emu and (latency > 0 or bw_kbps > 0 or loss > 0 or dns_fail)) or (
            is_emu and (loss > 0 or dns_fail)
        )
        if need_proxy:
            if self._proxy is None:
                self._proxy = LocalChaosProxy()
            port = self._proxy.start()
            self._proxy.configure(
                latency_ms=(0 if is_emu else latency),
                bandwidth_kbps=(0 if is_emu else bw_kbps),
                loss_pct=loss,
                dns_failure=dns_fail,
                seed=self._loss_seed,   # only set by inject_packet_loss: other changes keep the sequence
            )
            if not self._proxy_attached:
                return self._attach_proxy(port)
        else:
            if self._proxy_attached:
                port = self._proxy.bound_port if self._proxy is not None else 8899
                self.adb.run_shell(f"settings put global http_proxy {self._original_proxy}" if self._original_proxy
                                   else "settings put global http_proxy :0; settings delete global http_proxy")
                self._original_proxy = None
                if port:
                    self.adb.run_cmd(f"reverse --remove tcp:{port}")
                self._proxy_attached = False
            if self._proxy is not None and self._proxy.is_running:
                self._proxy.stop()

        return None

    def _attach_proxy(self, port: int) -> Optional[str]:
        """Points the device at the chaos proxy and reads the setting back. Returns an error if it did not stick."""
        addr = f"127.0.0.1:{port}"
        self.adb.run_cmd(f"reverse tcp:{port} tcp:{port}")
        out = self.adb.run_shell("settings get global http_proxy; "
                                 f"settings put global http_proxy {addr}; settings get global http_proxy")
        lines = [ln.strip() for ln in (out or "").splitlines() if ln.strip()]
        if (lines and lines[-1] != addr) or (not lines and self._is_physical()):
            self.adb.run_cmd(f"reverse --remove tcp:{port}")
            self._proxy.stop()
            return self.rejection(out) or f"http_proxy not confirmed by the device (read back: {lines[-1:]})"
        before = lines[0] if len(lines) > 1 else "null"
        # A leftover 127.0.0.1 proxy is C1's own from a crashed run, never the user's.
        self._original_proxy = None if before in ("null", ":0") or before.startswith("127.0.0.1:") else before
        self._proxy_attached = True
        return None

    def _settle_fault(self, key: str, active: bool) -> Optional[str]:
        """Syncs the proxy for a fault; if the device refused, the fault is dropped from the state."""
        error = self._sync_device_proxy()
        if not (error and active):
            return None
        self.current_state.pop(key, None)
        self._refresh_active()
        return error

    def _remember_links(self) -> None:
        """Saves a phone's own airplane / Wi-Fi / mobile-data state before C1 first changes it."""
        if self._original_links is not None or not self._is_physical():
            return
        out = self.adb.run_shell("settings get global airplane_mode_on; settings get global wifi_on; "
                                 "settings get global mobile_data")
        vals = [ln.strip() for ln in (out or "").splitlines() if ln.strip()]
        if len(vals) == 3:
            self._original_links = vals

    def _restore_links(self) -> None:
        """Phone only: back to the user's own connectivity; untouched if C1 never changed it."""
        # A crashed run can leave the phone pointing at a dead proxy, i.e. without internet.
        self.adb.run_shell('case "$(settings get global http_proxy)" in 127.0.0.1:*) '
                           "settings put global http_proxy :0; settings delete global http_proxy;; esac")
        if self._original_links is not None:
            airplane, wifi, data = self._original_links
            self.adb.run_shell(
                f"cmd connectivity airplane-mode {'enable' if airplane == '1' else 'disable'}; "
                f"svc wifi {'disable' if wifi in ('0', '3') else 'enable'}; "
                f"svc data {'disable' if data == '0' else 'enable'}")
            self._original_links = None
        self.logger.record("NETWORK", "STATE_TRANSITION", {"mode": "normal"})

    def apply(self, **kwargs) -> bool:
        """Applies network perturbation scenario."""
        mode = kwargs.get("mode")
        speed = kwargs.get("speed")
        latency = kwargs.get("latency_ms")
        packet_loss = kwargs.get("packet_loss_pct")
        dns_fail = kwargs.get("dns_failure")

        if mode:
            self.set_mode(mode)
        if speed:
            self.set_bandwidth_profile(speed)
        if latency is not None:
            self.inject_latency(latency)
        if packet_loss is not None:
            self.inject_packet_loss(packet_loss)
        if dns_fail:
            self.simulate_dns_failure(True)
        return True

    @injection
    def set_mode(self, mode: str) -> None:
        """Modes: 'offline', 'wifi_only', 'data_only', 'normal' (with friendly aliases)."""
        aliases = {
            "wifi": "wifi_only",
            "4g": "data_only",
            "5g": "data_only",
            "lte": "data_only",
            "cellular": "data_only",
            "data": "data_only",
            "airplane": "offline",
        }
        norm_mode = aliases.get(str(mode).strip().lower(), str(mode).strip().lower())
        if norm_mode not in ("offline", "wifi_only", "data_only", "normal"):
            raise ValueError(f"Unknown network mode: {mode}")
        with self._lock:
            self._apply_mode(norm_mode)

    def _apply_mode(self, norm_mode: str) -> None:
        self._remember_links()
        self.current_state["mode"] = norm_mode
        self._refresh_active()

        if norm_mode == "offline":
            self.adb.run_shell("cmd connectivity airplane-mode enable; svc wifi disable; svc data disable")
        elif norm_mode == "wifi_only":
            self.adb.run_shell("cmd connectivity airplane-mode disable; svc wifi enable; svc data disable")
        elif norm_mode == "data_only":
            self.adb.run_shell("cmd connectivity airplane-mode disable; svc wifi disable; svc data enable")
        elif norm_mode == "normal":
            self.adb.run_shell(f"cmd connectivity airplane-mode disable; svc wifi {self._wifi_state()}; svc data enable")

        self.logger.record("NETWORK", "STATE_TRANSITION", {"mode": norm_mode})

    @injection
    def set_bandwidth_profile(self, profile: str = "edge") -> bool:
        """Sets network bandwidth profile: 'full', 'lte', 'hsdpa', 'umts', 'edge', 'gprs', 'gsm'."""
        clean_profile = profile.lower().strip()
        if clean_profile in ("3g", "hspa", "hsdpa"):
            clean_profile = "hsdpa"
        elif clean_profile in ("4g", "5g", "lte", "normal"):
            clean_profile = "lte"
        elif clean_profile in ("offline", "dead_zone"):
            self.set_mode("offline")
            return True
        elif clean_profile not in ["full", "lte", "hsdpa", "umts", "edge", "gprs", "gsm"]:
            clean_profile = "edge"

        with self._lock:
            if self.current_state.get("mode") == "offline":
                self.set_mode("normal")   # a bandwidth profile needs a link; log the reconnection
            return self._apply_bandwidth(clean_profile)

    @staticmethod
    def _console_status(reply: str) -> str:
        """An empty reply or KO means the emulator console did not carry out the command."""
        return "FAILED" if not reply or str(reply).lstrip().startswith("KO") else "APPLIED"

    def _apply_bandwidth(self, clean_profile: str) -> bool:
        self._remember_links()
        self.current_state["speed_profile"] = clean_profile
        self._refresh_active()
        is_emu = self._is_emulator()
        reply = "OK"

        if clean_profile in self._THROTTLED_PROFILES:
            if is_emu:
                self.adb.run_shell("cmd connectivity airplane-mode disable; svc wifi disable; svc data enable")
                reply = self.adb.run_emulator_cmd(f"network speed {clean_profile}")
        else:
            # Full bandwidth does not mean no latency: an injected delay stays in force.
            self.adb.run_shell(f"cmd connectivity airplane-mode disable; svc wifi {self._wifi_state()}; svc data enable")
            if is_emu:
                reply = self.adb.run_emulator_cmd("network speed full")

        error = self._settle_fault("speed_profile", clean_profile in self._THROTTLED_PROFILES)
        status = "FAILED" if error else self._console_status(reply)
        self.logger.record("NETWORK_THROTTLE", "BANDWIDTH_PROFILE_SET",
                           {"profile": clean_profile, **({"error": error} if error else {})}, status=status)
        return status == "APPLIED"

    @injection
    def inject_latency(self, latency_ms: int = 1200) -> bool:
        """Injects network latency delay (0ms - 10,000ms)."""
        with self._lock:
            return self._apply_latency(max(0, min(10_000, int(latency_ms))))

    def _apply_latency(self, latency_ms: int) -> bool:
        self.current_state["latency_ms"] = latency_ms
        self._refresh_active()

        if latency_ms >= 2000:
            delay_mode = "gprs"
        elif latency_ms >= 800:
            delay_mode = "edge"
        elif latency_ms >= 300:
            delay_mode = "umts"
        elif latency_ms > 0:
            delay_mode = "lte"
        else:
            delay_mode = "none"

        is_emu = self._is_emulator()
        reply = "OK"
        if is_emu:
            if latency_ms > 0:
                self.adb.run_shell("svc wifi disable; svc data enable")
                reply = self.adb.run_emulator_cmd(f"network delay {int(latency_ms)}")
            else:
                self.adb.run_shell(f"svc wifi {self._wifi_state()}")
                reply = self.adb.run_emulator_cmd("network delay none")

        error = self._settle_fault("latency_ms", latency_ms > 0)
        status = "FAILED" if error else self._console_status(reply)
        self.logger.record("NETWORK_LATENCY", "LATENCY_INJECTED", {
            "latency_ms": latency_ms,
            "delay_profile": delay_mode,
            **({"error": error} if error else {}),
        }, status=status)
        return status == "APPLIED"

    @injection
    def inject_packet_loss(self, loss_pct: int = 5, seed: Optional[int] = None) -> bool:
        """Emulates packet loss: each proxied request fails with probability loss_pct (0% - 100%).

        The drop sequence comes from a seeded RNG. The seed is logged, so a run can be repeated.
        """
        loss_pct = max(0, min(100, int(loss_pct)))
        if seed is None:
            seed = int(time.time())
        with self._lock:
            self.current_state["packet_loss_pct"] = loss_pct
            self._loss_seed = int(seed)
            self._refresh_active()
            error = self._settle_fault("packet_loss_pct", loss_pct > 0)
            self._loss_seed = None
        self.logger.record("NETWORK_PACKET_LOSS", "PACKET_LOSS_SIMULATED", {
            "loss_pct": loss_pct,
            "strategy": "INDEPENDENT_REQUEST_DROP",
            **({"seed": int(seed)} if loss_pct > 0 else {}),
            **({"error": error} if error else {}),
        }, status="FAILED" if error else "APPLIED")
        return error is None

    @injection
    def simulate_dns_failure(self, enabled: bool = True) -> bool:
        """Simulates DNS resolution failures or gateway timeouts."""
        with self._lock:
            self.current_state["dns_failure"] = enabled
            self._refresh_active()
            error = self._settle_fault("dns_failure", bool(enabled))
        self.logger.record("NETWORK_DNS", "DNS_RESOLUTION_FAILURE",
                           {"active": enabled, **({"error": error} if error else {})},
                           status="FAILED" if error else "APPLIED")
        return error is None

    @injection
    def simulate_handover(self, from_mode: str = "wifi_only", to_mode: str = "data_only", transition_delay_sec: float = 0.5) -> None:
        """Simulates abrupt handover between network interfaces (e.g. WiFi drop mid-transaction)."""
        self.logger.record("NETWORK_HANDOVER", "HANDOVER_INITIATED", {"from": from_mode, "to": to_mode})
        self.set_mode(from_mode)
        if transition_delay_sec > 0:
            time.sleep(transition_delay_sec)
        self.set_mode(to_mode)
        self.logger.record("NETWORK_HANDOVER", "HANDOVER_COMPLETED", {"active_interface": self.current_state.get("mode", to_mode)})

    @injection
    def revert(self) -> bool:
        """Restores baseline unthrottled network and detaches chaos proxy cleanly."""
        with self._lock:
            self.current_state.clear()
            self._sync_device_proxy()
            if self._is_physical():
                self._restore_links()
            else:
                self.set_mode("normal")
            if self._is_emulator():
                self.adb.run_emulator_cmd("network speed full")
                self.adb.run_emulator_cmd("network delay none")
            self.is_active = False
            self.current_state.clear()
        self.logger.record("NETWORK", "NETWORK_RESET_NOMINAL", {})
        return True
