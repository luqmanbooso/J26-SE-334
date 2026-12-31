"""Named behaviour profiles — the IF-Orchestrator-to-C2 surface.

An orchestrator does not want to reason about alphas and log-space shapes; it
wants to say "run this suite as a rushed user". A profile is a named, frozen
bundle of the engine's calibration parameters, and `build_engine` turns one
into the (simulator, cognitive) pair the controller takes.

Personas live in personas/*.yaml, one short file each: adding a user type means
adding a file, not code. FR1's four parts map onto them as stress_baseline,
skill, tolerance and exploration.

Profiles change *parameters only*. They never add code paths, so every persona
exercises exactly the same engine and the ablation argument (one alpha, same
draws) survives persona choice.
"""
import argparse
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
import yaml

from models.cognitive import CognitiveStateModel
from simulation.simulator import BiometricSimulator


# How hard stress bites. "published" is fitted to the one direct measurement of
# stress on phone tapping: Sarsenbayeva et al. (2019) found the tap offset grew
# by 5.7% under induced stress and 8.0% in the recovery after it. Their stress
# was social, not frustration with an app, and only the tap offset is anchored;
# timing and gestures follow through the shared coupling. "exaggerated" is the
# engine's original setting, a stress test rather than a realistic user.
STRENGTHS = {"exaggerated": 2.5, "published": 0.1}

# The order in which a persona tries the controls of a screen (AppExplorer).
STRATEGIES = ("in-order", "largest-first", "random")


@dataclass(frozen=True)
class BehaviorProfile:
    name: str
    description: str
    # Engine-wide stress gain. Zero gives the ablation arm for any persona.
    alpha: float = STRENGTHS["exaggerated"]
    # Timing: median inter-action interval at rest (seconds).
    base_time: float = 0.30
    # Spatial: the absolute finger-imprecision floor (mm). Raised for motor
    # noise (tremor); target-size effects stay with the FFitts relative term.
    sigma_absolute_mm: float = 1.50
    # Cognitive temperament: how readily this persona escalates and settles.
    escalate_rate: float = 0.55
    settle_rate: float = 0.35
    # Provoking responses tolerated before escalating for certain.
    patience: int = 5
    # Stress with nothing wrong: what the persona brings along.
    stress_baseline: float = 0.05
    # Time pressure at rest, and share of the time attention is elsewhere.
    urgency: float = 0.0
    distraction: float = 0.0
    # Which control of a screen is tried next, one of STRATEGIES.
    exploration: str = STRATEGIES[0]


# YAML key -> field, grouped the way FR1 names them.
_KEYS = {
    "description": "description",
    "stress_baseline": "stress_baseline",
    "urgency": "urgency",
    "distraction": "distraction",
    "exploration": "exploration",
    "skill": {"finger_sd_mm": "sigma_absolute_mm", "decision_time_s": "base_time"},
    "tolerance": {"patience": "patience", "escalate_rate": "escalate_rate",
                  "settle_rate": "settle_rate"},
}
_RANGES = {
    "stress_baseline": (0.0, 0.9), "urgency": (0.0, 1.0), "distraction": (0.0, 0.9),
    "sigma_absolute_mm": (0.1, 10.0),
    "base_time": (0.05, 5.0), "patience": (1, 100),
    "escalate_rate": (0.0, 1.0), "settle_rate": (0.0, 1.0),
}


def load_persona(path):
    """Read one persona from YAML. Everything but the name may be left out and
    then takes the engine's default; a misspelt or impossible value is refused,
    because a persona that silently fell back to defaults would look like a
    result."""
    path = Path(path)
    with open(path, encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if not isinstance(data, dict) or not isinstance(data.get("name"), str):
        raise ValueError(f"{path}: a persona needs at least a name")
    fields = {"name": data.pop("name"), "description": ""}
    _read_keys(data, _KEYS, fields, path)
    for field, (low, high) in _RANGES.items():
        value = fields.get(field, low)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{path}: {field} must be a number, got {value!r}")
        if not low <= value <= high:
            raise ValueError(f"{path}: {field} = {value} is outside [{low}, {high}]")
    if fields.get("exploration", STRATEGIES[0]) not in STRATEGIES:
        raise ValueError(f"{path}: unknown exploration {fields['exploration']!r}; "
                         f"available: {', '.join(STRATEGIES)}")
    return BehaviorProfile(**fields)


def _read_keys(data, keys, fields, path):
    for key, value in data.items():
        if key not in keys:
            raise ValueError(f"{path}: unknown key {key!r}; "
                             f"expected one of: {', '.join(keys)}")
        if isinstance(keys[key], dict):
            if not isinstance(value, dict):
                raise ValueError(f"{path}: {key} must hold: {', '.join(keys[key])}")
            _read_keys(value, keys[key], fields, path)
        else:
            fields[keys[key]] = value


def load_personas(directory):
    """Every *.yaml in a folder, by persona name."""
    personas = {}
    for path in sorted(Path(directory).glob("*.yaml")):
        persona = load_persona(path)
        if persona.name in personas:
            raise ValueError(f"{path}: persona {persona.name!r} is defined twice")
        personas[persona.name] = persona
    return personas


PERSONA_DIR = Path(__file__).resolve().parent.parent / "personas"
PROFILES = load_personas(PERSONA_DIR)


def get_profile(name):
    """A persona by name, or by the path of its YAML file."""
    if str(name).endswith((".yaml", ".yml")):
        return load_persona(name)
    try:
        return PROFILES[name]
    except KeyError:
        raise ValueError(
            f"unknown behaviour profile {name!r}; "
            f"available: {', '.join(sorted(PROFILES))}") from None


def persona_argument(value):
    """argparse type for --profile: a persona's name or YAML file. Returns the
    name, which from then on resolves to that persona."""
    try:
        persona = get_profile(value)
    except (ValueError, OSError, yaml.YAMLError) as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None
    if PROFILES.setdefault(persona.name, persona) != persona:
        raise argparse.ArgumentTypeError(
            f"{value}: the name {persona.name!r} already belongs to another persona")
    return persona.name


def alpha_for(profile, strength="exaggerated"):
    """The profile's stress gain at this strength. Profiles keep their relative
    differences, and an ablation arm (alpha 0) stays 0 at any strength."""
    try:
        scale = STRENGTHS[strength] / STRENGTHS["exaggerated"]
    except KeyError:
        raise ValueError(f"unknown stress strength {strength!r}; "
                         f"available: {', '.join(sorted(STRENGTHS))}") from None
    return profile.alpha * scale


def build_engine(profile, seed=None, px_per_mm=16.0, strength="exaggerated"):
    """Instantiate the engine for a profile: (simulator, cognitive model).

    One SeedSequence spawns both generators, so a (profile, seed) pair fully
    determines a run — the same reproducibility contract the simulator makes
    on its own.
    """
    if isinstance(profile, str):
        profile = get_profile(profile)
    sim_rng, cog_rng = (np.random.default_rng(s)
                        for s in np.random.SeedSequence(seed).spawn(2))
    simulator = BiometricSimulator(
        sigma_absolute_mm=profile.sigma_absolute_mm,
        px_per_mm=px_per_mm,
        base_time=profile.base_time,
        alpha=alpha_for(profile, strength),
        rng=sim_rng)
    cognitive = CognitiveStateModel(
        escalate_rate=profile.escalate_rate,
        settle_rate=profile.settle_rate,
        patience=profile.patience,
        baseline=profile.stress_baseline,
        urgency=profile.urgency,
        distraction=profile.distraction,
        rng=cog_rng)
    return simulator, cognitive


def careful_engine(seed=None, px_per_mm=16.0):
    """The hand that draws the map: calm timing and never a burst of extra taps.
    Its aim is the default persona's, so the controller must land the taps."""
    simulator, _ = build_engine("default", seed=seed, px_per_mm=px_per_mm)
    simulator.timing_model.P_RAGE_BASE = 0.0
    return simulator


def engine_conditions(profile, strength, seed, simulator):
    """What a run has to write down so that the same engine can be built again."""
    if isinstance(profile, str):
        profile = get_profile(profile)
    return {"persona": asdict(profile), "strength": strength, "seed": seed,
            "alpha": simulator.coupling.alpha,
            "px_per_mm": simulator.spatial_model.px_per_mm}
