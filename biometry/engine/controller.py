"""The adaptive loop.

This is the component that makes the engine adaptive rather than merely noisy.
Existing tools choose *which* action to perform based on feedback; none changes
*how* the action is physically performed in response to how the app is behaving.
That is the gap this closes.

One action is: read the current stress, distort the touch by it, dispatch it,
measure how the app reacted, convert that into provocation, and feed it back
into the cognitive chain. The next action is therefore shaped by what the app
just did.
"""
import json
import math
import time
from dataclasses import asdict, dataclass, field


# Of the timeline as written out. Raise the first number when a field is removed
# or changes its meaning, the second when one is added. Files without it are 1.x.
SCHEMA_VERSION = "2.1"


@dataclass(frozen=True)
class ActionRecord:
    """One action and the app's reaction to it.

    Field names follow the IF-C2-to-Store contract so the timeline can be
    persisted without translation.
    """

    t_ms: float
    target_element_id: str
    x: float
    y: float
    hit_flag: bool
    error_px: float
    delay_s: float
    stress_s: float
    cognitive_state: str
    ui_delay_ms: float
    responded: bool
    provocation: float        # None when the window said nothing about the app
    contended: bool
    hesitation_s: float = 0.0
    rage_taps: int = 0
    movement_s: float = 0.0   # Fitts travel time, already inside delay_s
    signal: str = ""          # why it provoked: slow, frames, jank, frozen, crash...
    response_ms: float = None # how long the app took to finish reacting
    faults: list = field(default_factory=list)  # crashes and ANRs logged meanwhile
    frustration: float = None  # what stress_s was made of; None for a fixed level
    urgency: float = None
    distraction: float = None
    touch_ms: float = None    # how long the finger was asked to stay down
    gesture: str = "tap"      # tap | swipe | back | none; for a swipe x, y is where it began
    started_epoch_ms: int = None    # when the finger was due to go down, wall clock
    completed_epoch_ms: int = None  # when the last touch of the action was over
    end_x: float = None       # where the swipe ended (None for a tap)
    end_y: float = None
    note: str = ""            # why an action was inconclusive
    sent_as: str = ""         # swipe: "curve", or "straight" if only the endpoints were sent;
                              # tap: "centre" if it went there instead of to x, y
    sent_path: list = None    # the (x, y, t_ms) points sent, if they are not simply x, y
    locator: dict = None      # how to find the target again: its text, content_desc or
                              # resource_id; {} if it has none, None if not known

    # x, y and hit_flag are the persona's own gesture. A map or a replay sends
    # another one, and that is the one the app, C3 and C4 have to be told about.
    @property
    def sent_start(self):
        """Where the finger really went down."""
        return tuple(self.sent_path[0][:2]) if self.sent_path else (self.x, self.y)

    @property
    def sent_end(self):
        """Where the finger really came up."""
        if self.sent_path:
            return tuple(self.sent_path[-1][:2])
        return (self.end_x, self.end_y) if self.gesture == "swipe" else (self.x, self.y)

    @property
    def sent_hit(self):
        """Whether the touch that was really sent was on its target."""
        return self.hit_flag or self.sent_as == "centre"


@dataclass
class StressTimeline:
    """The run's record: what was done, what state it was done in, what came back."""

    run_id: str
    persona_id: str = "default"
    records: list = field(default_factory=list)
    conditions: dict = field(default_factory=dict)  # settings needed to read the run

    def append(self, record):
        self.records.append(record)

    def to_dict(self):
        return {
            "schema_version": SCHEMA_VERSION,
            "run_id": self.run_id,
            "persona_id": self.persona_id,
            "conditions": self.conditions,
            "records": [asdict(r) for r in self.records],
        }

    def write_json(self, path):
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(self.to_dict(), fh, indent=2)
        return path


class AdaptiveFeedbackController:
    """
    Runs the closed loop over a sequence of targets.

    `dispatch(x, y, pre_delay)` performs the touch — an ADB bridge in
    production, a recording stub in tests. One that sets `holds = True` is also
    given how long the finger stays down, as a fourth argument. `probe` measures the reaction;
    `cognitive` converts it into the next stress value. Swapping `cognitive`
    for StaticStress turns the whole thing back into an open-loop noise
    generator, which is exactly the ablation.
    """

    def __init__(self, simulator, cognitive, probe, dispatch, notify=None,
                 clock=time.monotonic, run_id="run", persona_id="default",
                 land_taps=False, conditions=None, wall=time.time):
        self.simulator = simulator
        self.cognitive = cognitive
        self.probe = probe
        self.dispatch = dispatch
        # When True, the *dispatched* point is snapped to the target centre so the
        # tap always lands (reliable navigation during a plan replay), while the
        # record still holds the persona's distorted point/timing. Off for a live
        # run, where the imperfect landing is the whole experiment.
        self.land_taps = land_taps
        # IF-C2-to-C3: called once per completed action, after observation.
        # Optional - the loop is whole without an oracle attached.
        self.notify = notify
        self.clock = clock
        self.wall = wall            # for times other components can line up with
        self.timeline = StressTimeline(run_id=run_id, persona_id=persona_id,
                                       conditions=dict(conditions or {}))
        self._started = None
        self._previous_point = None

    def act(self, target):
        """Perform one action against `target` and fold the app's reaction back in."""
        if self._started is None:
            self._started = self.clock()

        mind = self._mind()
        stress = mind["stress_s"]
        prev_x, prev_y = self._previous_point or (None, None)
        tap = self.simulator.simulate_tap(
            target["x"], target["y"], target["width"], target["height"],
            stress, prev_x=prev_x, prev_y=prev_y,
        )

        before = self.probe.read_signature()
        # The recorded point is always the persona's distorted aim; only the
        # *dispatched* point is snapped to the target when landing is required.
        disp_x, disp_y = tap["actual"]["x"], tap["actual"]["y"]
        if self.land_taps:
            disp_x, disp_y = target["x"], target["y"]
        touches = tap["touches"]
        started_ms = self._epoch_ms(tap["delay"])
        input_s = self._timed_dispatch(disp_x, disp_y, tap["delay"], touches[0])
        # A rage burst pounds the same point again before looking at the
        # screen — which is exactly how the behaviour presents in a human.
        for gap, touch_s in zip(tap.get("rage_gaps", []), touches[1:]):
            # A blocked app holds up the re-taps, not the first tap.
            input_s = max(input_s, self._timed_dispatch(disp_x, disp_y, gap, touch_s))
        completed_ms = self._epoch_ms()
        note_action = getattr(self.probe, "note_action", None)
        if note_action is not None:
            note_action(landed=tap["is_hit"] or self.land_taps, input_s=input_s)
        record = ActionRecord(
            target_element_id=target.get("id", ""),
            x=tap["actual"]["x"],
            y=tap["actual"]["y"],
            hit_flag=tap["is_hit"],
            error_px=tap["error_distance"],
            delay_s=tap["delay"],
            hesitation_s=tap.get("hesitation", 0.0),
            rage_taps=len(tap.get("rage_gaps", [])),
            movement_s=tap.get("movement", 0.0),
            touch_ms=(round(touches[0] * 1000.0, 1)
                      if getattr(self.dispatch, "holds", False) else None),
            sent_as="centre" if self.land_taps else "",
            sent_path=[[disp_x, disp_y, 0.0]] if self.land_taps else None,
            locator=target.get("locator"),
            started_epoch_ms=started_ms,
            completed_epoch_ms=completed_ms,
            **mind,
            **self._react(before),
        )
        return self._finish(record, (tap["actual"]["x"], tap["actual"]["y"]))

    def swipe(self, x1, y1, x2, y2, label="", mapped_path=None, rest_s=0.0):
        """Perform one swipe from (x1, y1) towards (x2, y2), distorted by the
        persona, and fold the app's reaction back in.

        mapped_path: the path an earlier run sent for this swipe. With
        `land_taps` it is sent again as it was, because the taps that follow
        were recorded for exactly the distance that swipe scrolled; the record
        still holds the persona's own gesture.
        rest_s: how long the finger stays still before letting go. A finger that
        lets go while moving throws the list; one that rests drags it, so it
        stops where the finger did.
        """
        if self._started is None:
            self._started = self.clock()
        mind = self._mind()
        gesture = self.simulator.simulate_swipe(x1, y1, x2, y2, mind["stress_s"])
        path, duration_s = list(gesture["path"]), gesture["duration_s"]
        if rest_s > 0:
            ex, ey, t_ms = path[-1]
            path.append((ex, ey, round(t_ms + rest_s * 1000.0, 2)))
            duration_s += rest_s
        touch_ms = round(duration_s * 1000.0, 1)
        if self.land_taps and mapped_path:
            path = [tuple(p) for p in mapped_path]
            duration_s = path[-1][2] / 1000.0

        before = self.probe.read_signature()
        started_ms = self._epoch_ms(gesture["delay"])
        sent_as = self.dispatch.swipe(path, duration_s, gesture["delay"])
        completed_ms = self._epoch_ms()
        note_action = getattr(self.probe, "note_action", None)
        if note_action is not None:
            note_action(landed=True, input_s=None)
        (sx, sy), (ex, ey) = gesture["start"], gesture["end"]
        record = ActionRecord(
            target_element_id=label,
            x=sx, y=sy, end_x=ex, end_y=ey,
            gesture="swipe",
            hit_flag=not gesture["released_early"],
            error_px=round(math.hypot(ex - x2, ey - y2), 2),
            delay_s=gesture["delay"],
            touch_ms=touch_ms,
            started_epoch_ms=started_ms,
            completed_epoch_ms=completed_ms,
            sent_as=sent_as or "",
            sent_path=[list(p) for p in path],
            **mind,
            **self._react(before),
        )
        return self._finish(record, (ex, ey))

    def back(self, press):
        """Press the system's Back key with `press()`. It has no point to aim at, but the app
        can react to it, and a test that leaves it out stands on another page afterwards."""
        if self._started is None:
            self._started = self.clock()
        mind = self._mind()
        before = self.probe.read_signature()
        started_ms = self._epoch_ms()
        press()
        completed_ms = self._epoch_ms()
        note_action = getattr(self.probe, "note_action", None)
        if note_action is not None:
            note_action(landed=True, input_s=None)
        record = ActionRecord(
            target_element_id="", x=None, y=None, hit_flag=True, error_px=0.0, delay_s=0.0,
            gesture="back", started_epoch_ms=started_ms, completed_epoch_ms=completed_ms,
            **mind, **self._react(before))
        self.timeline.append(record)
        return record

    def inconclusive(self, reason):
        """Log that an action could not be performed or judged, for example
        because the screen could not be read. It says nothing about the app, so
        the persona's state does not move and no trigger is sent."""
        if self._started is None:
            self._started = self.clock()
        now = self._epoch_ms()
        record = ActionRecord(
            t_ms=(self.clock() - self._started) * 1000.0, target_element_id="",
            x=None, y=None, hit_flag=False, error_px=0.0, delay_s=0.0,
            ui_delay_ms=None, responded=False, provocation=None, contended=False,
            gesture="none", signal="inconclusive", note=str(reason)[:200],
            started_epoch_ms=now, completed_epoch_ms=now, **self._mind())
        self.timeline.append(record)
        return record

    def _epoch_ms(self, ahead_s=0.0):
        return int(round((self.wall() + ahead_s) * 1000.0))

    def _mind(self):
        """The stress the next action is performed in, and what it is made of."""
        state = getattr(self.cognitive, "state", None)
        return {"stress_s": self.cognitive.stress,
                "cognitive_state": state.value if state is not None else "static",
                **{d: getattr(self.cognitive, d, None)
                   for d in ("frustration", "urgency", "distraction")}}

    def _react(self, before):
        """Observe the app's reaction, let it move the state, and describe it."""
        observation = self.probe.observe(before=before)
        provocation = self.probe.provocation(observation)
        # None is no evidence about the app, which is not evidence that it is
        # fine: the model then holds its frustration instead of settling it.
        self.cognitive.update(provocation)
        response_s = getattr(observation, "response_s", None)
        return {
            "t_ms": (self.clock() - self._started) * 1000.0,
            "ui_delay_ms": observation.ui_delay_ms,   # None when nothing rendered
            "responded": observation.changed,
            "provocation": provocation,
            "contended": observation.contended,
            "signal": getattr(self.probe, "last_signal", ""),
            "response_ms": None if response_s is None else round(response_s * 1000.0, 1),
            "faults": [{"kind": f.kind, "detail": f.detail}
                       for f in getattr(observation, "faults", ())],
        }

    def _finish(self, record, point):
        self.timeline.append(record)
        self._previous_point = point
        if self.notify is not None:
            # After injection completed (bursts included) and the window was
            # read. The notifier owns the settle wait; a failed POST is its
            # problem to count, never the loop's to crash on.
            self.notify(record)
        return record

    def _timed_dispatch(self, x, y, pre_delay, touch_s):
        """Dispatch one tap; return what it cost beyond the planned wait and
        the time the finger was meant to stay down."""
        started = self.clock()
        if getattr(self.dispatch, "holds", False):
            self.dispatch(x, y, pre_delay, touch_s)
            planned = pre_delay + touch_s
        else:
            self.dispatch(x, y, pre_delay)
            planned = pre_delay
        return max(0.0, self.clock() - started - planned)

    def run(self, targets):
        """Perform one action per target in order; return the timeline."""
        for target in targets:
            self.act(target)
        return self.timeline
