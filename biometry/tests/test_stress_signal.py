"""FR8 end to end: is the stress the engine feels the stress the app deserves?

The real controller, probe, simulator and Markov chain on a simulated phone.
This shows the logic is right; the same two checks on a real phone show that
the healthy floors are.
"""
import pytest

from bridge.frame_probe import FrameProbe
from engine.controller import AdaptiveFeedbackController
from models.cognitive import TARGET_STRESS, CognitiveState
from models.profiles import build_engine
from simulation.fake_phone import HEALTHY, NOTHING_THERE, FakePhone, Reaction

CALM = TARGET_STRESS[CognitiveState.CALM]
BUTTON = {"id": "b", "x": 500, "y": 500, "width": 200, "height": 120}
WALL = {"id": "w", "x": 500, "y": 900, "width": 1000, "height": 1800}  # no missing it
SEEDS = range(40)

TWO_SECONDS = {
    "main thread blocked": Reaction(blocked_s=2.0),
    "blocked inside the tap": Reaction(blocked_s=2.0, waits_for_input=True),
    "blocked, then nothing": Reaction(blocked_s=2.0, draws_s=0.0),
    "whole process stopped": Reaction(blocked_s=2.0, stops_process=True),
    "spinner": Reaction(draws_s=2.0),
}


def engine(seed, reaction, profile="default"):
    phone = FakePhone(reaction)
    simulator, cognitive = build_engine(profile, seed=seed)
    return phone, AdaptiveFeedbackController(
        simulator=simulator, cognitive=cognitive, dispatch=phone.tap,
        probe=FrameProbe(phone, "com.example", clock=phone.clock, sleep=phone.sleep),
        clock=phone.clock)


@pytest.mark.parametrize("profile", ["default", "rushed", "tremor"])
def test_a_healthy_app_keeps_every_user_calm(profile):
    for seed in SEEDS:
        phone, controller = engine(seed, HEALTHY, profile)
        for i in range(40):
            phone.reaction = NOTHING_THERE if i % 3 == 0 else HEALTHY
            record = controller.act(BUTTON)
            assert record.cognitive_state == "calm", (seed, i, record.signal)


@pytest.mark.parametrize("delay", TWO_SECONDS)
def test_two_second_delays_are_felt_within_five_actions(delay):
    for seed in SEEDS:
        phone, controller = engine(seed, HEALTHY)
        for _ in range(3):
            controller.act(BUTTON)
        phone.reaction = TWO_SECONDS[delay]
        felt = []
        for _ in range(5):
            controller.act(BUTTON)
            felt.append(controller.cognitive.stress)
        assert max(felt) > CALM + 0.05, seed


def test_quiet_taps_hold_the_stress_instead_of_soothing_it():
    phone, controller = engine(1, TWO_SECONDS["main thread blocked"])
    for _ in range(12):
        controller.act(BUTTON)
    stressed = controller.cognitive.stress
    phone.reaction = NOTHING_THERE
    record = controller.act(WALL)
    assert record.provocation is None and record.signal == "quiet"
    assert controller.cognitive.stress == stressed > CALM


def test_the_record_says_what_happened():
    _, controller = engine(2, TWO_SECONDS["blocked, then nothing"])
    record = controller.act(BUTTON)
    assert record.signal == "frozen" and record.response_ms >= 2000
    assert record.faults == []
