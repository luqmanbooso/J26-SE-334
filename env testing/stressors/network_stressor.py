import time
from typing import Optional, Dict, Any
from core.base import BaseStressor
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

    def _is_emulator(self) -> bool:
        return not self.adb.is_simulated and ADBClient.is_emulator_serial(self.adb.device_id)

    def _sync_device_proxy(self) -> None:
        """Attaches or detaches local TCP chaos proxy so non-rooted USB phones feel real network chaos."""
        if self.adb.is_simulated:
            return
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
            )
            if not self._proxy_attached:
                self.adb.run_cmd(f"reverse tcp:{port} tcp:{port}")
                self.adb.run_shell(f"settings put global http_proxy 127.0.0.1:{port}")
                self._proxy_attached = True
        else:
            if self._proxy_attached:
                port = self._proxy.bound_port if self._proxy is not None else 8899
                self.adb.run_shell("settings put global http_proxy :0; settings delete global http_proxy")
                if port:
                    self.adb.run_cmd(f"reverse --remove tcp:{port}")
                self._proxy_attached = False
            if self._proxy is not None and self._proxy.is_running:
                self._proxy.stop()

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
        self.current_state["mode"] = norm_mode
        self.is_active = (norm_mode != "normal")

        if norm_mode == "offline":
            self.adb.run_shell("cmd connectivity airplane-mode enable; svc wifi disable; svc data disable")
        elif norm_mode == "wifi_only":
            self.adb.run_shell("cmd connectivity airplane-mode disable; svc wifi enable; svc data disable")
        elif norm_mode == "data_only":
            self.adb.run_shell("cmd connectivity airplane-mode disable; svc wifi disable; svc data enable")
        elif norm_mode == "normal":
            self.adb.run_shell("cmd connectivity airplane-mode disable; svc wifi enable; svc data enable")
        else:
            raise ValueError(f"Unknown network mode: {mode}")

        self.logger.record("NETWORK", "STATE_TRANSITION", {"mode": norm_mode})

    def set_bandwidth_profile(self, profile: str = "edge") -> None:
        """Sets network bandwidth profile: 'full', 'lte', 'hsdpa', 'umts', 'edge', 'gprs', 'gsm'."""
        clean_profile = profile.lower().strip()
        if clean_profile in ("3g", "hspa", "hsdpa"):
            clean_profile = "hsdpa"
        elif clean_profile in ("4g", "5g", "lte", "normal"):
            clean_profile = "lte"
        elif clean_profile in ("offline", "dead_zone"):
            self.set_mode("offline")
            return
        elif clean_profile not in ["full", "lte", "hsdpa", "umts", "edge", "gprs", "gsm"]:
            clean_profile = "edge"

        self.current_state["speed_profile"] = clean_profile
        is_emu = self._is_emulator()

        if clean_profile in ("hsdpa", "edge", "gprs", "gsm", "umts"):
            if is_emu:
                self.adb.run_shell("cmd connectivity airplane-mode disable; svc wifi disable; svc data enable")
                self.adb.run_emulator_cmd(f"network speed {clean_profile}")
        else:
            self.adb.run_shell("cmd connectivity airplane-mode disable; svc wifi enable; svc data enable")
            if is_emu:
                self.adb.run_emulator_cmd("network speed full")
                self.adb.run_emulator_cmd("network delay none")

        self._sync_device_proxy()
        self.logger.record("NETWORK_THROTTLE", "BANDWIDTH_PROFILE_SET", {"profile": clean_profile})

    def inject_latency(self, latency_ms: int = 1200) -> None:
        """Injects network latency delay (0ms - 10,000ms)."""
        self.current_state["latency_ms"] = latency_ms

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
        if is_emu:
            if latency_ms > 0:
                self.adb.run_shell("svc wifi disable; svc data enable")
                self.adb.run_emulator_cmd(f"network delay {int(latency_ms)}")
            else:
                self.adb.run_shell("svc wifi enable")
                self.adb.run_emulator_cmd("network delay none")

        self._sync_device_proxy()
        self.logger.record("NETWORK_LATENCY", "LATENCY_INJECTED", {
            "latency_ms": latency_ms,
            "delay_profile": delay_mode
        })

    def inject_packet_loss(self, loss_pct: int = 5) -> None:
        """Emulates packet loss probability (0% - 100%)."""
        self.current_state["packet_loss_pct"] = loss_pct
        self._sync_device_proxy()
        self.logger.record("NETWORK_PACKET_LOSS", "PACKET_LOSS_SIMULATED", {
            "loss_pct": loss_pct,
            "strategy": "BURST_DROP" if loss_pct > 10 else "STOCHASTIC_DROP"
        })

    def simulate_dns_failure(self, enabled: bool = True) -> None:
        """Simulates DNS resolution failures or gateway timeouts."""
        self.current_state["dns_failure"] = enabled
        self._sync_device_proxy()
        self.logger.record("NETWORK_DNS", "DNS_RESOLUTION_FAILURE", {"active": enabled})

    def simulate_handover(self, from_mode: str = "wifi_only", to_mode: str = "data_only", transition_delay_sec: float = 0.5) -> None:
        """Simulates abrupt handover between network interfaces (e.g. WiFi drop mid-transaction)."""
        self.logger.record("NETWORK_HANDOVER", "HANDOVER_INITIATED", {"from": from_mode, "to": to_mode})
        self.set_mode(from_mode)
        if transition_delay_sec > 0:
            time.sleep(transition_delay_sec)
        self.set_mode(to_mode)
        self.logger.record("NETWORK_HANDOVER", "HANDOVER_COMPLETED", {"active_interface": self.current_state.get("mode", to_mode)})

    def revert(self) -> bool:
        """Restores baseline unthrottled network and detaches chaos proxy cleanly."""
        self.current_state.clear()
        self._sync_device_proxy()
        self.set_mode("normal")
        if self._is_emulator():
            self.adb.run_emulator_cmd("network speed full")
            self.adb.run_emulator_cmd("network delay none")
        self.is_active = False
        self.current_state.clear()
        self.logger.record("NETWORK", "NETWORK_RESET_NOMINAL", {})
        return True
