"""bridge.gesture_driver: monkey-script replay of IF-C2-to-Driver events (no device).

A fake device records every adb call, so the push / run / cleanup sequence and
the injected-count check are exercised exactly as on hardware.
"""
from types import SimpleNamespace

import pytest

from bridge.gesture_driver import (GestureDriverError, build_script, dispatch,
                                   recent_touches, schedule, screen_size,
                                   validate_events)
from engine.events import DOWN, MOVE, UP, MotionEvent, compile_path
from models.profiles import build_engine


def _events(times, xs=None):
    """DOWN, MOVE..., UP at the given times; x defaults to 100 + i."""
    n = len(times)
    kinds = [DOWN] + [MOVE] * (n - 2) + [UP]
    xs = xs or [100.0 + i for i in range(n)]
    return [MotionEvent(k, x, 500.0, t) for k, x, t in zip(kinds, xs, times)]


def _pointer_lines(script):
    return [ln for ln in script.splitlines() if ln.startswith("DispatchPointer(")]


def _action(line):
    return int(line[len("DispatchPointer("):].split(",")[2])


class FakeDevice:
    def __init__(self, monkey_out="Events injected: {n}", shell_out=None):
        self.calls = []
        self.monkey_out = monkey_out
        self.shell_out = shell_out or {}
        self.pushed = None

    def run(self, *args, check=False, timeout=60):
        self.calls.append((args, check))
        if args[0] == "push":
            with open(args[1], encoding="utf-8") as fh:
                self.pushed = fh.read()
            return SimpleNamespace(stdout="1 file pushed", returncode=0)
        if args[:3] == ("shell", "monkey", "-f"):
            n = sum(1 for ln in self.pushed.splitlines()
                    if ln.startswith(("DispatchPointer(", "UserWait(")))
            return SimpleNamespace(stdout=self.monkey_out.format(n=n), returncode=0)
        return SimpleNamespace(stdout="", returncode=0)

    def shell(self, *args, **kw):
        if isinstance(self.shell_out, Exception):
            raise self.shell_out
        return self.shell_out.get(args[0], "")


# --- validation & screen -----------------------------------------------------

def test_validate_accepts_a_compiled_path_and_rejects_bad_sequences():
    validate_events(compile_path([(0, 0, 0.0), (5, 5, 10.0), (9, 9, 20.0)]))
    with pytest.raises(GestureDriverError):
        validate_events([MotionEvent(DOWN, 0, 0, 0.0)])                    # too short
    with pytest.raises(GestureDriverError):
        validate_events([MotionEvent(UP, 0, 0, 0.0), MotionEvent(DOWN, 1, 1, 5.0)])
    with pytest.raises(GestureDriverError):
        validate_events(_events([0.0, 10.0, 5.0]))                         # time goes back


def test_screen_size_prefers_override_over_physical():
    assert screen_size(FakeDevice(shell_out={"wm": "Physical size: 1080x2400\n"})) == (1080, 2400)
    both = "Physical size: 1080x2400\nOverride size: 720x1600\n"
    assert screen_size(FakeDevice(shell_out={"wm": both})) == (720, 1600)
    with pytest.raises(GestureDriverError):
        screen_size(FakeDevice(shell_out={"wm": "garbage"}))


# --- scheduling ---------------------------------------------------------------

def test_schedule_keeps_cumulative_timing_within_a_millisecond():
    times = [i * 179.0 / 23 for i in range(24)]       # a fast 179 ms swipe, ~7.8 ms steps
    waits = schedule(_events(times), step_overhead_ms=1.0)
    assert waits[0] == 0 and all(w >= 0 for w in waits)
    played = sum(waits) + 1.0 * (len(times) - 1)
    assert abs(played - times[-1]) <= 1.0


def test_schedule_without_overhead_reproduces_the_gaps():
    times = [0.0, 10.0, 25.0, 40.0]
    assert schedule(_events(times), step_overhead_ms=0.0) == [0, 10, 15, 15]


def test_steps_faster_than_the_overhead_get_no_wait_and_later_steps_catch_up():
    times = [0.0, 0.5, 1.0, 1.5, 30.0]
    waits = schedule(_events(times), step_overhead_ms=1.0)
    assert waits[1:4] == [0, 0, 0]
    assert abs(sum(waits) + 4 * 1.0 - 30.0) <= 1.0


# --- script -------------------------------------------------------------------

def test_script_has_one_pointer_line_per_event_with_correct_actions():
    ev = _events([0.0, 10.0, 20.0, 30.0])
    script, injected = build_script(ev)
    lines = script.splitlines()
    assert lines[:4] == ["type= raw events", "count= 1", "speed= 1.0", "start data >>"]
    ptr = _pointer_lines(script)
    assert len(ptr) == len(ev)
    assert [_action(p) for p in ptr] == [0, 2, 2, 1]                     # DOWN MOVE MOVE UP
    waits = [ln for ln in lines if ln.startswith("UserWait(")]
    assert injected == len(ptr) + len(waits)


def test_points_are_clamped_onto_the_screen():
    ev = _events([0.0, 10.0, 20.0], xs=[-5.0, 540.0, 2000.0])
    ptr = _pointer_lines(build_script(ev, screen=(1080, 2400))[0])
    xs = [float(p.split(",")[3]) for p in ptr]
    assert xs == [0.0, 540.0, 1079.0]


def test_round_trip_with_the_real_gesture_producer():
    sim, _ = build_engine("tremor", seed=11, px_per_mm=16.54)
    g = sim.simulate_swipe(540, 1700, 540, 800, stress=0.8)
    ev = compile_path(g["path"])
    ptr = _pointer_lines(build_script(ev, screen=(1080, 2400))[0])
    assert len(ptr) == len(g["path"])
    first = [float(v) for v in ptr[0][len("DispatchPointer("):].split(",")[3:5]]
    assert first == pytest.approx(list(g["path"][0][:2]), abs=0.06)
    assert _action(ptr[-1]) == 1


# --- dispatch -----------------------------------------------------------------

def test_dispatch_pushes_runs_once_and_removes_the_script():
    dev = FakeDevice()
    ev = _events([0.0, 10.0, 20.0, 30.0])
    sent = dispatch(dev, ev, screen=(1080, 2400))
    kinds = [c[0][:3] for c in dev.calls]
    assert kinds[0][0] == "push" and dev.calls[0][1] is True                # push must succeed
    assert ("shell", "monkey", "-f") in kinds
    remote = dev.calls[0][0][2]
    assert dev.calls[-1][0] == ("shell", "rm", "-f", remote)                # cleaned up last
    assert dev.pushed == build_script(ev, (1080, 2400))[0]
    assert sent["injected"] == sent["script_events"]
    assert sent["events"] == 4


def test_dispatch_fails_loudly_if_monkey_skipped_lines_and_still_cleans_up():
    dev = FakeDevice(monkey_out="Events injected: 0")
    with pytest.raises(GestureDriverError, match="injected 0 of"):
        dispatch(dev, _events([0.0, 10.0, 20.0]))
    assert dev.calls[-1][0][:3] == ("shell", "rm", "-f")


def test_dispatch_fails_if_monkey_reports_nothing():
    dev = FakeDevice(monkey_out="monkey: not found")
    with pytest.raises(GestureDriverError, match="injected no of"):
        dispatch(dev, _events([0.0, 10.0, 20.0]))


# --- readback -----------------------------------------------------------------

_DUMP = """Input Dispatcher State:
  RecentQueue: length=4
    MotionEvent(deviceId=-1, eventTime=1000000000, source=TOUCHSCREEN, displayId=0, action=MOVE, pointers=[0: (540.0, 1500.0)]), age=5ms
    KeyEvent(deviceId=-1, eventTime=1005000000, source=KEYBOARD, action=DOWN), age=4ms
    MotionEvent(deviceId=-1, eventTime=1011000000, source=TOUCHSCREEN, displayId=0, action=MOVE), age=3ms
    MotionEvent(deviceId=-1, eventTime=1022000000, source=TOUCHSCREEN, displayId=0, action=UP, pointers=[0: (540.0, 1300.0)]), age=1ms
  PendingEvent: <none>
    MotionEvent(deviceId=-1, eventTime=9999000000, source=TOUCHSCREEN, displayId=0, action=DOWN)
"""


def test_recent_touches_reads_only_the_recent_queue():
    got = recent_touches(FakeDevice(shell_out={"dumpsys": _DUMP}))
    assert [g["action"] for g in got] == ["move", "move", "up"]             # key event skipped
    assert [g["t_ms"] for g in got] == [1000.0, 1011.0, 1022.0]
    assert (got[0]["x"], got[0]["y"]) == (540.0, 1500.0)
    assert got[1]["x"] is None                                              # no pointers printed


def test_recent_touches_degrades_to_empty_never_raises():
    assert recent_touches(FakeDevice(shell_out={"dumpsys": "no queue here"})) == []
    assert recent_touches(FakeDevice(shell_out=RuntimeError("adb gone"))) == []


def test_recent_touches_on_a_phone_that_only_tells_ages():
    dump = ("  RecentQueue: length=3\n    MotionEvent, age=40ms\n"
            "    MotionEvent, age=29ms\n    MotionEvent, age=18ms\n  PendingEvent: <none>\n")
    got = recent_touches(FakeDevice(shell_out={"dumpsys": dump}))
    assert [t["t_ms"] for t in got] == [-40.0, -29.0, -18.0]
    assert all(t["action"] is None and t["x"] is None for t in got)
