"""Wiring between the engine and a real device.

The controller takes `dispatch` and the probe takes `read_signature` as plain
callables, so every test runs with stubs and no hardware. These are the two
adapters that put a real phone behind those callables.
"""
import time
from dataclasses import asdict

from bridge.fault_monitor import FaultMonitor
from bridge.frame_probe import FrameProbe, HealthBaseline
from bridge.hierarchy import parse_hierarchy, tappable_targets
from bridge.latency_probe import LatencyProbe, hierarchy_signature


class AdbDispatcher:
    """Performs the engine's touches on an attached device."""

    def __init__(self, bridge):
        self.bridge = bridge
        self.dispatched = 0

    holds = True    # accepts how long the finger stays down

    def __call__(self, x, y, pre_delay=0.0, touch_s=None):
        held = {} if touch_s is None else {"touch_s": touch_s}
        self.bridge.execute_tap(x, y, pre_delay, **held)
        self.dispatched += 1

    def swipe(self, path, duration_s, pre_delay=0.0):
        sent_as = self.bridge.execute_swipe(path, duration_s, pre_delay)
        self.dispatched += 1
        return sent_as


def live_probe(bridge, **kwargs):
    """A LatencyProbe reading the real screen over ADB."""
    return LatencyProbe(lambda: hierarchy_signature(bridge), **kwargs)


def frame_probe(device, package, baseline_path=None):
    """The probe every live run uses: frames, crashes and ANRs, judged against
    this app's own healthy floors when calibrate_probe.py has measured them."""
    baseline = HealthBaseline.read_json(baseline_path) if baseline_path else None
    if baseline is None:
        print("[probe] no --baseline: using provisional healthy floors; "
              "run calibrate_probe.py for this app and phone")
    return FrameProbe(device, package, baseline=baseline,
                      faults=FaultMonitor(device, package))


def probe_conditions(probe, baseline_path=None):
    """What a reader needs to interpret the provocation values of a run."""
    return {"baseline": asdict(probe.baseline),
            "baseline_source": baseline_path or "provisional defaults"}


def screen_scale(device):
    """Pixels per millimetre of this phone's screen, or None if it does not say.
    Android reports the density in dots per inch."""
    words = (device.shell("wm", "density") or "").replace(":", " ").split()
    dpi = next((float(w) for w in words if w.replace(".", "", 1).isdigit()), None)
    return dpi / 25.4 if dpi else None


def _focused(device):
    """The 'package/Activity' that has the focus now, or None.

    Only the displays part of `dumpsys window` is read. The full report opens
    with a copy of the screen as it was at the last ANR, so after any freeze its
    first focus line names an old page. `mFocusedApp` is the fallback because a
    system window (notification shade, keyguard) can hold `mCurrentFocus`
    without owning an app.

    Android writes the same page as `com.app/.Main` in one of the two lines and
    as `com.app/com.app.Main` in the other; the long form is always returned.
    """
    out = device.shell("dumpsys", "window", "displays") or ""
    if "mCurrentFocus" not in out and "mFocusedApp" not in out:
        out = device.shell("dumpsys", "window") or ""       # no such part here
        out = out[max(0, out.rfind("WINDOW MANAGER DISPLAY CONTENTS")):]
    for key in ("mCurrentFocus", "mFocusedApp"):
        for line in out.splitlines():
            if key in line and "/" in line:
                token = next((t for t in reversed(line.split()) if "/" in t), None)
                if token:
                    package, _, activity = token.strip().strip("{},").partition("/")
                    if activity.startswith("."):
                        activity = package + activity
                    return f"{package}/{activity}"
    return None


def foreground_package(device):
    """Package owning the current foreground window, or None if undetermined.

    The explorer uses this to tell when Back has left the app under test; the
    runners use it to find the app when `--package` is omitted.
    """
    focused = _focused(device)
    return focused.split("/")[0] if focused else None


def foreground_activity(device):
    """The ``package/Activity`` of the current foreground activity, or None.

    Like :func:`foreground_package` but keeps the activity, so replay can verify
    it is on the expected *screen* without a screenshot, which a stuck shade or a
    photo-heavy screen would corrupt. Returns e.g.
    ``com.example.app/com.example.app.Main``.
    """
    return _focused(device)


def wait_until_usable(bridge, package, timeout_s=30.0, every_s=0.5,
                      clock=time.monotonic, sleep=time.sleep):
    """Wait until `package` shows a page with something to tap; False if it never does.

    Used after a cold start. A fixed wait is either wasted or too short: a splash
    screen can last seven seconds. The same page must be seen twice in a row, so
    a splash screen that has a button of its own is not mistaken for the app.
    """
    before, end = None, clock() + timeout_s
    while True:
        page = foreground_activity(bridge.device)
        if (page and page.split("/")[0] == package
                and tappable_targets(parse_hierarchy(bridge.dump_ui_hierarchy()))):
            if page == before:
                return True
            before = page
        else:
            before = None
        if clock() >= end:
            return False
        sleep(every_s)


def warn_if_disturbed(device):
    """Say so if messages can pop up; True if they can.

    A pop-up covers the top of the screen for a few seconds. A tap meant for a
    button there would answer or open a private message instead, and a recording
    would show it. Unknown (None, or a phone without the setting) says nothing.
    """
    on = (device.shell("settings", "get", "global", "zen_mode") or "").strip()
    if on != "0":
        return False
    print("[phone] WARNING: Do Not Disturb is off. A message can pop up under a tap; "
          "turn it on before running on a phone in use")
    return True
