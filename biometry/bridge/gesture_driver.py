"""Replay IF-C2-to-Driver motion events on a real device — the missing consumer.

The engine compiles every gesture to a time-ordered DOWN / MOVE* / UP sequence
of display coordinates (engine/events.py, fed by models/gesture.py). Until now
nothing replayed it: live dispatch went out as `input swipe`, which only draws
a straight endpoint-to-endpoint line, so the bow, the tremor and the
minimum-jerk timing the model synthesizes never reached the device.

The two obvious drivers do not work on a modern, unrooted phone:
  * `sendevent` writes raw /dev/input events — SELinux denies the shell domain
    on Android 14 even though shell is in the `input` group, and each call is a
    separate process (~20 ms), slower than a whole 200 ms swipe.
  * `input motionevent` injects one event per JVM start (~100 ms each).

Android's own `monkey` tool, in script mode, injects raw `DispatchPointer`
events through the framework's input-injection API in ONE process, with
`UserWait` between them: no root, nothing to install, and it behaves on a
retail phone exactly as on the emulator. Measured on the API-34 emulator from
the dispatcher's own eventTimes, `UserWait(W)` yields a W + ~1 ms step, so the
waits are scheduled against a cumulative clock and the gesture keeps the
timing the model gave it.

Two honest limits. monkey's JVM start (~0.4-1.2 s) happens before the DOWN, so
it delays the gesture but does not distort it. And monkey silently skips any
script line it cannot parse (still exiting 0), so every dispatch checks that
the injected-event count matches the script.

Used by ADBBridge.execute_swipe for every swipe; taps do not need it.
"""
import os
import re
import tempfile
import time

from engine.events import DOWN, MOVE, UP

# DispatchPointer action codes (android.view.MotionEvent ACTION_DOWN/UP/MOVE).
_ACTION = {DOWN: 0, UP: 1, MOVE: 2}

# Each injected step costs some time on top of its UserWait: ~1 ms on the API-34
# emulator, ~2.4 ms on a Galaxy A22. The scheduler subtracts it so cumulative
# timing holds; `measured_overhead` finds it for the device in hand.
DEFAULT_STEP_OVERHEAD_MS = 1.0
MAX_STEP_OVERHEAD_MS = 6.0

_HEADER = ["type= raw events", "count= 1", "speed= 1.0", "start data >>"]


class GestureDriverError(RuntimeError):
    """The device did not receive the gesture as compiled.

    `injected` is how many script events it did receive, None if unknown."""

    def __init__(self, message, injected=None):
        super().__init__(message)
        self.injected = injected


def validate_events(events):
    """Reject anything but one DOWN, zero or more MOVEs and one UP, in time order."""
    if len(events) < 2:
        raise GestureDriverError("a gesture needs at least a DOWN and an UP")
    kinds = [e.kind for e in events]
    if kinds[0] != DOWN or kinds[-1] != UP or any(k != MOVE for k in kinds[1:-1]):
        raise GestureDriverError("events must be DOWN, MOVE*, UP — got %s" % kinds)
    times = [e.t_ms for e in events]
    if any(b < a for a, b in zip(times, times[1:])):
        raise GestureDriverError("event timestamps must be non-decreasing")


def screen_size(device):
    """(width, height) of the display the injected coordinates live in.

    An `Override size` (from `wm size W x H`) is the logical display, so it
    wins over the physical panel size when present.
    """
    out = device.shell("wm", "size") or ""
    found = dict(re.findall(r"(Physical|Override) size: (\d+x\d+)", out))
    size = found.get("Override") or found.get("Physical")
    if not size:
        raise GestureDriverError("could not read the screen size from `wm size`: %r" % out)
    w, h = size.split("x")
    return int(w), int(h)


def schedule(events, step_overhead_ms=DEFAULT_STEP_OVERHEAD_MS):
    """Whole-ms waits to insert before each event so the gesture keeps its timing.

    Tracks a cumulative clock rather than rounding each gap on its own, so
    neither UserWait's integer granularity nor the per-step overhead
    accumulates. A step faster than the overhead simply gets no wait, and
    later steps wait a little less to catch up.
    """
    waits = [0]
    clock = 0.0                              # when the previous event goes out
    for e in events[1:]:
        w = max(0, int(round(e.t_ms - clock - step_overhead_ms)))
        waits.append(w)
        clock += w + step_overhead_ms
    return waits


def build_script(events, screen=None, step_overhead_ms=DEFAULT_STEP_OVERHEAD_MS):
    """The monkey script for one gesture, and how many events it will inject.

    Coordinates are display pixels. When the screen size is known each point
    is clamped onto it — an endpoint scattered by the model can land a pixel
    past the edge, where no window would receive it.
    """
    validate_events(events)
    lines = list(_HEADER)
    injected = 0
    for e, w in zip(events, schedule(events, step_overhead_ms)):
        if w > 0:
            lines.append("UserWait(%d)" % w)
            injected += 1
        x, y = e.x, e.y
        if screen is not None:
            x = min(max(x, 0.0), screen[0] - 1.0)
            y = min(max(y, 0.0), screen[1] - 1.0)
        lines.append("DispatchPointer(0,%d,%d,%.1f,%.1f,1.0,1.0,0,1.0,1.0,0,0)"
                     % (int(round(e.t_ms)), _ACTION[e.kind], x, y))
        injected += 1
    return "\n".join(lines) + "\n", injected


def dispatch(device, events, screen=None, step_overhead_ms=DEFAULT_STEP_OVERHEAD_MS,
             remote_dir="/data/local/tmp"):
    """Replay one compiled gesture on the device; returns what was sent.

    Every adb call goes through the shared connection (`device.run`), so it
    holds the same exclusive device lock as the rest of the engine. The script
    is removed from the device whether or not monkey succeeded.
    """
    script, expected = build_script(events, screen, step_overhead_ms)
    fd, local = tempfile.mkstemp(prefix="c2_gesture_", suffix=".monkey")
    remote = "%s/%s" % (remote_dir.rstrip("/"), os.path.basename(local))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(script)
        device.run("push", local, remote, check=True)
        t0 = time.monotonic()
        out = device.run("shell", "monkey", "-f", remote, "1").stdout or ""
        wall_ms = (time.monotonic() - t0) * 1000.0
    finally:
        try:
            os.remove(local)
        except OSError:
            pass
        try:
            device.run("shell", "rm", "-f", remote)
        except Exception:
            pass                             # cleanup must never mask the real error
    m = re.search(r"Events injected: (\d+)", out)
    injected = int(m.group(1)) if m else None
    if injected != expected:
        raise GestureDriverError(
            "monkey injected %s of %d script events — the gesture did not replay as "
            "compiled" % ("no" if injected is None else injected, expected),
            injected=injected)
    return {
        "events": len(events),
        "script_events": expected,
        "injected": injected,
        "intended_ms": round(events[-1].t_ms, 2),
        "wall_ms_incl_monkey_start": round(wall_ms, 1),
    }


def measured_overhead(device, events, assumed_ms=DEFAULT_STEP_OVERHEAD_MS):
    """What a step really costs on this device, from the gesture just sent.

    Compares the time between the last touches the phone saw with the time that
    was planned for them. None if the phone does not tell or saw other touches.
    """
    seen = recent_touches(device)
    k = min(len(seen), len(events))
    if k < 5:
        return None
    planned = events[-1].t_ms - events[-k].t_ms
    took = seen[-1]["t_ms"] - seen[-k]["t_ms"]
    if planned <= 0 or not 0.5 * planned <= took <= 3.0 * planned:
        return None
    step = assumed_ms + (took - planned) / (k - 1)
    return min(MAX_STEP_OVERHEAD_MS, max(0.0, step))


_RECENT_TOUCH = re.compile(r"eventTime=(\d+), source=TOUCHSCREEN.*?action=(DOWN|MOVE|UP)")
_AGE = re.compile(r"MotionEvent, age=(\d+)ms")       # all a retail Android 13 tells
_POINTER = re.compile(r"pointers=\[0: \(([-\d.]+), ([-\d.]+)\)")


def recent_touches(device):
    """The input dispatcher's most recent touchscreen events, oldest first.

    Best-effort verification only: the dispatcher keeps its last ~10 events
    with the eventTime the app actually sees (and, on builds that print them,
    the pointer position). A retail Android 13 prints only each event's age, so
    there only the spacing in time is known. Returns [] if the dump format is not recognised —
    a missing readback never fails a dispatch.
    """
    try:
        dump = device.shell("dumpsys", "input") or ""
    except Exception:
        return []
    lines = dump.splitlines()
    head = next((i for i, ln in enumerate(lines) if "RecentQueue: length=" in ln), None)
    if head is None:
        return []
    m = re.search(r"length=(\d+)", lines[head])
    block = lines[head + 1: head + 1 + (int(m.group(1)) if m else 0)]
    out = []
    for ln in block:
        t = _RECENT_TOUCH.search(ln)
        if not t:
            age = _AGE.search(ln)
            if age:
                out.append({"t_ms": -float(age.group(1)), "action": None,
                            "x": None, "y": None})
            continue
        p = _POINTER.search(ln)
        out.append({"t_ms": int(t.group(1)) / 1e6, "action": t.group(2).lower(),
                    "x": float(p.group(1)) if p else None,
                    "y": float(p.group(2)) if p else None})
    return out
