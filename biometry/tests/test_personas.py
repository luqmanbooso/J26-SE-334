"""FR1: a persona is a short YAML file, and it is refused if it is wrong."""
import argparse
from dataclasses import asdict, replace

import numpy as np
import pytest

from models.cognitive import TARGET_STRESS, CognitiveState, CognitiveStateModel
from models.profiles import (PERSONA_DIR, PROFILES, BehaviorProfile, build_engine,
                             get_profile, load_persona, load_personas,
                             persona_argument)

PX = 16.0
NEW_USER = """\
name: first-timer
description: Careful, slow and unsure.
stress_baseline: 0.20
skill:
  finger_sd_mm: 1.70
  decision_time_s: 0.80
tolerance:
  patience: 3
  escalate_rate: 0.60
  settle_rate: 0.30
exploration: random
"""


def write(tmp_path, text, name="p.yaml"):
    path = tmp_path / name
    path.write_text(text)
    return path


# --- one file per persona ----------------------------------------------------

def test_a_new_persona_needs_only_a_short_file(tmp_path):
    assert len(NEW_USER.splitlines()) <= 20
    write(tmp_path, NEW_USER)
    persona = load_personas(tmp_path)["first-timer"]
    assert persona == BehaviorProfile(
        name="first-timer", description="Careful, slow and unsure.",
        stress_baseline=0.20, sigma_absolute_mm=1.70, base_time=0.80, patience=3,
        escalate_rate=0.60, settle_rate=0.30, exploration="random")
    build_engine(persona, seed=1)


def test_every_shipped_persona_is_short_and_named_after_its_file():
    for path in PERSONA_DIR.glob("*.yaml"):
        assert load_persona(path).name == path.stem
        assert len(path.read_text().splitlines()) <= 20
    assert {"default", "calm", "rushed", "tremor", "in-motion"} <= set(PROFILES)


def test_what_a_file_leaves_out_takes_the_default(tmp_path):
    persona = load_persona(write(tmp_path, "name: plain\n"))
    assert persona == BehaviorProfile(name="plain", description="")
    assert {**asdict(get_profile("default")), "name": "", "description": ""} == \
           {**asdict(persona), "name": ""}


@pytest.mark.parametrize("text,complaint", [
    ("description: nobody\n", "at least a name"),
    ("- a\n- b\n", "at least a name"),
    ("name: x\nstres_baseline: 0.3\n", "unknown key 'stres_baseline'"),
    ("name: x\nskill:\n  finger_sd: 2\n", "unknown key 'finger_sd'"),
    ("name: x\nskill: high\n", "skill must hold"),
    ("name: x\nstress_baseline: 1.4\n", "outside"),
    ("name: x\ntolerance:\n  patience: 0\n", "outside"),
    ("name: x\nskill:\n  decision_time_s: fast\n", "must be a number"),
    ("name: x\nexploration: sideways\n", "in-order, largest-first, random"),
])
def test_a_wrong_file_is_refused_with_the_reason(tmp_path, text, complaint):
    with pytest.raises(ValueError, match=complaint):
        load_persona(write(tmp_path, text))


def test_two_files_cannot_share_a_name(tmp_path):
    write(tmp_path, NEW_USER, "a.yaml")
    write(tmp_path, NEW_USER, "b.yaml")
    with pytest.raises(ValueError, match="defined twice"):
        load_personas(tmp_path)


def test_the_command_line_takes_a_name_or_a_file(tmp_path, monkeypatch):
    monkeypatch.setattr("models.profiles.PROFILES", dict(PROFILES))
    assert persona_argument("calm") == "calm"
    assert persona_argument(str(write(tmp_path, NEW_USER))) == "first-timer"
    assert get_profile("first-timer").patience == 3
    for wrong in ("nobody", str(tmp_path / "missing.yaml")):
        with pytest.raises(argparse.ArgumentTypeError):
            persona_argument(wrong)
    impostor = write(tmp_path, "name: calm\nstress_baseline: 0.5\n", "calm.yaml")
    with pytest.raises(argparse.ArgumentTypeError, match="already belongs"):
        persona_argument(str(impostor))


# --- what the fields do -------------------------------------------------------

def test_the_baseline_is_where_a_calm_user_rests():
    m = CognitiveStateModel(rng=np.random.default_rng(1), baseline=0.30)
    assert m.stress == 0.30
    for _ in range(50):
        m.update(0.0)
    assert m.stress == pytest.approx(0.30)
    levels = [m.targets[s] for s in CognitiveState]
    assert levels == sorted(levels) and levels[-1] < 1.0


def test_the_usual_baseline_changes_nothing():
    usual = TARGET_STRESS[CognitiveState.CALM]
    assert CognitiveStateModel(baseline=usual).targets == TARGET_STRESS


def test_tolerance_reaches_the_engine():
    _, cognitive = build_engine(replace(get_profile("default"), patience=2), seed=1)
    assert cognitive.patience == 2


# --- using the phone while walking -------------------------------------------

def _errors_and_time(name, n=12000):
    """Miss rate and mean selection time at Schildbach and Rukzio's small target
    (6.74 mm square, reaches of 31.5 and 42.5 mm)."""
    persona = get_profile(name)
    sim, cognitive = build_engine(persona, seed=11, px_per_mm=PX)
    side, stress = 6.74 * PX, cognitive.stress
    misses, times = 0, []
    sigma = sim.spatial_model.delivered_sigma_mm(side, side, stress)
    for i in range(n):
        x, y, _ = sim.spatial_model.generate_touch(0, 0, side, side, stress)
        misses += max(abs(x), abs(y)) > side / 2
        times.append(sim.timing_model.generate_delay(stress)
                     + sim.timing_model.movement_time(
                         (31.5, 42.5)[i % 2], sigma, persona.sigma_absolute_mm))
    return misses / n, float(np.mean(times))


def test_walking_costs_what_was_measured():
    """Schildbach and Rukzio (2010): +6.77 points of error, +31.25% time."""
    still_miss, still_time = _errors_and_time("default")
    walk_miss, walk_time = _errors_and_time("in-motion")
    assert walk_miss - still_miss == pytest.approx(0.0677, abs=0.015)
    assert walk_time / still_time - 1.0 == pytest.approx(0.3125, abs=0.03)
