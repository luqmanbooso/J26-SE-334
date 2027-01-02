"""A swipe from the controller to the device, and what is written down about it."""
import pytest

from bridge import gesture_driver
from bridge.adb_bridge import ADBBridge
from bridge.device import AdbDispatcher
from bridge.gesture_driver import GestureDriverError
from engine.controller import AdaptiveFeedbackController
from models.cognitive import StaticStress
from models.profiles import careful_engine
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
    b.device, b._screen, b._step_costs, sent = Device(), None, [], []

    def dispatch(device, events, screen, step_ms):
        sent.append((events, screen, step_ms))
        if isinstance(outcome, Exception):
            raise outcome

    monkeypatch.setattr(gesture_driver, "dispatch", dispatch)
    return b, sent


def test_the_whole_curve_is_sent(monkeypatch):
    b, sent = bridge(monkeypatch, "ok")
    assert b.execute_swipe(PATH, 0.2) == "curve"
    events, screen, _ = sent[0]
    assert [(e.x, e.y, e.t_ms) for e in events] == PATH and screen == (1080, 2400)
    assert b.device.straight == []


def test_the_first_swipes_tell_what_a_step_costs_on_this_phone(monkeypatch):
    b, sent = bridge(monkeypatch, "ok")
    path = [(10, 900 - 20 * i, 10.0 * i) for i in range(12)]
    # Ten touches, 9 steps of 10 ms planned. This phone really spends 2.5 ms on
    # a step, so a step takes 10 + 2.5 - (what the scheduler allowed for it).
    asked = []

    def touches(device):
        asked.append(1)
        return [{"t_ms": (12.5 - sent[-1][2]) * i} for i in range(10)]

    monkeypatch.setattr(gesture_driver, "recent_touches", touches)
    for _ in range(8):
        b.execute_swipe(path, 0.11)
    assert [s[2] for s in sent] == pytest.approx([1.0] + [2.5] * 7)
    assert len(asked) == 5                     # then it knows and stops asking


@pytest.mark.parametrize("seen", [[], [{"t_ms": 5000.0 * i} for i in range(10)]])
def test_a_phone_that_does_not_tell_keeps_the_default(monkeypatch, seen):
    b, sent = bridge(monkeypatch, "ok")
    monkeypatch.setattr(gesture_driver, "recent_touches", lambda device: seen)
    for _ in range(2):
        b.execute_swipe([(10, 900 - 20 * i, 10.0 * i) for i in range(12)], 0.11)
    assert [s[2] for s in sent] == [1.0, 1.0]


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


def test_a_replayed_tap_says_that_it_went_to_the_centre():
    """The record keeps the persona's own point; without this note a reader
    would take it for the point that was touched."""
    sent = []
    c, _, _ = controller(stress=0.9, land_taps=True)
    c.dispatch = lambda x, y, d: sent.append((x, y))
    r = c.act({"id": "b", "x": 500, "y": 900, "width": 50, "height": 50})
    assert set(sent) == {(500, 900)} and (r.x, r.y) != (500, 900)
    assert (r.sent_as, r.sent_path) == ("centre", [[500, 900, 0.0]])


def test_the_map_is_drawn_with_one_tap_in_the_centre_of_each_button():
    """A replay taps centres. On a button that spans two tabs, a map drawn with
    a natural scatter had opened the other tab, and no replay could follow it."""
    sent = []
    c = AdaptiveFeedbackController(careful_engine(seed=2026), StaticStress(0.0), Probe(),
                                   lambda x, y, d: sent.append((x, y)),
                                   clock=lambda: 0.0, land_taps=True)
    for _ in range(400):
        c.act({"id": "tabs", "x": 540, "y": 233, "width": 956, "height": 135})
    assert sent == [(540, 233)] * 400


def test_replay_scrolls_the_mapped_distance_and_records_the_personas_own():
    c, b, _ = controller(stress=0.9, land_taps=True)
    r = c.swipe(500, 1800, 500, 900, mapped_path=[list(p) for p in PATH])
    assert b.paths == [(PATH, 0.2)]
    assert r.end_y != 300 and r.sent_path[-1] == [10, 300, 200.0]


def test_raw_replay_sends_the_personas_own_gesture():
    c, b, _ = controller(stress=0.9)
    c.swipe(500, 1800, 500, 900, mapped_path=PATH)
    assert b.paths[0][0] != PATH
