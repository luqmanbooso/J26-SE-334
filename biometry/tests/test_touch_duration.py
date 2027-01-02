"""How long a tap holds the screen."""
import numpy as np
import pytest

from bridge.adb_bridge import ADBBridge
from engine.controller import AdaptiveFeedbackController
from models.cognitive import StaticStress
from models.coupling import StressCoupling
from models.timing import TimingModel
from simulation.simulator import BiometricSimulator


def durations(stress, n=20000, alpha=2.5, seed=3):
    t = TimingModel(coupling=StressCoupling(alpha), rng=np.random.default_rng(seed))
    return np.array([t.touch_duration(stress) for _ in range(n)])


def test_a_calm_tap_matches_the_published_box_plot():
    """Nishida et al. (2023, Fig. 8A): median about 75 ms, quartiles 58 and 92."""
    low, mid, high = np.percentile(durations(0.0) * 1000, [25, 50, 75])
    assert mid == pytest.approx(75, abs=2)
    assert low == pytest.approx(58, abs=4) and high == pytest.approx(92, abs=4)


def test_a_tap_never_becomes_a_long_press():
    for stress in (0.0, 0.5, 1.0):
        d = durations(stress)
        assert d.min() >= 0.020 and d.max() <= 0.200


def test_stress_makes_touches_shorter_and_less_even():
    calm, tense = durations(0.05), durations(0.90)
    assert np.median(tense) < np.median(calm)
    assert np.std(np.log(tense)) > np.std(np.log(calm))


def test_without_coupling_stress_leaves_touches_alone():
    assert np.array_equal(durations(0.0, alpha=0.0), durations(1.0, alpha=0.0))


def test_touch_durations_do_not_disturb_older_seeds():
    """They come from their own generator, so the rest of a run is unchanged."""
    a = TimingModel(rng=np.random.default_rng(9))
    b = TimingModel(rng=np.random.default_rng(9))
    for _ in range(20):
        b.touch_duration(0.4)
        assert a.generate_delay(0.4) == b.generate_delay(0.4)


class Finger:
    holds = True

    def __init__(self):
        self.now, self.held = 0.0, []

    def __call__(self, x, y, pre_delay=0.0, touch_s=None):
        self.held.append(touch_s)
        self.now += pre_delay + touch_s + 0.12


class Probe:
    last_signal = "smooth"
    costs = []

    def read_signature(self): return None
    def note_action(self, landed, input_s): self.costs.append(input_s)
    def provocation(self, o): return 0.0

    def observe(self, before=None):
        class O:
            ui_delay_ms, changed, contended = 10.0, True, False
        return O()


def test_every_touch_of_a_burst_is_held_and_not_mistaken_for_a_slow_app():
    finger, probe = Finger(), Probe()
    controller = AdaptiveFeedbackController(
        BiometricSimulator(seed=2), StaticStress(0.9), probe, finger,
        clock=lambda: finger.now)
    for _ in range(60):
        controller.act({"id": "b", "x": 500, "y": 500, "width": 200, "height": 200})
    records = controller.timeline.records
    assert sum(r.rage_taps for r in records) > 0
    assert len(finger.held) == sum(1 + r.rage_taps for r in records)
    assert all(0.020 <= t <= 0.200 for t in finger.held)
    assert records[0].touch_ms == pytest.approx(finger.held[0] * 1000, abs=0.1)
    assert probe.costs == [pytest.approx(0.12)] * 60


def test_the_bridge_holds_by_swiping_nowhere():
    sent = []

    class Device:
        def tap(self, x, y): sent.append(("tap", x, y))
        def swipe(self, x1, y1, x2, y2, duration_ms): sent.append((x1, y1, x2, y2, duration_ms))

    bridge = ADBBridge.__new__(ADBBridge)
    bridge.device = Device()
    bridge.execute_tap(10, 20, touch_s=0.08)
    bridge.execute_tap(10, 20)
    assert sent == [(10, 20, 10, 20, 80.0), ("tap", 10, 20)]
