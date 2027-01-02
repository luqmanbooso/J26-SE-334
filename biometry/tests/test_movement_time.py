"""Fitts movement time (FFitts form, Bi, Li & Zhai 2013) in the timing model.

The fixture rows below are Bi et al.'s 2D finger-tapping results (CHI '13,
Table 3 sigma and Table 4 IDf / Time), checked against the PDF on 2026-12-16.
"""
import math

import numpy as np
import pytest

from models.timing import TimingModel
from simulation.simulator import BiometricSimulator

SIGMA_A_MM = 1.5   # Bi et al.'s 2D absolute floor, also our spatial default

# A (mm), W (mm), sigma (mm, Table 3), IDf (bits, Table 4), Time (ms, Table 4)
BI_2D = [
    (20, 2.4, 1.68, 2.89, 442),
    (30, 2.4, 1.72, 3.26, 491),
    (20, 4.8, 1.84, 2.47, 408),
    (30, 4.8, 1.88, 2.88, 462),
    (20, 7.2, 1.98, 2.25, 385),
    (30, 7.2, 1.97, 2.75, 430),
]

PX_PER_MM = 16.0


def reach(sim, amplitude_mm, width_mm, stress=0.0):
    """Movement time for one tap at a square target amplitude_mm from the last touch."""
    size = width_mm * PX_PER_MM
    tx, ty = 600.0, 900.0
    r = sim.simulate_tap(tx, ty, size, size, stress,
                         prev_x=tx - amplitude_mm * PX_PER_MM, prev_y=ty)
    return r["movement"]


# --- the formula ------------------------------------------------------------

@pytest.mark.parametrize("a_mm, w_mm, sigma, idf, _t", BI_2D)
def test_idf_reproduces_bi_from_their_sigma(a_mm, w_mm, sigma, idf, _t):
    """Our IDf, fed Bi's measured sigma, gives the IDf they report."""
    ours = TimingModel.index_of_difficulty(a_mm, sigma, SIGMA_A_MM)
    assert ours == pytest.approx(idf, abs=0.03)


def test_no_reach_costs_only_the_intercept():
    t = TimingModel(rng=np.random.default_rng(0))
    assert t.movement_time(0.0, 2.0, SIGMA_A_MM) == pytest.approx(TimingModel.FITTS_A_S)


def test_movement_time_is_bis_line_in_idf():
    t = TimingModel(rng=np.random.default_rng(0))
    for a_mm, sigma in [(10, 1.7), (25, 2.0), (60, 3.1)]:
        idf = TimingModel.index_of_difficulty(a_mm, sigma, SIGMA_A_MM)
        assert t.movement_time(a_mm, sigma, SIGMA_A_MM) == pytest.approx(
            TimingModel.FITTS_A_S + TimingModel.FITTS_B_S * idf)


def test_movement_time_draws_no_randomness():
    """Deterministic, so adding it leaves every seeded touch where it was."""
    rng = np.random.default_rng(3)
    t = TimingModel(rng=rng)
    before = rng.bit_generator.state
    t.movement_time(30.0, 1.9, SIGMA_A_MM)
    assert rng.bit_generator.state == before


def test_degenerate_zero_size_target_stays_finite():
    t = TimingModel(rng=np.random.default_rng(0))
    mt = t.movement_time(30.0, SIGMA_A_MM, SIGMA_A_MM)   # no relative spread at all
    assert math.isfinite(mt) and mt > TimingModel.FITTS_A_S


# --- the composed model against Bi's measured times --------------------------

def test_model_at_rest_predicts_bis_measured_times():
    """Our k*sqrt(W) spread + Bi's line, at rest, against their per-condition times."""
    sim = BiometricSimulator(seed=1, px_per_mm=PX_PER_MM)
    errors = [reach(sim, a_mm, w_mm) * 1000.0 - t_ms for a_mm, w_mm, _s, _i, t_ms in BI_2D]
    assert max(abs(e) for e in errors) < 15.0
    assert np.mean(np.abs(errors)) < 8.0


# --- the shape the engine relies on ------------------------------------------

def test_farther_targets_take_longer():
    sim = BiometricSimulator(seed=1, px_per_mm=PX_PER_MM)
    assert reach(sim, 10, 4.8) < reach(sim, 30, 4.8) < reach(sim, 60, 4.8)


def test_smaller_targets_take_longer():
    sim = BiometricSimulator(seed=1, px_per_mm=PX_PER_MM)
    assert reach(sim, 30, 2.4) > reach(sim, 30, 4.8) > reach(sim, 30, 9.6)


def test_stress_shortens_movement_through_the_coupling():
    """Wider stressed scatter means lower achieved precision, so a shorter reach."""
    sim = BiometricSimulator(seed=1, px_per_mm=PX_PER_MM)
    assert reach(sim, 30, 4.8, stress=0.9) < reach(sim, 30, 4.8, stress=0.0)


def test_without_coupling_stress_leaves_movement_alone():
    """alpha = 0 is the ablation's noise-only arm: stress must not reach timing."""
    sim = BiometricSimulator(seed=1, px_per_mm=PX_PER_MM, alpha=0.0)
    assert reach(sim, 30, 4.8, stress=0.9) == pytest.approx(reach(sim, 30, 4.8, stress=0.0))


def test_first_touch_has_no_reach():
    sim = BiometricSimulator(seed=1)
    r = sim.simulate_tap(500, 800, 160, 70, 0.0)
    assert r["movement"] == pytest.approx(TimingModel.FITTS_A_S, abs=1e-4)


def test_delay_contains_the_movement():
    sim = BiometricSimulator(seed=2, px_per_mm=PX_PER_MM)
    for _ in range(200):
        r = sim.simulate_tap(500, 800, 160, 70, 0.5, prev_x=100, prev_y=200)
        assert r["delay"] >= r["movement"] + TimingModel.MIN_DELAY - 1e-3
