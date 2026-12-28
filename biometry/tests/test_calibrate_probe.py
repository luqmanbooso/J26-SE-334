"""Calibration: healthy taps in, the app's own floors out."""
import pytest

from bridge.fault_monitor import CRASH, Fault
from bridge.frame_probe import FrameProbe, HealthBaseline
from calibrate_probe import measure, too_slow_to_judge
from simulation.fake_phone import FakePhone, Reaction

TARGETS = [{"x": 10, "y": 20}, {"x": 30, "y": 40}, {"x": 50, "y": 60}]


def run(reaction, taps=12, **kw):
    phone = FakePhone(reaction)
    probe = FrameProbe(phone, "com.example", clock=phone.clock, sleep=phone.sleep, **kw)
    recovered = []
    seen = measure(probe, phone.tap, TARGETS, lambda: recovered.append(1), taps,
                   clock=phone.clock, report=lambda line: None)
    return phone, probe, seen, recovered


def test_every_control_is_tapped_in_turn_and_the_screen_restored():
    phone, _, seen, recovered = run(Reaction(), taps=5)
    assert phone.taps == [(10, 20), (30, 40), (50, 60), (10, 20), (30, 40)]
    assert len(seen) == len(recovered) == 5


def test_the_measured_app_then_counts_as_healthy():
    slow = Reaction(draws_s=1.0, jank=0.5, worst_ms=200.0)
    _, _, seen, _ = run(slow)
    baseline = HealthBaseline.from_observations(seen)
    _, probe, again, _ = run(slow, baseline=baseline)
    assert max(probe.provocation(o) for o in again) == pytest.approx(0.0)


def test_a_crash_aborts_calibration():
    class Log:
        started = True
        def poll(self): return [Fault(CRASH, "com.example", "NullPointerException", 1.0)]

    with pytest.raises(RuntimeError, match="crash .NullPointerException"):
        run(Reaction(), faults=Log())


@pytest.mark.parametrize("response_s,blind", [(0.5, False), (1.0, False),
                                              (1.5, True), (6.0, True)])
def test_a_baseline_too_slow_to_notice_two_seconds_is_flagged(response_s, blind):
    assert too_slow_to_judge(HealthBaseline(response_s=response_s)) is blind
