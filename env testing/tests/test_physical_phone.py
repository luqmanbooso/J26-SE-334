"""Regressions found on a real Xiaomi phone (23129RAA4G, Android 15) on 2027-01-01.

With 'USB debugging (Security settings)' off, MIUI refuses adb input events and global settings.
C1 logged those perturbations as APPLIED and attribution then blamed them for failures. reset_all
also overwrote the owner's own settings with fixed defaults.
"""
import time

import pytest

import orchestrator as orch_mod
from core.adb_client import ADBClient
from orchestrator import PerturbationOrchestrator

DENIED = ("Exception occurred while executing 'put':\n"
          "java.lang.SecurityException: Permission denial, must have one of: [android.permission.WRITE_SECURE_SETTINGS]")


class FakePhone:
    """Just enough of an Android shell: settings, night mode and links, with MIUI's permission switch."""

    def __init__(self, allowed):
        self.allowed = allowed
        self.sent = []
        self.glob = {"airplane_mode_on": "0", "wifi_on": "0", "mobile_data": "1"}
        self.system = {"user_rotation": "0", "accelerometer_rotation": "0", "font_scale": "1.1",
                       "screen_brightness": "37", "screen_brightness_mode": "1"}
        self.night = "yes"

    def shell(self, cmd, timeout=None):
        self.sent.append(cmd)
        if cmd.startswith("case "):
            if self.glob.get("http_proxy", "").startswith("127.0.0.1:"):
                self.glob.pop("http_proxy")
            return ""
        return "\n".join(o for o in (self._one(c.strip()) for c in cmd.split(";")) if o)

    def _one(self, c):
        w = c.split()
        if c.startswith("input keyevent"):
            return "" if self.allowed else "java.lang.SecurityException: Injecting input events requires INJECT_EVENTS"
        if w[:1] == ["settings"]:
            table = self.glob if w[2] == "global" else self.system
            if w[1] == "get":
                return table.get(w[3], "null")
            if w[2] == "global" and not self.allowed:
                return DENIED
            if w[1] == "delete":
                table.pop(w[3], None)
            else:
                table[w[3]] = w[4]
        elif c.startswith("cmd uimode night"):
            if len(w) == 3:
                return f"Night mode: {self.night}"
            self.night = w[3]
        elif c.startswith("svc wifi"):
            self.glob["wifi_on"] = "1" if w[2] == "enable" else "0"
        elif c.startswith("svc data"):
            self.glob["mobile_data"] = "1" if w[2] == "enable" else "0"
        elif c.startswith("cmd connectivity airplane-mode"):
            self.glob["airplane_mode_on"] = "1" if w[3] == "enable" else "0"
        return ""


def _phone(tmp_path, allowed):
    o = PerturbationOrchestrator(log_path=str(tmp_path / "events.json"), force_simulation=True)
    phone = FakePhone(allowed)
    o.adb.is_simulated, o.adb.device_id = False, "PHONE0001"
    o.adb.run_shell, o.adb.run_cmd = phone.shell, lambda cmd, timeout=12: ""
    return o, phone


@pytest.fixture
def locked(tmp_path):
    o, phone = _phone(tmp_path, allowed=False)
    yield o, phone
    o.network.revert()


@pytest.fixture
def unlocked(tmp_path):
    o, phone = _phone(tmp_path, allowed=True)
    yield o, phone
    o.network.revert()


@pytest.mark.parametrize("inject", [
    lambda n: n.inject_latency(1200),
    lambda n: n.inject_packet_loss(50),
    lambda n: n.simulate_dns_failure(True),
    lambda n: n.set_bandwidth_profile("edge"),
])
def test_refused_network_fault_is_failed_and_not_active(locked, inject):
    o, _ = locked
    assert inject(o.network) is False
    ev = o.logger.events[-1]
    assert ev["status"] == "FAILED" and "Security settings" in ev["parameters"]["error"]
    assert o.network.is_active is False and not o.network._proxy.is_running


def test_refused_fault_is_never_blamed_for_a_failure(locked):
    o, _ = locked
    o.network.inject_latency(1200)
    at = o.logger.events[-1]["epoch_ms"] + 200
    a = o.correlate_failures([{"id": "F1", "type": "TIMEOUT", "epoch_ms": at}])["attributions"][0]
    assert a["primary_trigger"] != "LATENCY_INJECTED"


def test_profile_lists_what_the_device_refused(locked):
    o, _ = locked
    o.apply_profile({"name": "p", "latency": 800, "packetLoss": 10, "cpuStress": 0, "ramStress": 0})
    ev = [e for e in o.logger.events if e["action"] == "PROFILE_APPLIED"][-1]
    assert {"latency", "packetLoss"} <= set(ev["parameters"]["refused_by_device"])


def test_accepted_network_fault_is_applied_and_cleared(unlocked):
    o, phone = unlocked
    assert o.network.inject_latency(900) is True
    assert phone.glob["http_proxy"].startswith("127.0.0.1:")
    assert o.logger.events[-1]["status"] == "APPLIED"
    assert o.network.inject_latency(0) is True
    assert "http_proxy" not in phone.glob


def test_users_own_proxy_is_put_back(unlocked):
    o, phone = unlocked
    phone.glob["http_proxy"] = "10.0.0.5:3128"
    o.network.inject_latency(900)
    o.network.inject_latency(0)
    assert phone.glob["http_proxy"] == "10.0.0.5:3128"


def test_reset_clears_a_dead_proxy_left_by_a_crashed_run(unlocked):
    o, phone = unlocked
    phone.glob["http_proxy"] = "127.0.0.1:8899"
    o.network.revert()
    assert "http_proxy" not in phone.glob


def test_background_app_falls_back_to_home_intent(locked):
    o, phone = locked
    assert o.interruption.background_app(0) is True
    ev = o.logger.events[-1]
    assert ev["status"] == "APPLIED" and ev["parameters"]["method"] == "HOME_INTENT"
    assert any("category.HOME" in c for c in phone.sent)


def test_gps_on_a_phone_is_failed(unlocked):
    o, _ = unlocked
    assert o.context.set_gps_location(7.29, 80.63) is False
    assert o.logger.events[-1]["status"] == "FAILED" and "gps" not in o.context.current_state


def test_reset_restores_the_owners_settings(unlocked):
    o, phone = unlocked
    before = (dict(phone.glob), dict(phone.system), phone.night)
    o.context.set_dark_mode(False); o.context.set_font_scale(1.3); o.context.set_font_scale(1.5)
    o.context.set_orientation("landscape"); o.context.set_brightness(200)
    o.network.set_mode("offline"); o.network.set_mode("wifi_only")
    o.reset_all()
    assert (phone.glob, phone.system, phone.night) == before


def test_reset_leaves_untouched_settings_alone(unlocked):
    o, phone = unlocked
    o.reset_all()
    assert not [c for c in phone.sent if "settings put system" in c or "svc wifi" in c or c.startswith("cmd uimode")]


def test_emulator_reset_keeps_the_fixed_nominal_baseline(tmp_path):
    o, phone = _phone(tmp_path, allowed=True)
    o.adb.device_id = "emulator-5554"
    o.adb.run_emulator_cmd = lambda cmd: "OK"
    o.reset_all()
    assert phone.night == "no" and phone.system["font_scale"] == "1.0" and phone.glob["wifi_on"] == "1"


def test_resuming_an_app_keeps_the_injected_orientation(unlocked):
    # `monkey` re-enables auto-rotate and rewrites user_rotation on exit.
    o, phone = unlocked
    o.context.set_orientation("landscape")
    o.interruption.resume_app("com.example.app")
    cmd = [c for c in phone.sent if "monkey -p com.example.app" in c][-1]
    before, after = cmd.split("monkey -p", 1)
    assert "U=$(settings get system user_rotation)" in before
    assert "accelerometer_rotation 0" in after and 'user_rotation "$U"' in after


def test_ram_pressure_is_topped_up_again_after_android_frees_memory(unlocked, monkeypatch):
    o, _ = unlocked
    s = o.system
    monkeypatch.setattr(s, "RAM_TOPUP_SETTLE_SEC", 0.01)
    monkeypatch.setattr(s, "RAM_HOLD_CHECK_SEC", 0.01)
    mem = {"MemTotal": 8_000_000, "MemAvailable": 4_000_000}
    launched = []

    def launch(chunks):
        launched.append(chunks)
        mem["MemAvailable"] -= chunks * 64 * 1024
    monkeypatch.setattr(s, "_read_meminfo_kb", lambda: dict(mem))
    monkeypatch.setattr(s, "_launch_ram_holders", launch)

    def wait(n):
        end = time.time() + 3
        while len(launched) < n and time.time() < end:
            time.sleep(0.01)
    s.set_ram_pressure(85); wait(1)
    time.sleep(0.1)
    mem["MemAvailable"] += 600_000            # Android killed a background app
    wait(2)
    assert len(launched) >= 2 and 1 - mem["MemAvailable"] / mem["MemTotal"] > 0.83
    s.set_ram_pressure(0); time.sleep(0.05)
    count = len(launched)
    mem["MemAvailable"] += 600_000; time.sleep(0.1)
    assert len(launched) == count             # cleared: nothing is allocated any more


def test_cpu_plan_counts_parked_cores_too(unlocked):
    o, phone = unlocked
    shell = phone.shell
    o.adb.run_shell = lambda cmd, timeout=None: ("8" if "--all" in cmd else "6") if "nproc" in cmd else shell(cmd)
    o.system.set_cpu_load(85)
    assert o.system.current_state["cpu_workers"] == {"full_workers": 6, "duty_fraction": 0.8, "cores": 8}


def test_corpus_benchmark_trial_keeps_landscape():
    from run_corpus_benchmark import trial_command
    cmd = trial_command("com.example.app")
    assert cmd.index("U=$(settings get system user_rotation)") < cmd.index("monkey -p com.example.app")
    assert cmd.index("monkey -p") < cmd.index('user_rotation "$U"') < cmd.index("input swipe")


def test_orchestrator_passes_the_requested_serial(monkeypatch, tmp_path):
    seen = {}
    real = ADBClient

    def spy(device_id=None, force_simulation=False):
        seen["id"] = device_id
        return real(device_id=device_id, force_simulation=True)
    monkeypatch.setattr(orch_mod, "ADBClient", spy)
    PerturbationOrchestrator(log_path=str(tmp_path / "e.json"), device_id="PHONE0001")
    assert seen["id"] == "PHONE0001"


def test_android_serial_environment_variable_is_honoured(monkeypatch):
    monkeypatch.setenv("ANDROID_SERIAL", "PHONE0001")
    assert ADBClient(force_simulation=True).device_id == "PHONE0001"


def test_api_answers_422_when_the_phone_refuses(locked, monkeypatch):
    import server
    from fastapi.testclient import TestClient
    o, _ = locked
    monkeypatch.setattr(server, "orchestrator", o)
    r = TestClient(server.app).post("/api/stressor/network/latency", json={"latency_ms": 900})
    assert r.status_code == 422 and "Security settings" in r.json()["detail"]
