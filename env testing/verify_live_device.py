"""Live-device verification of every C1 requirement (FR-C1-01 .. FR-C1-07).

Each check drives a feature through C1's own code, then reads the device state back
through an independent `adb` subprocess, so C1 never grades itself.

Usage (emulator or USB device attached, ~4 minutes):
    python "env testing/verify_live_device.py" [serial]

Writes results/live_verification_report.json and restores the device to nominal at the end.
Notes: the CPU check holds load for 65 s on purpose (it guards against silent expiry);
the GPS check opens Google Maps because Android only records a fix while an app requests
location. Requires an emulator for the bandwidth/latency/call/SMS console checks.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time

ENV = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(ENV)
sys.path.insert(0, ENV)
WORK = tempfile.mkdtemp(prefix="heart_c1_verify_")
os.chdir(WORK)  # C1's relative log/report files land in a temp dir, not the repo

from core.adb_client import ADBClient  # noqa: E402

ADB = ADBClient._resolve_adb_binary()
SERIAL = sys.argv[1] if len(sys.argv) > 1 else None
results = []


def sh(cmd, timeout=20):
    r = subprocess.run([ADB] + (["-s", SERIAL] if SERIAL else []) + ["shell", cmd], capture_output=True, text=True, timeout=timeout)
    return (r.stdout + r.stderr).strip()


def check(req, name, ok, evidence):
    results.append({"req": req, "feature": name, "ok": bool(ok), "evidence": str(evidence)[:300]})
    print(f"[{'PASS' if ok else 'FAIL'}] {req} {name}: {str(evidence)[:200]}", flush=True)


def safe(req, name, fn):
    try:
        fn()
    except Exception as e:  # a crash in C1 code is itself a failed check
        check(req, name, False, f"EXCEPTION {type(e).__name__}: {e}")


from orchestrator import PerturbationOrchestrator  # noqa: E402

orch = PerturbationOrchestrator(log_path=os.path.join(WORK, "live_event_log.json"))
SERIAL = SERIAL or orch.adb.device_id
from core.telemetry_store import TelemetryStore  # noqa: E402
orch.store = orch.logger.store = TelemetryStore(sqlite_path=":memory:")  # keep the user's telemetry DB untouched
check("SETUP", "ADBClient attaches to real device", (not orch.adb.is_simulated) and bool(orch.adb.device_id),
      f"simulated={orch.adb.is_simulated} device={orch.adb.device_id}")
orch.reset_all()
time.sleep(2)



def wait_network(timeout=40):
    """After a reset the radio/Wi-Fi come back asynchronously; wait until a TCP connect succeeds."""
    end = time.time() + timeout
    while time.time() < end:
        if sh("nc -z -w 3 8.8.8.8 53 && echo up").endswith("up"):
            return True
        time.sleep(2)
    return False


def tcp_ms():
    probe = "s=$(date +%s%N); nc -z -w 10 8.8.8.8 53 2>/dev/null; e=$(date +%s%N); echo $(( (e-s)/1000000 ))"
    vals = sorted(int(sh(probe).split()[-1] or -1) for _ in range(4))
    return sum(vals[1:3]) / 2


def proxied_get(port):
    out = sh(f"(printf 'GET http://connectivitycheck.gstatic.com/generate_204 HTTP/1.0\\r\\nHost: connectivitycheck.gstatic.com\\r\\n\\r\\n'; sleep 4) | nc -w 8 127.0.0.1 {port} | head -1", timeout=30)
    return out.split(" ")[1] if out.startswith("HTTP") and len(out.split(" ")) > 1 else (out or "EMPTY")


def t_modes():
    orch.network.set_mode("offline"); time.sleep(2)
    check("FR-C1-01", "offline (airplane on)", sh("settings get global airplane_mode_on") == "1", "airplane_mode_on")
    orch.network.set_mode("wifi_only"); time.sleep(3)
    w, d = sh("settings get global wifi_on"), sh("settings get global mobile_data")
    check("FR-C1-01", "wifi_only", w != "0" and d == "0", f"wifi_on={w} mobile_data={d}")
    orch.network.simulate_handover("wifi_only", "data_only", 0.5); time.sleep(3)
    w, d = sh("settings get global wifi_on"), sh("settings get global mobile_data")
    check("FR-C1-01", "wifi->mobile handover", w == "0" and d == "1", f"wifi_on={w} mobile_data={d}")


def t_latency():
    orch.network.set_mode("data_only"); time.sleep(4)
    base = tcp_ms()
    orch.network.inject_latency(1200); time.sleep(3)
    lat = tcp_ms()
    check("FR-C1-01", "latency +1200 ms (TCP connect time)", lat - base >= 1000, f"baseline={base}ms stressed={lat}ms")
    orch.network.inject_latency(0); time.sleep(4)
    after = tcp_ms()
    check("FR-C1-01", "latency cleared", after < base + 300, f"after={after}ms")
    orch.network.set_mode("normal"); time.sleep(4)


def t_bandwidth():
    orch.network.set_bandwidth_profile("edge")
    st = orch.adb.run_emulator_cmd("network status")
    check("FR-C1-01", "bandwidth EDGE = 473.6 kbit/s", "473600" in st, st.split("\n")[1].strip() if "\n" in st else st)
    orch.network.set_bandwidth_profile("full")
    st = orch.adb.run_emulator_cmd("network status")
    check("FR-C1-01", "bandwidth restored to full", "473600" not in st, st.split("\n")[1].strip() if "\n" in st else st)


def t_loss_dns():
    orch.network.inject_packet_loss(50); time.sleep(1)
    proxy = sh("settings get global http_proxy")
    port = orch.network._proxy.bound_port
    codes = [proxied_get(port) for _ in range(12)]
    n204, n503 = codes.count("204"), codes.count("503")
    check("FR-C1-01", "packet loss 50% via proxy (some fail, some pass)", proxy.startswith("127.0.0.1:") and n204 > 0 and n503 > 0,
          f"http_proxy={proxy} codes={codes}")
    orch.network.inject_packet_loss(0)
    orch.network.simulate_dns_failure(True); time.sleep(1)
    port = orch.network._proxy.bound_port
    codes = [proxied_get(port) for _ in range(3)]
    check("FR-C1-01", "DNS failure -> 502 on every request", codes == ["502"] * 3, codes)
    orch.network.simulate_dns_failure(False); time.sleep(1)
    check("FR-C1-01", "proxy detached when cleared", sh("settings get global http_proxy") in ("null", "", ":0"), "")


def cpu_busy_pct(sec=4):
    def snap():
        v = list(map(int, sh("head -1 /proc/stat").split()[1:]))
        return sum(v), v[3] + v[4]
    t1, i1 = snap(); time.sleep(sec); t2, i2 = snap()
    return round(100 * (1 - (i2 - i1) / max(1, t2 - t1)), 1)


def t_cpu():
    base = cpu_busy_pct()
    orch.system.set_cpu_load(85); time.sleep(3)
    load = cpu_busy_pct()
    plan = orch.system.current_state.get("cpu_workers")
    check("FR-C1-02", "CPU 85% target reached on device", load >= 80, f"baseline={base}% stressed={load}% plan={plan}")
    time.sleep(62)
    late = cpu_busy_pct()
    check("FR-C1-02", "CPU load still held after 65 s", late >= 80, f"busy={late}% state={orch.system.get_state()['state'].get('cpu_pct')}")
    orch.system.set_cpu_load(40); time.sleep(3)
    mid = cpu_busy_pct()
    check("FR-C1-02", "CPU 40% target tracks (35-60% incl. baseline)", 35 <= mid <= 60, f"busy={mid}%")
    orch.system.set_cpu_load(0); time.sleep(3)
    after = cpu_busy_pct()
    workers = sh("ps -A -o ARGS | grep -c '[h]eart_cpu_worker'")
    sentinel = sh("[ -f /data/local/tmp/heart_cpu_on ] && echo present || echo gone")
    # Device-wide busy % also counts Android's own post-stress work, so the check asserts what C1
    # controls (no workers, sentinel removed) and that load clearly drops from the 40% stage.
    check("FR-C1-02", "CPU cleared, no workers left", workers == "0" and sentinel == "gone" and after <= mid - 15,
          f"busy={after}% (40% stage {mid}%, idle baseline {base}%) workers={workers} sentinel={sentinel}")


def t_ram():
    kb = lambda name: int(re.search(rf"{name}:\s+(\d+)", sh("cat /proc/meminfo")).group(1))
    total, before = kb("MemTotal"), kb("MemAvailable")
    orch.system.set_ram_pressure(85); time.sleep(20)
    after = kb("MemAvailable")
    used_pct = round(100 * (1 - after / total), 1)
    held = orch.system.current_state.get("ram_held_mb")
    holders = sh("ps -A -o RSS,ARGS | grep '[d]d if=/dev/urandom' | wc -l")
    check("FR-C1-02", "RAM 85% really allocated on device", used_pct >= 75 and held and held > 0,
          f"MemAvailable {before//1024}->{after//1024} MB of {total//1024} MB (used {used_pct}%), C1 allocated={held} MB, dd holders={holders}, stressor_reached={orch.system.current_state.get('ram_used_pct_reached')}%")
    orch.system.set_ram_pressure(0); time.sleep(4)
    rel = kb("MemAvailable")
    check("FR-C1-02", "RAM released on clear", rel > after + 300 * 1024 and sh("ps -A -o ARGS | grep -c '[d]d if=/dev/urandom'") == "0",
          f"MemAvailable back to {rel//1024} MB")
    sh("monkey -p com.android.settings -c android.intent.category.LAUNCHER 1"); time.sleep(3)
    n0 = len(orch.logger.events)
    orch.system.inject_memory_pressure("TRIM_MEMORY_RUNNING_LOW", "com.android.settings"); time.sleep(2)
    ev = orch.logger.events[-1]
    check("FR-C1-02", "trim level TRIM_MEMORY_RUNNING_LOW accepted", ev["status"] == "APPLIED" and ev["parameters"]["trim_level"] == "RUNNING_LOW",
          f"sent={ev['parameters']['trim_level']} direct am check={sh('am send-trim-memory com.android.settings RUNNING_LOW')!r}")


def t_battery_thermal_io():
    orch.system.set_battery(5, unplugged=True); time.sleep(1)
    out = sh("dumpsys battery")
    check("FR-C1-02", "battery 5% unplugged", "level: 5" in out and "USB powered: false" in out, "")
    orch.system.set_thermal_state("Critical"); time.sleep(1)
    check("FR-C1-02", "thermal Critical (status 4)", "Thermal Status: 4" in sh("dumpsys thermalservice | grep -m1 'Thermal Status'"), "")
    t0 = time.time(); orch.system.inject_disk_io_bottleneck(800); call_ms = round((time.time() - t0) * 1000)
    seen = 0
    for _ in range(15):
        seen = max(seen, int(sh("pgrep -f '[h]eart_io_stress' | wc -l") or 0)); time.sleep(0.2)
    check("FR-C1-02", "disk I/O runs in background (non-blocking)", call_ms < 1500 and seen > 0, f"call={call_ms}ms dd_seen={seen}")


def t_interruptions():
    orch.interruption.trigger_incoming_call("5551234"); time.sleep(3)
    check("FR-C1-03", "incoming call ringing", "mCallState=1" in sh("dumpsys telephony.registry | grep -m1 mCallState"), "")
    orch.interruption.dismiss_call(); time.sleep(3)
    check("FR-C1-03", "call dismissed", "mCallState=0" in sh("dumpsys telephony.registry | grep -m1 mCallState"), "")
    orch.interruption.send_sms_banner("HEART live check 7730", "5559876"); time.sleep(4)
    n = sh("content query --uri content://sms/inbox --projection body | grep -c 7730")
    check("FR-C1-03", "SMS delivered to inbox", n not in ("", "0"), f"matches={n}")
    sh("am start -W -a android.settings.SETTINGS >/dev/null"); time.sleep(3)
    orch.interruption.background_app(2.0, "com.android.settings"); time.sleep(3)
    top = sh("dumpsys activity activities | grep -m1 topResumedActivity")
    check("FR-C1-03", "app switch background/resume", "com.android.settings" in top, top[:160])
    orch.interruption.trigger_doze_mode(True); time.sleep(1)
    check("FR-C1-03", "Doze force-idle", sh("dumpsys deviceidle get deep") == "IDLE", "")
    orch.interruption.trigger_doze_mode(False)


def t_context():
    orch.context.set_orientation("landscape"); time.sleep(1)
    check("FR-C1-04", "orientation landscape", sh("settings get system user_rotation") == "1", "")
    orch.context.set_dark_mode(True); time.sleep(1)
    check("FR-C1-04", "dark theme", "yes" in sh("cmd uimode night"), "")
    orch.context.set_font_scale(1.3); time.sleep(1)
    check("FR-C1-04", "font scale 1.3", sh("settings get system font_scale").startswith("1.3"), "")
    orch.context.set_brightness(20); time.sleep(1)
    check("FR-C1-04", "brightness 20", sh("settings get system screen_brightness") == "20", "")
    ok = orch.context.set_locale("ar-EG"); time.sleep(2)
    dev = sh("cmd locale get-device-locale")
    check("FR-C1-04", "device locale ar-EG (RTL)", ok and dev == "ar-EG", f"device_locale={dev}")
    ok = orch.context.set_locale("de-DE", "com.android.settings"); time.sleep(1)
    app = sh("cmd locale get-app-locales com.android.settings")
    check("FR-C1-04", "per-app locale de-DE", ok and "de-DE" in app, app)
    dismiss_system_dialogs()
    sh("am start -n com.google.android.apps.maps/com.google.android.maps.MapsActivity >/dev/null 2>&1"); time.sleep(8)
    dismiss_system_dialogs()
    orch.context.set_gps_location(7.2906, 80.6337); time.sleep(5)
    loc = sh("dumpsys location | grep -m2 -E 'Location\\[(gps|fused)'")
    check("FR-C1-04", "GPS fix observed on device (Kandy)", "7.2906" in loc and "80.6337" in loc, loc[:120])
    sh("input keyevent 3")


def t_sched_profile():
    orch.context.set_dark_mode(False)
    orch.scheduler.register_step_hook("CHECKOUT", orch.context.set_dark_mode, {"enabled": True})
    orch.scheduler.trigger_step("checkout"); time.sleep(1)
    check("FR-C1-05", "named-step hook fires", "yes" in sh("cmd uimode night"), "")
    res = orch.run_profile_timeline({"name": "live", "timeline": [
        {"offset_ms": 0, "action": "font_scale", "params": {"scale": 1.15}},
        {"offset_ms": 1000, "action": "battery", "params": {"level": 42, "unplugged": True}},
        {"offset_ms": 1500, "action": "locale", "params": {"locale": "fr-FR"}}]})
    time.sleep(2)
    check("FR-C1-05", "timeline dispatches font/battery/locale", sh("settings get system font_scale").startswith("1.15")
          and "level: 42" in sh("dumpsys battery") and sh("cmd locale get-device-locale") == "fr-FR", f"steps={res['timeline_steps']}")
    orch.reset_all(); time.sleep(4)
    orch.load_profile_file(os.path.join(ENV, "profiles", "compound_multi_factor_chaos.yaml")); time.sleep(15)
    busy = cpu_busy_pct()
    kb = lambda name: int(re.search(rf"{name}:\s+(\d+)", sh("cat /proc/meminfo")).group(1))
    used = round(100 * (1 - kb("MemAvailable") / kb("MemTotal")), 1)
    st = orch.adb.run_emulator_cmd("network status")
    ev = [e for e in orch.logger.events if e["action"] == "PROFILE_APPLIED"][-1]["parameters"]
    ok = (busy >= 80 and used >= 75 and "Thermal Status: 4" in sh("dumpsys thermalservice | grep -m1 'Thermal Status'")
          and "2400 ms" in st and sh("settings get global http_proxy").startswith("127.0.0.1"))
    check("FR-C1-05", "compound YAML profile: CPU+RAM+thermal+latency+loss/DNS on device", ok,
          f"cpu={busy}% mem_used={used}% latency={'2400' in st} proxy={sh('settings get global http_proxy')} unapplied={ev.get('unapplied_fields')}")


def t_armed_steps():
    """FR-C1-05: a profile armed against named steps fires nothing until the test reaches that step."""
    orch.reset_all(); time.sleep(4)
    orch.network.set_mode("data_only"); time.sleep(4); wait_network()   # same baseline path as FR-C1-01
    base = tcp_ms()
    res = orch.arm_profile({"name": "armed live", "timeline": [
        {"offset_ms": 0, "step": "IMMEDIATE", "action": "dark_mode", "params": {"enabled": True}},
        {"offset_ms": 0, "step": "PRE_INPUT", "action": "font_scale", "params": {"scale": 1.3}},
        {"offset_ms": 0, "step": "MID_TRANSACTION", "action": "latency", "params": {"latency_ms": 1500}}]})
    time.sleep(1)
    night, font = sh("cmd uimode night"), sh("settings get system font_scale")
    lat0 = "minimum latency:  0 ms" in orch.adb.run_emulator_cmd("network status")
    check("FR-C1-05", "armed profile: IMMEDIATE ran, step actions wait", "yes" in night and font.startswith("1.0") and lat0,
          f"armed={list(res['armed_steps'])} immediate={[d.get('status') for d in res['immediate']]} night={night!r} font={font} no_latency={lat0}")
    fired = orch.trigger_step("PRE_INPUT", context={"screen": "login"}); time.sleep(1)
    check("FR-C1-05", "trigger_step(PRE_INPUT) -> font 1.3 only", sh("settings get system font_scale").startswith("1.3")
          and "minimum latency:  0 ms" in orch.adb.run_emulator_cmd("network status"), fired["fired"])
    fired = orch.trigger_step("MID_TRANSACTION"); time.sleep(3)
    lat = tcp_ms()
    check("FR-C1-05", "trigger_step(MID_TRANSACTION) -> +1500 ms latency", lat - base >= 1200,
          f"baseline={base}ms stressed={lat}ms dispatch={fired['elapsed_ms']}ms")
    orch.reset_all(); time.sleep(4)


def t_events_attr():
    orch.logger.save()
    evs = orch.logger.events
    check("FR-C1-06", "timestamped timeline", len(evs) > 20 and all("epoch_ms" in e for e in evs), f"{len(evs)} events")
    time.sleep(5)
    orch.context.set_brightness(60)   # unrelated nearby event
    rep = orch.correlate_failures([{"id": "F1", "type": "TIMEOUT", "epoch_ms": int(time.time() * 1000)}])
    a = rep["attributions"][0]
    check("FR-C1-06", "attribution finds still-active network stressor", a["primary_trigger"] in {"LATENCY_INJECTED", "PACKET_LOSS_SIMULATED", "DNS_RESOLUTION_FAILURE", "BANDWIDTH_PROFILE_SET"} and a.get("attribution_basis") == "active_stressor",
          f"trigger={a['primary_trigger']} conf={a['confidence']} basis={a.get('attribution_basis')}")


def t_telemetry():
    sh("monkey -p com.android.settings -c android.intent.category.LAUNCHER 1")
    for _ in range(20):  # launching under compound stress can take several seconds
        if sh("pidof com.android.settings"):
            break
        time.sleep(0.5)
    time.sleep(2)
    for _ in range(4):
        sh("input swipe 500 1600 500 600 200"); time.sleep(0.5)
    tel = orch.sample_app_telemetry("com.android.settings")
    check("FR-C1-07", "app telemetry fps/jank/p95/ANR/errors", tel["available"] and tel["fps"] is not None,
          {k: tel.get(k) for k in ("app_alive", "fps", "jank_pct", "ui_delay_ms", "anr_flag", "error_count")})


def dismiss_system_dialogs():
    """A leftover 'isn't responding' dialog swallows every swipe; tap Wait if one is showing."""
    if "Not Responding" not in sh("dumpsys window | grep -m1 mCurrentFocus"):
        return False
    xml = sh("uiautomator dump /sdcard/heart_ui.xml >/dev/null 2>&1; cat /sdcard/heart_ui.xml")
    m = (re.search(r'text="Wait"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', xml)
         or re.search(r'text="Close app"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', xml))
    sh(f"input tap {(int(m[1]) + int(m[3])) // 2} {(int(m[2]) + int(m[4])) // 2}" if m else "input keyevent KEYCODE_BACK")
    time.sleep(2)
    return True


def open_app_list():
    sh("am force-stop com.android.settings"); time.sleep(0.5)
    sh("am start -W -a android.settings.MANAGE_ALL_APPLICATIONS_SETTINGS >/dev/null"); time.sleep(3)
    return dismiss_system_dialogs()


def t_monitor():
    """FR-C1-07: background windowed monitor writes app responses into the timeline (quiet device)."""
    orch.reset_all(); time.sleep(4)
    dialog = open_app_list()
    orch.start_app_monitor("com.android.settings", interval_sec=2.0)
    for i in range(24):  # ~12 s of scrolling covers several 2 s windows
        if i % 6 == 5:   # the 3 GB AVD can raise a System UI ANR dialog mid-run, which eats swipes
            dialog = dismiss_system_dialogs() or dialog
        sh("input swipe 540 2200 540 600 250" if i % 2 == 0 else "input swipe 540 600 540 2200 250"); time.sleep(0.3)
    time.sleep(2.5)
    mon = orch.stop_app_monitor()
    drawn = [s for s in mon["samples"] if (s.get("frames_rendered") or 0) >= orch.MIN_WINDOW_FRAMES]
    evs = [e for e in orch.logger.events if e["action"] == "APP_RESPONSE_SAMPLE"]
    check("FR-C1-07", "monitor: windowed samples in timeline", len(drawn) >= 2 and len(evs) >= len(mon["samples"])
          and all(s.get("ui_delay_ms") is not None for s in drawn),
          {"dialog_dismissed": dialog, "effective_interval_sec": mon.get("effective_interval_sec"),
           "windows": [{k: s.get(k) for k in ("frames_rendered", "jank_pct", "ui_delay_ms", "sample_cost_ms")} for s in mon["samples"]]})


def t_monitor_failure():
    """FR-C1-07 -> FR-C1-06: the monitor flags a killed app and attribution blames the active stressor."""
    orch.reset_all(); time.sleep(4)
    open_app_list()
    orch.start_app_monitor("com.android.settings", interval_sec=2.0); time.sleep(3)
    orch.system.set_ram_pressure(80)
    sh("am force-stop com.android.settings")
    # The duty guard stretches the interval when sampling is slow, so wait for the next sample
    # rather than a fixed time.
    for _ in range(60):
        if any(s.get("app_alive") is False for s in list(orch._monitor_samples)):
            break
        time.sleep(1)
    state = orch.stop_app_monitor()
    flagged = [e for e in orch.logger.events if e["action"] == "APP_RESPONSE_SAMPLE" and e["status"] == "FAILURE_SIGNAL"]
    fails = orch.failures_from_monitor()
    rep = orch.correlate_failures(fails[:1]) if fails else {"attributions": [{}]}
    a = rep["attributions"][0]
    check("FR-C1-07", "monitor flags killed app -> attributed to active stressor", bool(flagged) and fails[0]["type"] == "CRASH_LMK"
          and a.get("primary_trigger") == "LMK_MEMORY_PRESSURE" and not state["running"],
          f"flagged={len(flagged)} failure={fails[:1]} trigger={a.get('primary_trigger')} basis={a.get('attribution_basis')}")


def t_reset():
    orch.reset_all(); time.sleep(6)
    kb = lambda name: int(re.search(rf"{name}:\s+(\d+)", sh("cat /proc/meminfo")).group(1))
    vals = {
        "airplane": sh("settings get global airplane_mode_on"), "rotation": sh("settings get system user_rotation"),
        "night": sh("cmd uimode night"), "font": sh("settings get system font_scale"),
        "proxy": sh("settings get global http_proxy"), "thermal4": "Thermal Status: 4" in sh("dumpsys thermalservice | grep -m1 'Thermal Status'"),
        "locale": sh("cmd locale get-device-locale"), "app_locale": sh("cmd locale get-app-locales com.android.settings"),
        "cpu_workers": sh("ps -A -o ARGS | grep -c '[h]eart_cpu_worker'"), "ram_holders": sh("ps -A -o ARGS | grep -c '[d]d if=/dev/urandom'"),
        "mem_avail_mb": kb("MemAvailable") // 1024, "doze": sh("dumpsys deviceidle get deep"),
        "latency": "minimum latency:  0 ms" in orch.adb.run_emulator_cmd("network status"),
    }
    ok = (vals["airplane"] == "0" and vals["rotation"] == "0" and "no" in vals["night"] and vals["font"].startswith("1.0")
          and vals["proxy"] in ("null", "", ":0") and not vals["thermal4"] and vals["locale"] == "en-US" and "[]" in vals["app_locale"]
          and vals["cpu_workers"] == "0" and vals["ram_holders"] == "0" and vals["doze"] != "IDLE" and vals["latency"])
    check("RESET", "reset_all restores nominal device", ok, vals)


for req, name, fn in [
    # The monitor runs first, on a quiet device: after the RAM tests the emulator swaps for minutes.
    ("FR-C1-07", "monitor", t_monitor),
    ("FR-C1-01", "modes", t_modes), ("FR-C1-01", "latency", t_latency), ("FR-C1-01", "bandwidth", t_bandwidth),
    ("FR-C1-01", "loss/dns", t_loss_dns), ("FR-C1-02", "cpu", t_cpu), ("FR-C1-02", "ram", t_ram),
    ("FR-C1-02", "battery/thermal/io", t_battery_thermal_io), ("FR-C1-03", "interruptions", t_interruptions),
    # Armed steps end with a reset, so they run before the compound profile whose stressors
    # must still be active for the FR-C1-06 attribution check.
    ("FR-C1-04", "context", t_context), ("FR-C1-05", "armed steps", t_armed_steps),
    ("FR-C1-05", "scheduler/profile", t_sched_profile),
    ("FR-C1-06", "events/attribution", t_events_attr), ("FR-C1-07", "telemetry", t_telemetry),
    ("FR-C1-07", "monitor failure", t_monitor_failure), ("RESET", "reset", t_reset),
]:
    safe(req, name, fn)

json.dump({"device": SERIAL, "model": orch.adb.get_device_info().get("target_model"), "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "passed": sum(r["ok"] for r in results), "total": len(results), "checks": results}, open(os.path.join(ENV, "results", "live_verification_report.json"), "w"), indent=2)
print(f"\nSUMMARY: {sum(r['ok'] for r in results)}/{len(results)} checks passed")
