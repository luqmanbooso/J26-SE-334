"""Pausing the app on purpose: the right taps, the right length, never left asleep."""
import pytest

from bridge.checked_device import PhoneGone
from bridge.freezer import AppFreezer, parse_actions


class Device:
    serial, adb = "X1", "adb"

    def __init__(self, debuggable=True, gone=False):
        self.debuggable, self.gone, self.sent = debuggable, gone, []

    def shell(self, *args):
        if self.gone:
            raise PhoneGone("shell")
        self.sent.append(" ".join(args))
        if args[0] == "pidof":
            return "4321\n"
        if args[-1] == "id":
            return "uid=10123(u0_a123)" if self.debuggable else "run-as: not debuggable"
        return ""


class Probe:
    def read_signature(self):
        return "before"


class Hand:
    holds = True

    def __init__(self):
        self.touches = []

    def __call__(self, x, y, pre_delay=0.0, touch_s=None):
        self.touches.append((x, y, pre_delay, touch_s))

    def swipe(self, path, duration_s, pre_delay=0.0):
        return "curve"


def rig(actions, device=None, **kw):
    device, started = device or Device(), []
    freezer = AppFreezer(device, "com.app", actions, start=lambda argv, **_: started.append(argv[-1]), **kw)
    return freezer, freezer.watch(Probe()), freezer.wrap(Hand()), device, started


def test_actions_are_written_as_the_runner_prints_them():
    assert parse_actions("3-5,8") == {3, 4, 5, 8}


def test_only_the_chosen_actions_find_the_app_paused():
    _, probe, hand, device, started = rig({1, 2})
    for _ in range(4):
        assert probe.read_signature() == "before"
        hand(10, 20, 0.3, 0.1)
    stops = [c for c in device.sent if "STOP" in c]
    assert stops == ["run-as com.app kill -STOP 4321"] * 2
    assert len(started) == 2 and len(hand.dispatch.touches) == 4


def test_the_app_stays_asleep_for_the_whole_pause_after_the_touch():
    _, probe, hand, _, started = rig({0}, hold_s=2.6)
    probe.read_signature()
    hand(10, 20, 0.3, 0.1)
    assert started == ["sleep 3.00; run-as com.app kill -CONT 4321"]


def test_a_rage_burst_wakes_the_app_once():
    _, probe, hand, _, started = rig({0})
    probe.read_signature()
    for _ in range(4):
        hand(10, 20, 0.1, 0.05)
    assert len(started) == 1


def test_a_swipe_wakes_the_app_too():
    _, probe, hand, _, started = rig({0}, hold_s=2.0)
    probe.read_signature()
    assert hand.swipe([(0, 0, 0)], 0.5, 0.5) == "curve"
    assert started[0].startswith("sleep 3.00;")


def test_the_run_says_that_the_app_was_paused():
    freezer, *_ = rig({3, 4})
    assert freezer.conditions() == {"paused_on_purpose": {"actions": [3, 4], "hold_s": 2.6}}


def test_a_release_build_is_refused_before_the_run():
    freezer, *_ = rig({0}, Device(debuggable=False))
    with pytest.raises(SystemExit, match="not a debug build"):
        freezer.check()


def test_a_pause_long_enough_for_an_anr_is_refused():
    with pytest.raises(ValueError):
        rig({0}, hold_s=5.0)


def test_the_app_is_woken_at_the_end_and_a_lost_phone_is_only_reported(capsys):
    freezer, *_, device, _ = rig({0})
    freezer.release()
    assert device.sent[-1] == "run-as com.app kill -CONT 4321"
    device.gone = True
    freezer.release()
    assert "by hand" in capsys.readouterr().out
