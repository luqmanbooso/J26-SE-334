"""C2's side of IF-C2-to-C3: the action-complete trigger.

C3's oracle exposes `POST /api/oracle/trigger` (202, enqueued) and captures
the screen when a trigger arrives. Three timing rules make that capture worth
having, all enforced here rather than hoped for:

1. **Injection must be complete.** The controller calls the notifier only
   after the dispatcher has returned — `input swipe` blocks for the gesture's
   whole duration, and a rage burst notifies once, after its last re-tap,
   never per sub-tap.

2. **The frame must have settled.** A trigger fired the same millisecond as
   a tremor-swipe lands captures motion blur and transitional hierarchies.
   The notifier waits `settle_ms` (default 200, per the agreed 150-250 band)
   before posting, so C3 photographs the resting frame.

3. **C2 waits for the capture.** C3 answers once it has the screenshot and the
   hierarchy, and reading a hierarchy takes seconds on a slow device (4.4 s on a
   busy emulator). Giving up earlier would count a delivered trigger as failed,
   and the next touch would change the screen under C3's capture.

A capture is telemetry, not control flow: a dead or absent oracle must never
break the engine's loop, so failures are counted and reported, not raised.
"""
import json
import time
import urllib.request
from datetime import datetime

from engine.controller import SCHEMA_VERSION


def new_session_id(name):
    """A session name no earlier run has used. C3 answers a repeated action id
    with the old capture, so a second run under the same name gets none."""
    return "{}-{}".format(name, datetime.now().strftime("%Y%m%d-%H%M%S-%f"))


def observation(record):
    """FR9's gesture type and final point, and what else C3 and C4 need of an
    action. It goes in C3's open-ended field, so C3's format does not change."""
    return {
        "schema_version": SCHEMA_VERSION,
        "gesture_type": record.gesture,
        "final_point": dict(zip("xy", record.sent_end)),
        "hit": record.sent_hit,
        "repeat_taps": record.rage_taps,
        "cognitive_state": record.cognitive_state,
        "app_signal": record.signal,
        "response_ms": record.response_ms,
        "locator": record.locator,
    }


def faults_from_c1(base_url, timeout_s=1.0):
    """For OracleNotifier: asks C1's server which perturbations were in effect.
    An absent C1 gives none; it never stops a run."""
    url = base_url.rstrip("/") + "/api/perturbation/in_effect"

    def ask(epoch_ms):
        try:
            with urllib.request.urlopen(f"{url}?at_epoch_ms={int(epoch_ms)}", timeout=timeout_s) as resp:
                return json.loads(resp.read().decode("utf-8"))["event_ids"]
        except Exception:
            return []
    return ask


class OracleNotifier:
    """Posts one C2TriggerPayload per completed action to C3's oracle."""

    def __init__(self, base_url, session_id="live_session", settle_ms=200.0,
                 timeout_s=10.0, sleep=time.sleep, device_serial=None,
                 app_package=None, faults_in_effect=None, active_faults=None):
        self.url = base_url.rstrip("/") + "/api/oracle/trigger"
        self.session_id = session_id
        self.settle_ms = settle_ms
        self.timeout_s = timeout_s
        self.sleep = sleep
        self.device_serial = device_serial
        self.app_package = app_package
        # Two ways to name C1's faults: by the time of the action, or those in force when it is sent.
        self.faults_in_effect = faults_in_effect    # (epoch_ms) -> ids, or None without C1
        self.active_faults = active_faults          # () -> ids
        self.sent = 0
        self.failed = 0
        self._action_seq = 0

    def __call__(self, record):
        """Notify C3 that one action (tap, burst or gesture) has completed."""
        self._action_seq += 1
        if self.settle_ms > 0:
            self.sleep(self.settle_ms / 1000.0)
        payload = {
            "action_id": f"{self.session_id}-{self._action_seq:04d}",
            "session_id": self.session_id,
            "target_element_id": record.target_element_id or None,
            "stress_level": record.stress_s,
            "delay_ms": self.settle_ms,     # the settle this trigger waited
            "device_serial": self.device_serial,
            "app_package": self.app_package,
            "action_started_epoch_ms": record.started_epoch_ms,
            "action_completed_epoch_ms": record.completed_epoch_ms,
            "observation": observation(record),
        }
        if self.faults_in_effect is not None:
            payload["perturbation_event_ids"] = self.faults_in_effect(record.started_epoch_ms)
        elif self.active_faults is not None:
            payload["perturbation_event_ids"] = list(self.active_faults())
        req = urllib.request.Request(
            self.url, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                ok = 200 <= resp.status < 300
        except Exception:
            ok = False
        if ok:
            self.sent += 1
        else:
            self.failed += 1
            if self.failed in (1, 10, 100):   # loud, but never fatal
                print(f"[oracle] trigger POST failing (count={self.failed}) "
                      f"-> {self.url}")
        return ok
