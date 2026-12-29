"""The cognitive layer: a small Markov state machine that turns evidence of bad
app behaviour into a stress value.

Deliberately a three-state chain with inspectable parameters rather than a
learned policy. A testing tool has to be explainable — when the engine produces
a mis-tap, we need to be able to say which state it was in and why it got there.
"""
import enum

import numpy as np


class CognitiveState(enum.Enum):
    CALM = "calm"
    IMPATIENT = "impatient"
    FRUSTRATED = "frustrated"


# Ordered escalation ladder. Transitions move one rung at a time: a user does
# not go from calm to frustrated without passing through impatience.
LADDER = [CognitiveState.CALM, CognitiveState.IMPATIENT, CognitiveState.FRUSTRATED]

# Stress each state settles towards. Placeholders pending calibration.
TARGET_STRESS = {
    CognitiveState.CALM: 0.05,
    CognitiveState.IMPATIENT: 0.45,
    CognitiveState.FRUSTRATED: 0.90,
}


def _targets_from(baseline):
    calm = TARGET_STRESS[CognitiveState.CALM]
    if baseline is None or baseline == calm:
        return dict(TARGET_STRESS)
    room = (1.0 - baseline) / (1.0 - calm)
    return {state: baseline + (target - calm) * room
            for state, target in TARGET_STRESS.items()}


class StaticStress:
    """A fixed stress level. The non-adaptive source used by the ablation's
    noise-only and static-stress variants, and by the batch experiments."""

    def __init__(self, stress=0.0):
        self.stress = float(np.clip(stress, 0.0, 1.0))
        self.state = None

    def update(self, provocation, dt=1.0):  # noqa: ARG002 - interface parity
        return self.stress


class CognitiveStateModel:
    """
    Markov chain over calm -> impatient -> frustrated, driven by provocation.

    `provocation` in [0,1] summarises how badly the app just behaved — slow
    response, no response, an error. Each update draws one transition: the
    chance of escalating rises with provocation, and the chance of settling
    rises as provocation falls, so the state decays back towards calm once the
    app recovers.

    The emitted stress does not jump when the state does. It eases towards the
    new state's target, because a user who becomes frustrated does not become
    maximally clumsy in the same instant. That easing is what makes the stress
    timeline readable as a curve rather than a staircase.

    Chance alone would let an app misbehave many times in a row without any
    reaction. Patience is therefore finite: after `patience` provoking updates
    in a row without a rise, the state escalates for certain.

    Three dimensions make up the state (proposal FR2). The ladder above is
    *frustration*, what the app does to the user. The other two are brought
    along by the persona:

      * urgency: pressed for time. Bad responses raise it, up to double, because
        waiting costs a hurried user what they are short of.
      * distraction: attention is elsewhere for a share of the time, in lapses
        that last a few actions. It comes and goes whatever the app does.

    They combine into the one stress value every module reads: each takes a
    share of the calm that the others left, so stress never leaves [0,1], never
    falls when a dimension rises, and equals frustration alone when the persona
    is neither hurried nor distracted. The weights and the lapse length are
    assumptions; no study was found that measures them.
    """

    WEIGHT_URGENCY = 0.5        # share of the remaining calm full urgency takes
    WEIGHT_DISTRACTION = 0.5    # likewise for a lapse of attention
    LAPSE_ACTIONS = 3.0         # mean length of a lapse, in actions

    # A 2 s delay provokes at least this much for any app whose healthy
    # response takes up to 1 s (FrameProbe's curve).
    PROVOKING = 0.4

    def __init__(self, escalate_rate=0.55, settle_rate=0.35, ease=0.25, rng=None,
                 patience=5, baseline=None, urgency=0.0, distraction=0.0):
        # escalate_rate: transition chance at full provocation.
        # settle_rate:   transition chance at zero provocation.
        # ease:          fraction of the gap to the target closed per update.
        # patience:      provoking updates tolerated before escalating for
        #                certain; None leaves it to chance alone.
        # baseline:      stress when calm. The rungs above keep their relative
        #                spacing in the room that is left up to 1.
        # urgency:       time pressure with nothing wrong, in [0,1].
        # distraction:   share of the time attention is elsewhere, in [0,1).
        self.escalate_rate = escalate_rate
        self.settle_rate = settle_rate
        self.ease = ease
        self.patience = patience
        self._endured = 0       # provoking updates since the last rise
        self.rng = rng if rng is not None else np.random.default_rng()
        self.targets = _targets_from(baseline)
        self.state = CognitiveState.CALM
        self.frustration = self.targets[CognitiveState.CALM]
        self._urgency_at_rest = urgency
        self.urgency = urgency
        self._distraction_share = distraction
        self._lapsed = False
        self.distraction = 0.0

    @property
    def stress(self):
        """The single stress value, from all three dimensions."""
        others = 1.0 - ((1.0 - self.WEIGHT_URGENCY * self.urgency)
                        * (1.0 - self.WEIGHT_DISTRACTION * self.distraction))
        return self.frustration + (1.0 - self.frustration) * others

    @property
    def rung(self):
        return LADDER.index(self.state)

    def transition_probabilities(self, provocation):
        """(p_escalate, p_settle) for this provocation, clipped at the ladder ends."""
        provocation = float(np.clip(provocation, 0.0, 1.0))
        p_up = self.escalate_rate * provocation
        p_down = self.settle_rate * (1.0 - provocation)
        if self.rung == len(LADDER) - 1:
            p_up = 0.0
        if self.rung == 0:
            p_down = 0.0
        return p_up, p_down

    def update(self, provocation, dt=1.0):
        """Advance one step and return the current stress.

        `provocation` None means the last action said nothing about the app:
        frustration and urgency are held, attention still wanders.
        """
        if provocation is not None:
            self._update_frustration(provocation, dt)
            hurry = min(1.0, self._urgency_at_rest * (1.0 + float(provocation)))
            self.urgency += (hurry - self.urgency) * min(1.0, self.ease * dt)
        self._update_distraction(dt)
        return self.stress

    def _update_distraction(self, dt):
        """Two states, attentive and lapsed, spending the persona's share of the
        time lapsed. Draws nothing for a persona that is never distracted."""
        share = self._distraction_share
        if share <= 0.0:
            return
        p_return = 1.0 / self.LAPSE_ACTIONS
        p_change = p_return if self._lapsed else min(1.0, p_return * share / (1.0 - share))
        if self.rng.random() < p_change:
            self._lapsed = not self._lapsed
        self.distraction += (float(self._lapsed) - self.distraction) * min(1.0, self.ease * dt)

    def _update_frustration(self, provocation, dt):
        p_up, p_down = self.transition_probabilities(provocation)
        draw = self.rng.random()
        self._endured = self._endured + 1 if provocation >= self.PROVOKING else 0
        out_of_patience = (self.patience is not None and p_up > 0.0
                           and self._endured >= self.patience)
        if draw < p_up or out_of_patience:
            self.state = LADDER[self.rung + 1]
            self._endured = 0
        elif draw < p_up + p_down:
            self.state = LADDER[self.rung - 1]

        target = self.targets[self.state]
        self.frustration += (target - self.frustration) * min(1.0, self.ease * dt)
        self.frustration = float(np.clip(self.frustration, 0.0, 1.0))
