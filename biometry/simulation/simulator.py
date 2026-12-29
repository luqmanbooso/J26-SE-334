import math

import numpy as np

from models.coupling import StressCoupling
from models.gesture import GestureDistortionSynthesizer
from models.spatial import RotationalSpatialModel
from models.timing import TimingModel


class BiometricSimulator:
    """
    Composes the spatial and timing models into one simulated tap.

    A single seed drives the whole engine: both models draw from the same
    numpy Generator, so a run is reproducible from `seed` alone. This is what
    lets two engine variants be compared on identical random draws.
    """

    def __init__(self, sigma_absolute_mm=1.50, px_per_mm=16.0, base_time=0.3, alpha=2.5,
                 seed=None, rng=None, coupling=None):
        self.rng = rng if rng is not None else np.random.default_rng(seed)
        self.coupling = coupling if coupling is not None else StressCoupling(alpha=alpha)
        self.spatial_model = RotationalSpatialModel(
            sigma_absolute_mm=sigma_absolute_mm, px_per_mm=px_per_mm,
            coupling=self.coupling, rng=self.rng)
        self.timing_model = TimingModel(
            base_time=base_time, coupling=self.coupling, rng=self.rng)
        self.gesture_model = GestureDistortionSynthesizer(
            sigma_absolute_mm=sigma_absolute_mm, px_per_mm=px_per_mm,
            coupling=self.coupling, rng=self.rng)

    def simulate_tap(self, target_x, target_y, width, height, stress, prev_x=None, prev_y=None, angle=None):
        actual_x, actual_y, theta = self.spatial_model.generate_touch(
            target_x=target_x,
            target_y=target_y,
            width=width,
            height=height,
            stress=stress,
            prev_x=prev_x,
            prev_y=prev_y,
            angle=angle
        )

        delay = self.timing_model.generate_delay(stress)
        hesitation = self.timing_model.hesitation_gap(stress)
        rage_gaps = self.timing_model.rage_burst(stress)
        movement = self._movement_time(target_x, target_y, width, height, stress,
                                       prev_x, prev_y)

        # Calculate Euclidean error distance
        error_distance = math.sqrt(
            (actual_x - target_x) ** 2 + (actual_y - target_y) ** 2
        )

        # Hit-box verification
        half_w = width / 2.0
        half_h = height / 2.0
        is_hit = (
            (target_x - half_w <= actual_x <= target_x + half_w) and
            (target_y - half_h <= actual_y <= target_y + half_h)
        )

        return {
            "target": {"x": target_x, "y": target_y, "width": width, "height": height},
            "actual": {"x": round(actual_x, 2), "y": round(actual_y, 2)},
            "approach_angle_deg": round(math.degrees(theta), 2),
            "error_distance": round(error_distance, 2),
            "is_hit": is_hit,
            "stress": stress,
            # delay = decide (log-normal) + hesitate (occasional) + move (Fitts):
            # the whole wait before the finger lands.
            "delay": round(delay + hesitation + movement, 4),
            "hesitation": round(hesitation, 4),
            "movement": round(movement, 4),
            "rage_gaps": [round(g, 4) for g in rage_gaps],
            # how long the finger holds the screen: this tap, then each re-tap
            "touches": [round(self.timing_model.touch_duration(stress), 4)
                        for _ in range(1 + len(rage_gaps))],
        }

    def _movement_time(self, target_x, target_y, width, height, stress, prev_x, prev_y):
        """Fitts travel time from the previous touch to this target, in seconds.

        Amplitude is the distance from where the finger last landed; with no
        previous touch there is no known reach, so only the intercept applies.
        The spread is the one this touch is drawn with, so stress shortens the
        movement through the same coupling that widens the scatter.
        """
        spatial = self.spatial_model
        if prev_x is None or prev_y is None:
            amplitude_mm = 0.0
        else:
            amplitude_mm = math.hypot(target_x - prev_x, target_y - prev_y) / spatial.px_per_mm
        sigma_mm = spatial.delivered_sigma_mm(width, height, stress)
        return self.timing_model.movement_time(
            amplitude_mm, sigma_mm, spatial.sigma_absolute_mm)

    def simulate_swipe(self, x1, y1, x2, y2, stress, duration_s=None):
        """One distorted swipe plus its pre-action delay, as a single record.

        No Fitts movement time: a swipe has no target width, and its own
        duration is already modelled by the gesture synthesizer.
        """
        gesture = self.gesture_model.synthesize(
            x1, y1, x2, y2, stress, duration_s=duration_s)
        gesture["delay"] = round(
            self.timing_model.generate_delay(stress)
            + self.timing_model.hesitation_gap(stress), 4)
        return gesture
