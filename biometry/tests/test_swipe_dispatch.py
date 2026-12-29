"""A swipe from the controller to the device, and what is written down about it."""
import pytest

from bridge import gesture_driver
from bridge.adb_bridge import ADBBridge
from bridge.device import AdbDispatcher
from bridge.gesture_driver import GestureDriverError
from engine.controller import AdaptiveFeedbackController
from models.cognitive import StaticStress
from simulation.simulator import BiometricSimulator

PATH = [(10, 900, 0.0), (14, 500, 100.0), (10, 300, 200.0)]


class Device:
    def __init__(self):
        self.straight = []

    def shell(self, *args):
        return "Physical size: 1080x2400"

    def swipe(self, x1, y1, x2, y2, duration_ms):
        self.straight.append((x1, y1, x2, y2, duration_ms))


def bridge(monkeypatch, outcome):
    b = ADBBridge.__new__(ADBBridge)
    b.device, b._screen, sent = Device(), None, []

    def dispatch(device, events, screen):
        sent.append((events, screen))
        if isinstance(outcome, Exception):
            raise outcome

    monkeypatch.setattr(gesture_driver, "dispatch", dispatch)
    return b, sent


def test_the_whole_curve_is_sent(monkeypatch):
    b, sent = bridge(monkeypatch, "ok")
    assert b.execute_swipe(PATH, 0.2) == "curve"
    events, screen = sent[0]
    assert [(e.x, e.y, e.t_ms) for e in events] == PATH and screen == (1080, 2400)
    assert b.device.straight == []


def test_a_device_without_the_tool_gets_a_straight_swipe_and_it_is_said(monkeypatch):
    b, _ = bridge(monkeypatch, GestureDriverError("not found", injected=None))
    assert b.execute_swipe(PATH, 0.2) == "straight"
    assert b.device.straight == [(10, 900, 10, 300, 200.0)]


def test_a_half_sent_gesture_is_not_sent_twice(monkeypatch):
    b, _ = bridge(monkeypatch, GestureDriverError("cut off", injected=7))
    with pytest.raises(GestureDriverError):
        b.execute_swipe(PATH, 0.2)
    assert b.device.straight == []


class Probe:
    last_signal = "smooth"

    def __init__(self): self.notes = []
    def read_signature(self): return None
    def note_action(self, landed, input_s): self.notes.append((landed, input_s))
    def provocation(self, o): return 0.0

    def observe(self, before=None):
        class O:
            ui_delay_ms, changed, contended = 10.0, True, False
        return O()


class Bridge:
    def __init__(self): self.paths = []

    def execute_swipe(self, path, duration_s, pre_delay):
        self.paths.append((path, duration_s))
        return "curve"


def controller(stress=0.05, **kw):
    b, probe = Bridge(), Probe()
    c = AdaptiveFeedbackController(BiometricSimulator(seed=4), StaticStress(stress),
                                   probe, AdbDispatcher(b), clock=lambda: 0.0, **kw)
    return c, b, probe


def test_a_swipe_is_recorded_with_its_type_and_final_point():
    c, b, probe = controller()
    r = c.swipe(500, 1800, 500, 900, label="list")
    assert (r.gesture, r.target_element_id, r.sent_as) == ("swipe", "list", "curve")
    assert (r.end_x, r.end_y) == tuple(b.paths[0][0][-1][:2])
    assert abs(r.end_y - 900) < 150 and r.y > r.end_y
    assert r.sent_path == [list(p) for p in b.paths[0][0]]
    assert probe.notes == [(True, None)]    # the tool's start-up is not the app's delay
    assert c.timeline.to_dict()["records"][0]["gesture"] == "swipe"


def test_a_tap_says_it_is_a_tap():
    c, _, _ = controller()
    c.dispatch = lambda x, y, d: None
    r = c.act({"id": "b", "x": 5, "y": 5, "width": 50, "height": 50})
    assert r.gesture == "tap" and r.end_x is None and r.sent_path is None


def test_replay_scrolls_the_mapped_distance_and_records_the_personas_own():
    c, b, _ = controller(stress=0.9, land_taps=True)
    r = c.swipe(500, 1800, 500, 900, mapped_path=[list(p) for p in PATH])
    assert b.paths == [(PATH, 0.2)]
    assert r.end_y != 300 and r.sent_path[-1] == [10, 300, 200.0]


def test_raw_replay_sends_the_personas_own_gesture():
    c, b, _ = controller(stress=0.9)
    c.swipe(500, 1800, 500, 900, mapped_path=PATH)
    assert b.paths[0][0] != PATH
