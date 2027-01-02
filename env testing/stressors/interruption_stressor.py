import os
import random
import re
import socket
import threading
import time
from typing import Callable, Optional, Dict, Any, List
from core.base import BaseStressor, injection
from core.adb_client import ADBClient
from core.event_logger import EventLogger

class InterruptionStressor(BaseStressor):
    """Injects real-world interruptions: incoming calls, SMS banners, app backgrounding, and Doze/App-Standby transitions."""

    def __init__(self, adb: ADBClient, logger: EventLogger, port: int = 5554):
        super().__init__(adb, logger, category="INTERRUPTION")
        self.port = port
        self.auth_token = self._get_auth_token()
        self.active_call_number: Optional[str] = None
        # interruptionFreq: repeating interruption schedule (see start_interruption_schedule)
        self._sched_thread: Optional[threading.Thread] = None
        self._sched_stop = threading.Event()
        self._sched_state: Dict[str, Any] = {}
        # Pulses that need another stressor are registered by the orchestrator:
        # "trim" (memory), "battery" (low-battery dip), "airplane" (connectivity drop).
        self.pulse_handlers: Dict[str, Callable[[float], None]] = {}

    def apply(self, **kwargs) -> bool:
        """Applies configured interruption."""
        itype = kwargs.get("type", "call")
        if itype == "call":
            self.trigger_incoming_call(kwargs.get("number", "15555215554"))
        elif itype == "sms":
            self.send_sms_banner(kwargs.get("message", "One-Time Passcode: 882910"), kwargs.get("sender", "15555215554"))
        elif itype == "background":
            self.background_app(kwargs.get("duration_sec", 3.0), kwargs.get("package_name"))
        elif itype == "doze":
            self.trigger_doze_mode(True)
        elif itype == "schedule":
            self.start_interruption_schedule(kwargs.get("kinds", "call"), kwargs.get("per_minute", 2),
                                             kwargs.get("package_name"), kwargs.get("pattern", "uniform"),
                                             kwargs.get("seed"), kwargs.get("duration_sec"))
        return True

    # ------------------------------------------------------------------ interruptionFreq
    SCHEDULE_MAX_PER_MINUTE = 30       # at most one interruption every 2 s
    SCHEDULE_MIN_GAP_SEC = 2.0
    SCHEDULE_DEFAULT_TTL_SEC = 3600    # same safety TTL as CPU/RAM stress
    _KIND_KEYWORDS = (
        ("call", ("call",)),
        ("sms", ("sms", "notification", "message")),
        ("background", ("background", "app switch", "multitask", "home")),
        ("trim", ("lmk", "memory", "trim")),
        ("battery", ("battery",)),
        ("airplane", ("airplane", "offline", "connectivity")),
        ("rotate", ("rotat", "orientation")),
        ("dark", ("dark mode", "dark theme")),
        ("font", ("font",)),
    )

    @classmethod
    def schedule_kinds(cls, interruption_type: Any) -> List[str]:
        """Maps a profile's interruptionType ("Incoming Call, Low Battery", "LMK Memory Pressure",
        "SMS/Notification", ...) to the pulse kinds the schedule rotates through, in that order."""
        text = str(interruption_type or "").lower()
        if not text or text == "none":
            return []
        hits = []
        for kind, words in cls._KIND_KEYWORDS:
            pos = [text.find(w) for w in words if w in text]
            if pos:
                hits.append((min(pos), kind))
        return [k for _, k in sorted(hits)]

    def _foreground_package(self) -> Optional[str]:
        if self.adb.is_simulated:
            return None
        # topResumedActivity since Android 12, mResumedActivity before
        out = self.adb.run_shell("dumpsys activity activities | grep -m1 -E 'topResumedActivity|mResumedActivity'")
        m = re.search(r"u\d+ ([\w.]+)/", out or "")
        return m.group(1) if m else None

    def _pulse(self, kind: str, hold_sec: float, package_name: Optional[str]) -> None:
        """One complete interruption: it starts and ends inside hold_sec, so the next one finds a clean device."""
        if kind == "call":
            self.trigger_incoming_call("15555215554")
            self._sched_stop.wait(hold_sec)
            self.dismiss_call()          # always hang up, also when the schedule is being stopped
        elif kind == "sms":
            self._sched_state["sms_seq"] = self._sched_state.get("sms_seq", 0) + 1
            self.send_sms_banner(f"HEART scheduled interruption {self._sched_state['sms_seq']}")
        elif kind == "background":
            pkg = package_name or self._foreground_package()
            self.background_app(hold_sec, pkg)
        elif kind in self.pulse_handlers:
            self.pulse_handlers[kind](hold_sec)
        else:
            raise ValueError(f"no handler for interruption kind '{kind}'")

    def start_interruption_schedule(self, kinds: Any = "call", per_minute: float = 2.0,
                                    package_name: Optional[str] = None, pattern: str = "uniform",
                                    seed: Optional[int] = None, duration_sec: Optional[float] = None,
                                    first_delay_sec: float = 1.0) -> Dict[str, Any]:
        """Fires interruptions repeatedly: per_minute of them, rotating through kinds.

        pattern "uniform" spaces them evenly (60/per_minute s); "poisson" draws exponential gaps with
        that mean from a seeded RNG, so a run can be repeated exactly. Each interruption ends before
        the next starts (a call rings for at most half the gap, then is hung up). The schedule stops
        on stop_interruption_schedule(), revert(), after duration_sec, or after a 1 h safety TTL.
        """
        if isinstance(kinds, str):
            kinds = self.schedule_kinds(kinds) or [kinds.strip().lower()]
        kinds = [str(k).strip().lower() for k in kinds if str(k).strip()]
        known = {k for k, _ in self._KIND_KEYWORDS}
        bad = [k for k in kinds if k not in known or (k not in ("call", "sms", "background") and k not in self.pulse_handlers)]
        per_minute = float(per_minute)
        if not kinds or bad or per_minute <= 0 or pattern not in ("uniform", "poisson"):
            self.logger.record("INTERRUPTION_SCHEDULE", "INTERRUPTION_SCHEDULE_START", {
                "kinds": kinds, "per_minute": per_minute, "pattern": pattern,
                "error": f"unsupported kinds {bad}" if bad else "kinds, per_minute > 0 and pattern uniform|poisson required",
            }, status="FAILED")
            return self.get_interruption_schedule()

        self.stop_interruption_schedule()
        per_minute = min(per_minute, float(self.SCHEDULE_MAX_PER_MINUTE))
        mean_gap = 60.0 / per_minute
        ttl = float(duration_sec) if duration_sec else float(self.SCHEDULE_DEFAULT_TTL_SEC)
        if seed is None:
            seed = int(time.time())
        rng = random.Random(seed)
        self._sched_stop.clear()
        self._sched_state = {
            "kinds": kinds, "per_minute": per_minute, "mean_gap_sec": round(mean_gap, 3), "pattern": pattern,
            "seed": seed, "package_name": package_name, "started_epoch": time.time(), "ends_epoch": time.time() + ttl,
            "fired": 0, "last": None, "errors": 0,
        }

        def _loop():
            wait = max(0.0, float(first_delay_sec))
            n = 0
            while not self._sched_stop.wait(wait):
                if time.time() >= self._sched_state["ends_epoch"]:
                    self.logger.record("INTERRUPTION_SCHEDULE", "INTERRUPTION_SCHEDULE_EXPIRED",
                                       {"fired": self._sched_state["fired"]})
                    self._sched_state["running"] = False
                    return
                gap = mean_gap if pattern == "uniform" else rng.expovariate(1.0 / mean_gap)
                gap = max(self.SCHEDULE_MIN_GAP_SEC, gap)
                kind = kinds[n % len(kinds)]
                hold = min(4.0, gap / 2.0)
                t0 = time.time()
                try:
                    self._pulse(kind, hold, package_name)
                    self._sched_state["fired"] += 1
                    self._sched_state["last"] = {"kind": kind, "epoch": t0, "seq": n + 1}
                    self.logger.record("INTERRUPTION_SCHEDULE", "SCHEDULED_INTERRUPTION_FIRED",
                                       {"kind": kind, "seq": n + 1, "next_gap_sec": round(gap, 2)})
                except Exception as exc:  # keep the schedule alive through one failed pulse
                    self._sched_state["errors"] += 1
                    self.logger.record("INTERRUPTION_SCHEDULE", "SCHEDULED_INTERRUPTION_FIRED",
                                       {"kind": kind, "seq": n + 1, "error": str(exc)}, status="FAILED")
                n += 1
                wait = max(0.0, gap - (time.time() - t0))

        self._sched_state["running"] = True
        self.is_active = True
        self.current_state["interruption_schedule"] = {k: self._sched_state[k] for k in ("kinds", "per_minute", "pattern", "seed")}
        self.logger.record("INTERRUPTION_SCHEDULE", "INTERRUPTION_SCHEDULE_STARTED", {
            "kinds": kinds, "per_minute": per_minute, "mean_gap_sec": round(mean_gap, 3),
            "pattern": pattern, "seed": seed, "duration_sec": ttl,
        })
        self._sched_thread = threading.Thread(target=_loop, daemon=True, name="c1-interruption-schedule")
        self._sched_thread.start()
        return self.get_interruption_schedule()

    def stop_interruption_schedule(self) -> Dict[str, Any]:
        thread = self._sched_thread
        running = thread is not None and thread.is_alive()
        self._sched_stop.set()
        if thread is not None:
            thread.join(timeout=15)   # a pulse in progress finishes (e.g. the call is hung up)
        self._sched_thread = None
        if self._sched_state:
            self._sched_state["running"] = False
        self.current_state.pop("interruption_schedule", None)
        if running:
            self.logger.record("INTERRUPTION_SCHEDULE", "INTERRUPTION_SCHEDULE_CLEARED",
                               {"fired": self._sched_state.get("fired", 0)})
        return self.get_interruption_schedule()

    def get_interruption_schedule(self) -> Dict[str, Any]:
        running = self._sched_thread is not None and self._sched_thread.is_alive()
        return {**self._sched_state, "running": running}

    def _get_auth_token(self) -> str:
        token_path = os.path.expanduser("~/.emulator_console_auth_token")
        if os.path.exists(token_path):
            try:
                with open(token_path, "r", encoding="utf-8") as f:
                    return f.read().strip()
            except Exception:
                pass
        return ""

    def _send_console_cmd(self, command: str) -> str:
        if self.adb.is_simulated:
            return f"SIMULATED_OK: {command}"

        try:
            sock = socket.create_connection(("127.0.0.1", self.port), timeout=4)
            sock.recv(1024)
            if self.auth_token:
                sock.sendall(f"auth {self.auth_token}\n".encode("utf-8"))
                time.sleep(0.1)
                sock.recv(1024)
            sock.sendall(f"{command}\n".encode("utf-8"))
            time.sleep(0.15)
            cmd_resp = sock.recv(1024).decode("utf-8", errors="ignore")
            sock.sendall("quit\n".encode("utf-8"))
            sock.close()
            return cmd_resp.strip()
        except Exception:
            return f"SOCKET_FALLBACK: {self.adb.run_emulator_cmd(command)}"

    @injection
    def trigger_incoming_call(self, phone_number: str = "15555215554") -> None:
        """Triggers incoming call interruption on emulator via GSM or on hardware via dialer intent and notification banner."""
        clean_number = "".join(filter(str.isdigit, str(phone_number))) or "15555215554"
        self.active_call_number = clean_number

        is_emu = not self.adb.is_simulated and ADBClient.is_emulator_serial(self.adb.device_id)
        if is_emu:
            resp = self.adb.run_emulator_cmd(f"gsm call {clean_number}")
        elif not self.adb.is_simulated:
            # Physical Device: Post real incoming call notification banner without launching outgoing dialer
            self.adb.run_shell("am force-stop com.google.android.dialer")
            self.adb.run_shell(f'cmd notification post -t "Incoming call" -S bigtext call_tag "+{clean_number}: Incoming cellular call ringing..."')
            resp = "PHYSICAL_DEVICE_INCOMING_CALL_BANNER"
        else:
            resp = self._send_console_cmd(f"gsm call {clean_number}")

        self.is_active = True
        self.logger.record("INTERRUPTION_CALL", "INCOMING_CALL_RINGING", {
            "number": clean_number,
            "response": resp
        })

    @injection
    def accept_call(self) -> bool:
        """Answers the active ringing call using Android KEYCODE_CALL (Keyevent 5)."""
        error = self.rejection(self.adb.run_shell("input keyevent 5"))
        self.logger.record("INTERRUPTION_CALL", "CALL_ACCEPTED",
                           {"action": "KEYCODE_CALL", **({"error": error} if error else {})},
                           status="FAILED" if error else "APPLIED")
        return error is None

    @injection
    def dismiss_call(self, phone_number: Optional[str] = None) -> None:
        """Declines or terminates the call. `gsm cancel` does both; KEYCODE_ENDCALL after it finds no
        call any more, and then turns the screen off under the test."""
        target = phone_number or self.active_call_number or "15555215554"
        clean_number = "".join(filter(str.isdigit, str(target)))
        is_emu = not self.adb.is_simulated and ADBClient.is_emulator_serial(self.adb.device_id)
        if is_emu:
            resp = self.adb.run_emulator_cmd(f"gsm cancel {clean_number}")
        elif not self.adb.is_simulated:
            self.adb.run_shell("am force-stop com.google.android.dialer")
            self.adb.run_shell('cmd notification post -t "Call Ended" call_tag "Call disconnected"')
            resp = "PHYSICAL_DEVICE_DISMISSED"
        else:
            resp = self._send_console_cmd(f"gsm cancel {clean_number}")

        self.active_call_number = None
        self.logger.record("INTERRUPTION_CALL", "CALL_TERMINATED", {
            "number": clean_number,
            "response": resp
        })

    terminate_call = dismiss_call

    @injection
    def send_sms_banner(self, message: str, sender: str = "15555215554", force_fail: bool = False) -> None:
        """Sends an SMS message notification banner."""
        src = "INVALID_SENDER" if force_fail else "".join(filter(str.isdigit, str(sender))) or "15555215554"
        clean_msg = message.replace('"', '').replace("'", "")

        is_emu = not self.adb.is_simulated and ADBClient.is_emulator_serial(self.adb.device_id)
        if is_emu:
            resp = self.adb.run_emulator_cmd(f"sms send {src} {clean_msg}")
            status = "APPLIED"
        elif not self.adb.is_simulated:
            # Physical Device: Post real heads-up notification banner (tag before text per Android cmd notification syntax)
            self.adb.run_shell(f'cmd notification post -t "SMS from +{src}" -S bigtext sms_tag "{clean_msg}"')
            resp = "PHYSICAL_DEVICE_NOTIFICATION_BANNER"
            status = "APPLIED"
        else:
            resp = self._send_console_cmd(f"sms send {src} {clean_msg}")
            status = "FAILED_AT_MODEM" if "KO:" in resp else "APPLIED"

        self.logger.record("INTERRUPTION_SMS", "SMS_NOTIFICATION_BANNER", {
            "sender": src,
            "message": clean_msg,
            "response": resp
        }, status=status)


    def trigger_sms_notification(self, message: str = "Verification code", sender: str = "15555215554") -> None:
        """Alias for send_sms_banner."""
        self.send_sms_banner(message=message, sender=sender)

    def trigger_sms(self, sender: str = "15550192831", message: str = "Verification code: 849-204") -> None:
        """Sends SMS banner supporting (sender, message) or (message, sender)."""
        if any(c.isalpha() for c in str(sender)) and not any(c.isalpha() for c in str(message)):
            message, sender = sender, message
        self.send_sms_banner(message=message, sender=sender)

    send_sms = trigger_sms

    @injection
    def background_app(self, duration_sec: float = 3.0, package_name: Optional[str] = None) -> bool:
        """Sends active app to background via Home button, pauses, then reopens app.

        Phones that deny key events to adb get the launcher's HOME intent instead, which
        backgrounds the app the same way and needs no extra permission.
        """
        method = "KEYCODE_HOME"
        error = self.rejection(self.adb.run_shell("input keyevent 3"))
        if error:
            method = "HOME_INTENT"
            error = self.rejection(self.adb.run_shell(
                "am start -a android.intent.action.MAIN -c android.intent.category.HOME"))
        self.logger.record("INTERRUPTION_LIFECYCLE", "APP_BACKGROUNDED",
                           {"duration_sec": duration_sec, "method": method, **({"error": error} if error else {})},
                           status="FAILED" if error else "APPLIED")
        if error:
            return False

        if duration_sec > 0:
            time.sleep(duration_sec)

        if package_name:
            self.resume_app(package_name)
        return True

    @injection
    def resume_app(self, package_name: str) -> None:
        """Resumes target package to foreground via monkey launcher intent."""
        self.adb.run_shell(ADBClient.keep_rotation_lock(
            f"monkey -p {package_name} -c android.intent.category.LAUNCHER 1"))
        self.logger.record("INTERRUPTION_LIFECYCLE", "APP_RESUMED", {"package": package_name})

    @injection
    def trigger_doze_mode(self, enabled: bool = True) -> None:
        """Forces system into deep Android Doze mode."""
        if enabled:
            self.adb.run_shell("dumpsys deviceidle force-idle")
        else:
            # unforce alone leaves the device parked in deep IDLE until the next motion/screen
            # event; disable+enable resets the Doze state machine so reset_all really exits Doze.
            self.adb.run_shell("dumpsys deviceidle unforce; dumpsys deviceidle disable >/dev/null; "
                               "dumpsys deviceidle enable >/dev/null")
        self.logger.record("INTERRUPTION_DOZE", "SYSTEM_DOZE_TRANSITION", {"force_idle": enabled})

    @injection
    def trigger_app_standby(self, package_name: str, bucket: str = "rare") -> None:
        """Sets app standby bucket: 'active', 'working_set', 'frequent', 'rare'."""
        self.adb.run_shell(f"am set-standby-bucket {package_name} {bucket}")
        self.logger.record("INTERRUPTION_STANDBY", "APP_STANDBY_BUCKET_SET", {
            "package": package_name,
            "bucket": bucket
        })

    @injection
    def revert(self) -> bool:
        """Restores interruption state (stops the schedule, dismisses active calls, restores Doze)."""
        self.stop_interruption_schedule()
        if self.active_call_number:
            self.dismiss_call()
        self.trigger_doze_mode(False)
        self.is_active = False
        self.current_state.clear()
        self.logger.record("INTERRUPTION", "INTERRUPTIONS_CLEARED", {})
        return True
