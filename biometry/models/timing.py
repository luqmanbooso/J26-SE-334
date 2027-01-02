import math

import numpy as np

from models.coupling import StressCoupling


class TimingModel:
    """
    Inter-action delay sampling.

    Human inter-action intervals are not symmetric around a mean: most are
    short and clustered, with a long right tail from hesitation and attention
    lapses. A Gaussian cannot represent that, and can also return negative
    values. Delays are therefore drawn from a log-normal, which is positive by
    construction and right-skewed at every stress level.

    Stress does two separate things to timing, and both route through the one
    shared coupling term: the median interval shortens, because a hurried user
    acts sooner, and the spread widens, because a hurried user is less
    consistent. The right tail survives both, so occasional long pauses still
    appear under stress.
    """

    # Relative sensitivities — weights on the single shared alpha, not separate
    # stress responses.
    SENSITIVITY_SPREAD = 1.20  # variability grows with stress
    SENSITIVITY_HASTE = 0.60   # median interval shortens under urgency

    MIN_DELAY = 0.05  # seconds; below this the device coalesces events

    # Hesitation: an occasional long pause before acting — attention lapse,
    # re-reading the screen, second-guessing. Its probability rises with
    # stress through the shared coupling; its length is a multiple of the
    # resting median so it reads as a pause, not a slow action.
    SENSITIVITY_HESITATE = 0.80
    P_HESITATE_BASE = 0.04      # chance per action at rest
    HESITATE_SCALE = 5.0        # median gap = HESITATE_SCALE * base_time
    HESITATE_SHAPE = 0.50       # spread of the gap in log space

    # Rage burst: the frustrated repeat-tap — the same point hit again in
    # quick succession. Rare at rest, and the probability (not the taps
    # themselves) is what stress scales.
    SENSITIVITY_RAGE = 1.00
    P_RAGE_BASE = 0.03          # chance per action at rest
    RAGE_CONTINUE = 0.45        # chance each extra tap is followed by another
    RAGE_MAX_EXTRA = 5          # ceiling on extra taps in one burst
    RAGE_GAP_S = (0.08, 0.16)   # uniform inter-tap gap inside a burst

    # Movement time: how long the finger takes to travel to the target, by the
    # FFitts law (Bi, Li & Zhai 2013, Eq. 9-10):
    #     T  = a + b * IDf
    #     IDf = log2(A / sqrt(2*pi*e*(sigma^2 - sigma_a^2)) + 1)
    # with a and b from their 2D finger-tapping regression (Fig. 6, R^2 = 0.96).
    # sigma is the endpoint spread the touch is actually drawn with and sigma_a
    # the finger's absolute floor — the same decomposition RotationalSpatialModel
    # samples from, so time and space come from one model of the finger.
    #
    # Stress reaches movement time only through that spread. A stressed touch
    # scatters wider, so the precision it achieves is lower, IDf falls and the
    # movement is shorter: the speed-accuracy trade-off read in the effective-
    # width direction. That stress moves the operating point along Bi's line
    # rather than moving the line itself is this model's assumption (RDR-0011),
    # not a published result.
    FITTS_A_S = 0.1477          # intercept, 147.7 ms
    FITTS_B_S = 0.1050          # slope, 105.0 ms per bit
    _SQRT_2_PI_E = math.sqrt(2.0 * math.pi * math.e)
    MIN_RELATIVE_SIGMA_MM = 0.01  # guards a degenerate zero-size target

    # Touch duration: how long the finger rests on the glass during a tap. The
    # median and spread are read off the box plot of single taps in Nishida et
    # al. (2023, Fig. 8A: median about 75 ms, quartiles about 58 and 92 ms, on
    # smartphones). They did not vary stress; that a hurried touch is shorter
    # and less even is this model's assumption, through the shared coupling.
    TOUCH_MEDIAN_S = 0.075
    TOUCH_SHAPE = 0.34              # ln(92/58) / 1.349, from the quartiles
    SENSITIVITY_TOUCH_HASTE = 0.20
    SENSITIVITY_TOUCH_SPREAD = 0.20
    # Their whiskers run from about 15 to 150 ms. From 400 ms Android calls it a
    # long press, a different action, and a slow device overruns the time asked
    # for: 300 ms was no longer a click on a busy emulator, so stop at 200.
    TOUCH_RANGE_S = (0.020, 0.200)

    def __init__(self, base_time=0.3, shape=0.18, coupling=None, rng=None):
        # base_time: median pre-movement (decision) interval at rest, in
        #            seconds. Movement time is added on top by movement_time;
        #            the absolute value is a placeholder — EXP-03 validated the
        #            shape of this distribution, not its median.
        # shape: spread of the underlying normal in log space at rest, roughly
        #        the coefficient of variation of the delay. Placeholder pending
        #        calibration in EXP-03.
        self.base_time = base_time
        self.shape = shape
        self.coupling = coupling if coupling is not None else StressCoupling()
        self.rng = rng if rng is not None else np.random.default_rng()
        # A child generator: touch durations draw nothing from the shared one,
        # so every seeded run made before they existed still reproduces.
        self._touch_rng = self.rng.spawn(1)[0]

    def touch_duration(self, stress):
        """Return how long one tap holds the screen, in seconds."""
        median = self.TOUCH_MEDIAN_S / self.coupling.factor(
            stress, self.SENSITIVITY_TOUCH_HASTE)
        shape = self.TOUCH_SHAPE * self.coupling.factor(
            stress, self.SENSITIVITY_TOUCH_SPREAD)
        held = self._touch_rng.lognormal(mean=math.log(median), sigma=shape)
        return float(np.clip(held, *self.TOUCH_RANGE_S))

    def generate_delay(self, stress):
        """Return one pre-action delay in seconds, floored at MIN_DELAY."""
        median = self.base_time / self.coupling.factor(stress, self.SENSITIVITY_HASTE)
        sigma_log = self.shape * self.coupling.factor(stress, self.SENSITIVITY_SPREAD)
        delay = self.rng.lognormal(mean=math.log(median), sigma=sigma_log)
        return max(self.MIN_DELAY, delay)

    @classmethod
    def index_of_difficulty(cls, amplitude_mm, sigma_mm, sigma_absolute_mm):
        """FFitts IDf in bits for a reach of amplitude_mm landing with spread sigma_mm."""
        if amplitude_mm <= 0.0:
            return 0.0
        relative_var = max(sigma_mm ** 2 - sigma_absolute_mm ** 2,
                           cls.MIN_RELATIVE_SIGMA_MM ** 2)
        effective_width = cls._SQRT_2_PI_E * math.sqrt(relative_var)
        return math.log2(amplitude_mm / effective_width + 1.0)

    def movement_time(self, amplitude_mm, sigma_mm, sigma_absolute_mm):
        """Return the finger's travel time in seconds for one reach.

        Deterministic: it draws nothing from the generator, so adding it leaves
        every seeded touch exactly where it was. With no reach (no previous
        point, or a re-tap in place) IDf is 0 and only the intercept remains.
        """
        id_f = self.index_of_difficulty(amplitude_mm, sigma_mm, sigma_absolute_mm)
        return self.FITTS_A_S + self.FITTS_B_S * id_f

    def hesitation_gap(self, stress):
        """Return an extra pause in seconds, or 0.0 — most actions have none.

        Both the chance of hesitating and (mildly) the resulting gap rise with
        stress, so a frustrated run shows more long stalls, not merely faster
        clicking. This is what keeps haste and hesitation coexisting at high
        stress rather than the distribution simply shifting left.
        """
        p = min(1.0, self.P_HESITATE_BASE
                * self.coupling.factor(stress, self.SENSITIVITY_HESITATE))
        if self.rng.random() >= p:
            return 0.0
        median = self.base_time * self.HESITATE_SCALE
        return self.rng.lognormal(mean=math.log(median), sigma=self.HESITATE_SHAPE)

    def rage_burst(self, stress):
        """Return gaps (seconds) for the extra taps of a rage burst; usually [].

        An empty list means no burst. A non-empty list of length n means the
        action is repeated n more times at the same target, separated by the
        returned gaps — short enough to read as pounding, long enough that the
        device does not coalesce them.
        """
        p = min(1.0, self.P_RAGE_BASE
                * self.coupling.factor(stress, self.SENSITIVITY_RAGE))
        if self.rng.random() >= p:
            return []
        gaps = []
        lo, hi = self.RAGE_GAP_S
        while len(gaps) < self.RAGE_MAX_EXTRA:
            gaps.append(float(self.rng.uniform(lo, hi)))
            if self.rng.random() >= self.RAGE_CONTINUE:
                break
        return gaps
