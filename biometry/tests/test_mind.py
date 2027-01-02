"""FR2: frustration, urgency and distraction, and the one stress they make."""
import itertools

import numpy as np
import pytest

from engine.controller import AdaptiveFeedbackController
from bridge.frame_probe import FrameProbe
from models.cognitive import CognitiveStateModel, StaticStress
from models.profiles import PROFILES, build_engine
from simulation.fake_phone import FakePhone, Reaction


def mind(seed=1, **kw):
    return CognitiveStateModel(rng=np.random.default_rng(seed), **kw)


def test_without_urgency_or_distraction_stress_is_frustration():
    """So every run made before the two existed still means the same."""
    m = mind()
    for provocation in [0.9] * 20 + [0.0] * 20:
        assert m.update(provocation) == m.frustration
    assert m.urgency == m.distraction == 0.0


def test_an_undistracted_mind_draws_exactly_one_number_per_update():
    """Otherwise old seeds would no longer reproduce old runs."""
    m, mirror = mind(seed=4), np.random.default_rng(4)
    for _ in range(10):
        m.update(0.5)
        mirror.random()
    assert m.rng.random() == mirror.random()


def test_stress_is_bounded_and_rises_with_every_dimension():
    m, levels = mind(), [0.0, 0.25, 0.5, 0.75, 1.0]

    def stress(f, u, d):
        m.frustration, m.urgency, m.distraction = f, u, d
        return m.stress

    for f, u, d in itertools.product(levels, repeat=3):
        s = stress(f, u, d)
        assert 0.0 <= s <= 1.0
        for step in ((0.25, 0, 0), (0, 0.25, 0), (0, 0, 0.25)):
            more = [min(1.0, x + y) for x, y in zip((f, u, d), step)]
            assert stress(*more) >= s


def test_a_hurried_user_starts_tenser_and_waiting_makes_it_worse():
    m = mind(urgency=0.4, escalate_rate=0.0, patience=None)     # urgency alone
    at_rest = m.stress
    assert at_rest > mind().stress
    for _ in range(30):
        m.update(1.0)
    assert m.urgency == pytest.approx(0.8, abs=0.01) and m.stress > at_rest
    for _ in range(30):
        m.update(0.0)
    assert m.urgency == pytest.approx(0.4, abs=0.01)


def test_someone_with_time_to_spare_does_not_become_hurried():
    m = mind(urgency=0.0)
    for _ in range(30):
        m.update(1.0)
    assert m.urgency == 0.0


@pytest.mark.parametrize("share", [0.1, 0.3, 0.6])
def test_distraction_takes_the_stated_share_of_the_time(share):
    m = mind(seed=2, distraction=share)
    levels = []
    for _ in range(20000):
        m.update(0.0)
        levels.append(m.distraction)
    assert np.mean(levels) == pytest.approx(share, abs=0.03)
    assert min(levels) < 0.05 and max(levels) > 0.6     # it comes and goes


def test_attention_wanders_even_when_the_app_shows_nothing():
    m = mind(seed=3, urgency=0.4, distraction=0.5)
    frustration, urgency = m.frustration, m.urgency
    seen = set()
    for _ in range(30):
        m.update(None)
        seen.add(m.distraction)
    assert len(seen) > 5
    assert (m.frustration, m.urgency) == (frustration, urgency)


def test_a_fixed_level_ignores_missing_evidence_too():
    assert StaticStress(0.45).update(None) == 0.45


def test_personas_bring_their_own_mind():
    assert build_engine("rushed", seed=1)[1].urgency > 0
    _, moving = build_engine("in-motion", seed=1)
    assert max(moving.update(0.0) for _ in range(60)) > 0.2
    for ordinary in ("default", "calm", "tremor"):
        assert PROFILES[ordinary].urgency == PROFILES[ordinary].distraction == 0.0


def test_every_action_records_what_its_stress_was_made_of():
    phone = FakePhone(Reaction(blocked_s=2.0))
    simulator, cognitive = build_engine("rushed", seed=6)
    controller = AdaptiveFeedbackController(
        simulator, cognitive, dispatch=phone.tap, clock=phone.clock,
        probe=FrameProbe(phone, "com.example", clock=phone.clock, sleep=phone.sleep))
    for _ in range(6):
        controller.act({"id": "b", "x": 500, "y": 500, "width": 300, "height": 300})
    for r in controller.timeline.records:
        assert None not in (r.frustration, r.urgency, r.distraction)
        rebuilt = r.frustration + (1 - r.frustration) * CognitiveStateModel.WEIGHT_URGENCY * r.urgency
        assert r.stress_s == pytest.approx(rebuilt)
