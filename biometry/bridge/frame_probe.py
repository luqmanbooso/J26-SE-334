"""Measure app responsiveness from the device's own rendering statistics.

The first probe timed the gap between dispatching an action and the UI
hierarchy changing. On real hardware that turned out to be unusable: a
`uiautomator dump` costs about 2.4 seconds on a mid-range phone, while a
calculator tap responds in roughly 50 ms. The instrument was twenty times
coarser than the thing it measured, and every sample came back either "changed
on the first read" or "timed out". The contention flag caught it, which is how
we know.

`dumpsys gfxinfo` costs about 58 ms on the same device — close to the bare ADB
round trip of 28 ms — and reports what the platform itself measured: how many
frames were rendered, how many were janky, and the frame-time distribution.
That is both cheaper and more direct than inferring latency from screen
changes, so it is the primary probe. LatencyProbe remains for cases where
gfxinfo is unavailable.

The counters are read with `reset`, which zeroes them as it prints. Without
that the percentiles are lifetime figures and barely move: a first live run
showed p95 varying only between 17 ms and 19 ms across forty actions, because
it was describing the whole process rather than the action just performed.
Reading with reset makes every figure describe exactly one window — the same
run then showed windows of 19 ms, 20 ms and 93 ms.

Jank is only assessed once enough frames have rendered. A window holding two
frames, one of them janky, is not a 50% jank rate; it is no sample at all, and
treating it as one made the first run's stress curve noise.

When nothing rendered at all, gfxinfo fills every percentile with 4950 ms — the
top histogram bucket, used as an empty-set sentinel rather than a measurement.
A stalled window therefore reports no frame time at all. The stall itself is
the signal; 4950 ms is not a number anyone measured.

What counts as evidence
-----------------------
The signal has to say how the *app* behaved, not how the user aimed. The first
version read every window with no frames as a frozen app, and recorded phone
runs showed that to be wrong most of the time: on a healthy app 38 of 46 such
windows followed taps that had landed, on things that simply do not change.
A quiet window is now sorted into one of four cases:

  * the tap missed its target      -> no evidence, the state is held;
  * the platform logged a fault    -> crash or ANR, fully provoking;
  * the app is slow to answer an alive check -> frozen, timed as a delay;
  * the app answers at once        -> nothing to show, no evidence.

A window with frames is judged on three things: how long the app took to
finish reacting, its worst frame, and its share of late frames. Each is
measured from a floor taken from the same app when healthy
(`HealthBaseline`, written by calibrate_probe.py), because a slow phone drops
frames on an app nobody would call broken.

The upper ends are not chosen here. A reaction is fully provoking at 5.5 s,
where Yu et al. (2020) put the edge of what mobile users tolerate, and rises
towards it logarithmically, the shape they fitted; 0.5 s is the shortest delay
they tested. A frame is fully provoking at 700 ms, Android's own definition of
a frozen frame. Applying a published *rating* curve to provocation is this
model's assumption, not their finding.

Known limit: an app that answers a tap at once and then waits on the network
without drawing anything looks finished. Only delays that are drawn (a
spinner), that block the app, or that hold back the first frame are seen.
"""
import json
import math
import re
import time
from dataclasses import asdict, dataclass

TOTAL = re.compile(r"Total frames rendered:\s*(\d+)")
JANKY = re.compile(r"Janky frames:\s*(\d+)\s*\(([\d.]+)%\)")
PCTL = re.compile(r"(\d+)th percentile:\s*(\d+)ms")
HIGH_INPUT = re.compile(r"Number High input latency:\s*(\d+)")


@dataclass(frozen=True)
class FrameStats:
    """One reading of the platform's rendering counters."""

    total_frames: int = 0
    janky_frames: int = 0
    high_input_latency: int = 0
    p50_ms: float = 0.0
    p90_ms: float = 0.0
    p95_ms: float = 0.0
    p99_ms: float = 0.0

    @classmethod
    def parse(cls, text):
        pct = {int(k): float(v) for k, v in PCTL.findall(text or "")}
        janky = JANKY.search(text or "")
        total = TOTAL.search(text or "")
        high = HIGH_INPUT.search(text or "")
        return cls(
            total_frames=int(total.group(1)) if total else 0,
            janky_frames=int(janky.group(1)) if janky else 0,
            high_input_latency=int(high.group(1)) if high else 0,
            p50_ms=pct.get(50, 0.0), p90_ms=pct.get(90, 0.0),
            p95_ms=pct.get(95, 0.0), p99_ms=pct.get(99, 0.0),
        )


# Why an observation provoked, or why it says nothing.
SMOOTH = "smooth"          # rendered, within what is healthy for this app
SLOW_RESPONSE = "slow"     # took too long to finish reacting
SLOW_FRAMES = "frames"     # a frame long enough to see
JANK = "jank"              # too many late frames
FROZEN = "frozen"          # rendered nothing and was slow to answer
QUIET = "quiet"            # rendered nothing but is alive: nothing to show
MISSED = "missed"          # rendered nothing because the tap missed

TOLERANCE_EDGE_S = 5.5     # Yu et al. 2020: edge of the tolerable zone
FASTEST_RATED_S = 0.5      # Yu et al. 2020: shortest delay they tested
FROZEN_FRAME_MS = 700.0    # Android vitals: a frame this slow is "frozen"


@dataclass(frozen=True)
class HealthBaseline:
    """What this app looks like on this device when nothing is wrong.

    The defaults come from one rehearsal on a Samsung SM-A226B and are
    provisional: run calibrate_probe.py to measure the app under test.
    """

    response_s: float = FASTEST_RATED_S  # time to finish reacting to a tap
    frame_ms: float = 100.0              # worst frame in a window
    jank_ratio: float = 0.30             # share of late frames in a window
    input_s: float = None                # cost of `input tap`; learned if None
    alive_s: float = 0.60                # longest healthy answer to a read or check
    settles: bool = True                 # False: the app animates endlessly

    @classmethod
    def from_observations(cls, observations, quantile=0.95):
        """Floors from a healthy run: only 1 window in 20 lies above each."""
        drew = [o for o in observations if o.frames > 0]
        if len(drew) < 10:
            raise ValueError(f"only {len(drew)} windows rendered anything; "
                             "calibrate on a screen whose controls react")
        jank = [o.jank_pct for o in drew if o.frames >= FrameProbe.MIN_FRAMES_FOR_JANK]
        settled = [o.response_s for o in drew if o.settled]
        settles = len(settled) >= 0.9 * len(drew)
        responses = settled if settles else [o.first_frame_s for o in drew]
        default = cls()
        return cls(
            response_s=max(FASTEST_RATED_S, _quantile(responses, quantile)),
            frame_ms=max(16.7, _quantile([o.worst_frame_ms for o in drew], quantile)),
            jank_ratio=_quantile(jank, quantile) if len(jank) >= 10 else default.jank_ratio,
            input_s=_quantile([o.input_s for o in observations], 0.5),
            alive_s=max(default.alive_s, _quantile(
                [max(o.read_cost_s, o.alive_s or 0.0) for o in observations], quantile)),
            settles=settles,
        )

    def write_json(self, path, **provenance):
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"baseline": asdict(self), **provenance}, fh, indent=2)
        return path

    @classmethod
    def read_json(cls, path):
        with open(path, encoding="utf-8") as fh:
            return cls(**json.load(fh)["baseline"])


def _quantile(values, q):
    """Nearest-rank quantile: always a value that was actually measured."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(q * len(ordered)) - 1)]


def _over(value, floor, ceiling):
    """How far `value` lies from floor to ceiling, clipped to [0,1]."""
    if ceiling <= floor:
        return float(value > floor)
    return min(1.0, max(0.0, (value - floor) / (ceiling - floor)))


@dataclass(frozen=True)
class FrameObservation:
    """What rendering did across one action."""

    frames: int
    janky: int
    jank_pct: float
    p95_ms: float
    high_input_delta: int
    elapsed_s: float
    read_cost_s: float
    stalled: bool               # nothing was rendered
    p99_ms: float = 0.0
    first_frame_s: float = None # until something was drawn, None if nothing was
    response_s: float = 0.0     # until the app finished reacting
    settled: bool = True        # False: still drawing when the probe gave up
    input_s: float = 0.0        # what dispatching the tap cost
    alive_s: float = None       # slowest answer to a check or a hung read, if any
    landed: bool = True         # the tap was on its target
    faults: tuple = ()          # crashes and ANRs logged during the window

    #: gfxinfo fills every percentile with this when the histogram is empty.
    EMPTY_HISTOGRAM_SENTINEL_MS = 4950.0

    @property
    def ui_delay_ms(self):
        """Slow-end (p95) frame time in the window, or None when nothing rendered.

        A stalled window has no frame times. Reporting the sentinel as a latency
        would put a figure nobody measured into the results.
        """
        if self.stalled or self.p95_ms >= self.EMPTY_HISTOGRAM_SENTINEL_MS:
            return None
        return self.p95_ms

    @property
    def worst_frame_ms(self):
        """The slowest frame gfxinfo can name, or 0.0 when nothing rendered."""
        if self.ui_delay_ms is None:
            return 0.0
        return max(self.p95_ms, self.p99_ms if self.p99_ms
                   < self.EMPTY_HISTOGRAM_SENTINEL_MS else 0.0)

    # The controller treats every probe alike, so these mirror LatencyProbe.
    @property
    def changed(self):
        """The app rendered something: it reacted."""
        return not self.stalled

    @property
    def consecutive_unchanged(self):
        return 0

    @property
    def contended(self):
        """A read costing more than ~150 ms is competing for the device, and the
        window it describes is wider than the action it is meant to cover."""
        return self.read_cost_s > 0.150


class FrameProbe:
    """Responsiveness from `dumpsys gfxinfo`, sampled around each action."""

    MIN_FRAMES_FOR_JANK = 8     # below this a jank ratio is noise, not a rate

    def __init__(self, device, package, clock=time.monotonic, sleep=time.sleep,
                 baseline=None, faults=None,
                 poll_s=0.10, ask_s=0.5, wait_s=2.5, settle_cap_s=6.0):
        # baseline:     HealthBaseline for this app and device.
        # faults:       a FaultMonitor, or None to skip crash/ANR detection.
        # poll_s:       pause between reads while the app is reacting.
        # ask_s:        with nothing drawn after this long, ask the app whether
        #               it is alive. Early, so that a block is timed from near
        #               its start and not from its last moments.
        # wait_s:       how long to go on waiting for a first frame. Longer than
        #               the 2 s delay the engine must notice.
        # settle_cap_s: give up on a screen still drawing after this long. Past
        #               TOLERANCE_EDGE_S, so giving up is already fully provoking.
        self.device = device
        self.package = package
        self.clock = clock
        self.sleep = sleep
        self.baseline = baseline if baseline is not None else HealthBaseline()
        self.faults = faults
        self.poll_s = poll_s
        self.ask_s = ask_s
        self.wait_s = wait_s
        self.settle_cap_s = settle_cap_s
        self._landed = True
        self._input_s = 0.0
        self._fastest_input_s = None
        self._freezes = 0       # frozen windows in a row
        self.last_signal = ""

    def read_signature(self):
        """Open a measurement window: zero the counters and discard the reading."""
        if self.faults is not None and not self.faults.started:
            self.faults.start()
        self.snapshot()
        return None

    def note_action(self, landed=True, input_s=0.0):
        """What the controller knows about the tap `observe` is about to judge.

        landed:  whether it was on its target. A miss that draws nothing says
                 nothing about the app.
        input_s: how long dispatching took, None if that says nothing (a swipe's
                 cost is mostly the start of the tool that sends it). `input tap` returns once the app has
                 handled the event, so a blocked app shows up here first.
        """
        self._landed = landed
        if input_s is None:
            self._input_s = 0.0     # counts as no overrun
            return
        self._input_s = max(0.0, input_s)
        if self._fastest_input_s is None or input_s < self._fastest_input_s:
            self._fastest_input_s = self._input_s

    def snapshot(self):
        """Read the counters and zero them. Returns (FrameStats, read cost).

        `reset` makes each reading describe only the window since the previous
        one, which is what the percentiles have to mean for a per-action figure.
        """
        start = self.clock()
        text = self.device.shell("dumpsys", "gfxinfo", self.package, "reset")
        return FrameStats.parse(text), self.clock() - start

    def _answer_time(self):
        """Seconds the app's main thread takes to answer. `dumpsys activity`
        is served on that thread, so a blocked app cannot answer early."""
        start = self.clock()
        self.device.shell("dumpsys", "activity", self.package)
        return self.clock() - start

    def _input_overrun(self):
        """How much longer than usual this tap took to be handled."""
        usual = self.baseline.input_s
        if usual is None:
            usual = self._fastest_input_s or 0.0
        return max(0.0, self._input_s - usual)

    def observe(self, before=None):     # noqa: ARG002 - window opened by reset
        """Follow the window `read_signature` opened until the app goes quiet."""
        started = self.clock()
        frames = janky = high = 0
        p95 = p99 = cost = 0.0
        first = last = alive = answered = None
        settled = True
        while True:
            window, read = self.snapshot()
            now = self.clock() - started
            cost = max(cost, read)
            if window.total_frames:
                frames += window.total_frames
                janky += window.janky_frames
                high += window.high_input_latency
                if first is None:
                    first, p95 = now, 0.0
                p95, p99 = max(p95, window.p95_ms), max(p99, window.p99_ms)
                last = now
                if not self.baseline.settles and now >= FASTEST_RATED_S:
                    settled = False     # endless animation: enough frames sampled
                    break
                if now >= self.settle_cap_s:
                    settled = False
                    break
            elif first is not None:
                break                       # drew, then went quiet: finished
            else:
                p95 = window.p95_ms         # keeps the raw empty-set marker
                if read > self.baseline.alive_s:
                    # The read itself hung: a stopped process serves nothing,
                    # and asking it afterwards would find it already awake.
                    alive, answered = max(read, alive or 0.0), now
                elif alive is None and now >= self.ask_s:
                    alive = self._answer_time()
                    answered = self.clock() - started
                    continue                # a freed app may have drawn by now
                until = self.wait_s if self._landed else self.ask_s
                if alive is not None and alive > self.baseline.alive_s:
                    until = max(until, answered + self.ask_s)   # let it draw
                if now >= until:
                    break
            self.sleep(self.poll_s)

        faults = tuple(self.faults.poll()) if self.faults is not None else ()
        overrun = self._input_overrun()
        if first is None:
            frozen = alive is not None and alive > self.baseline.alive_s
            response = overrun + (answered if frozen else 0.0)
        else:
            response = overrun + (last if self.baseline.settles else first)
        return FrameObservation(
            frames=frames, janky=janky,
            jank_pct=(janky / frames) if frames >= self.MIN_FRAMES_FOR_JANK else 0.0,
            p95_ms=p95, p99_ms=p99, high_input_delta=high,
            elapsed_s=self.clock() - started, read_cost_s=cost, stalled=frames == 0,
            first_frame_s=None if first is None else overrun + first,
            response_s=response, settled=settled, input_s=self._input_s,
            alive_s=alive, landed=self._landed, faults=faults,
        )

    def response_provocation(self, seconds):
        """Logarithmic from this app's healthy response to the tolerance edge."""
        floor = max(FASTEST_RATED_S, self.baseline.response_s)
        if seconds <= floor:
            return 0.0
        return _over(math.log(seconds), math.log(floor), math.log(TOLERANCE_EDGE_S))

    def provocation(self, observation):
        """Map an observation onto the [0,1] the cognitive layer expects.

        Returns None when the window holds no evidence about the app, in which
        case the cognitive state must be left as it is. `last_signal` names the
        reason either way.
        """
        o = observation
        if o.faults:
            self.last_signal = o.faults[-1].kind
            return 1.0
        slow = self.response_provocation(o.response_s)
        if o.stalled:
            if slow > 0.0:
                # One freeze provokes by its length; freezing again is worse
                # than its length says, because it was not a one-off.
                self._freezes += 1
                self.last_signal = FROZEN
                return 1.0 if self._freezes > 1 else slow
            self.last_signal = QUIET if o.landed else MISSED
            return None
        self._freezes = 0
        causes = {
            SLOW_RESPONSE: slow,
            SLOW_FRAMES: _over(o.worst_frame_ms, self.baseline.frame_ms, FROZEN_FRAME_MS),
            JANK: _over(o.jank_pct, self.baseline.jank_ratio, 1.0),
        }
        cause = max(causes, key=causes.get)
        self.last_signal = cause if causes[cause] > 0.0 else SMOOTH
        return float(causes[cause])
