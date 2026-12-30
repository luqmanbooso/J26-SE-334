"""Recursive, cache-pruned traversal of a live app — exhaust every screen.

The adaptive loop (`AdaptiveFeedbackController`) decides *how* a touch is
performed; it does not decide *which* element to touch next. Running it over a
fixed list of one screen's targets never leaves that screen: once a tap
navigates away, those fixed coordinates land on whatever is now in front. This
driver sits *above* the controller and supplies the missing *which / when* — a
depth-first walk that taps every reachable target once, recognises navigation by
a change in the screen's identity, and climbs back out with the Android Back
control — tried, then *verified* against the screen it should restore, and
repaired by relaunch-and-replay when the app's Back is not LIFO (see below).
Every real touch still goes through `controller.act`, so the biometrics,
cognitive feedback and timeline are unchanged; this only chooses the order.

Four things make the walk cover an app well rather than stall on one screen:

  * **Screen identity with swap-merging.** A screen is identified by its layout
    signature (which tells screens apart by position even in a Compose app whose
    controls carry no resource-ids), and a tap is recognised as an in-place
    content swap — a filter chip, a tab — when the tapped control is *still on
    screen* afterward (chips and tabs persist; navigation controls and dialog
    buttons vanish). Swap states are merged onto one screen, so the explorer taps
    all the chips/tabs in place instead of treating each as a new screen.
  * **Exits tapped last.** A control whose tap lands on an already-visited
    screen is a back/up/home control; those are *learned* as it goes (and guessed
    on first sight from label/position) and tapped **last**, so a screen finishes
    its real content before any control that would leave it.
  * **Replay recovery.** If a screen is still left with untried targets after the
    main walk (a back control fired early, say), the app is relaunched and the
    recorded route to that screen is replayed to go back and finish it.
  * **Scrolling.** When everything on show has been tried, the screen's list is
    swiped on. How far it moved is read back from what is still visible
    (engine/scrolling.py), so a control keeps one identity wherever it stands.

Two caches keep it finite and non-redundant: `exhausted` screens trigger an
immediate Back instead of re-exploration, and a per-screen `tried` set taps each
target once in total, so cycles (A→B→A) cannot loop. `max_actions`/`max_depth`
default to unlimited; termination comes from the caches (finite screens and
targets), not the caps.

Documented limits (by design):
  * Swap-merging assumes a control that stays on screen after the content changed
    belongs to that screen; a different screen reached by a control that happens
    to persist would be merged too. --signature structural turns merging off
    (every content state is its own screen); --signature frame uses a coarse
    control-set identity instead.
  * A tap returning *up* to a screen on the path unwinds to it without a Back.
  * Climbing back out is Back-first but verified: if the system Back does not
    restore the screen it should (a non-LIFO Back that goes Home or exits the
    app), the walk relaunches and replays that screen's recorded route to it
    rather than trusting the back-stack. The DFS context is kept — the walk
    carries on where it was, it does not restart from the root.
  * Replay assumes the recorded route is deterministic; a route gated behind a
    content state it can't reproduce is marked unreachable and skipped.
  * Only the largest up-and-down list of a screen is scrolled, from where it
    opened downwards. A screen that opens in the middle or at the end of its list
    (a chat) has rows above that are not looked for, and sideways lists are not
    swiped.
"""
import hashlib
import math
import time
from dataclasses import dataclass, field

from bridge.checked_device import PhoneGone
from bridge.hierarchy import (parse_hierarchy, placeholder_for, scroll_view,
                              structural_signature,
                              tappable_targets, text_fields)
from engine.caution import leave_alone
from engine.scrolling import MOVED_PX, ScrollMemory, landmarks


class _LostPlace(Exception):
    """The walk no longer knows which screen it is on — Back left the app, a tap
    opened another app, or Back did not restore the expected screen."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class _BudgetSpent(Exception):
    """The action budget is used up: unwind and stop immediately."""


class _UnwindTo(Exception):
    """A tap returned *up* to a screen already on the DFS path. The app is on
    that ancestor now, so pressing Back would pop past it; instead we unwind the
    recursion to that ancestor's frame, without any Back, and carry on."""

    def __init__(self, sig):
        super().__init__(sig)
        self.sig = sig


@dataclass
class ExplorationResult:
    """What a traversal did: the biometric timeline plus the coverage record."""

    timeline: object
    stop_reason: str
    screens_discovered: int
    screens_exhausted: int
    actions: int
    navigations: int
    relaunches: int
    first_target: dict = None
    log_lines: list = field(default_factory=list)
    screens: list = field(default_factory=list)   # structured screen graph
    plan: list = field(default_factory=list)       # ordered device-action stream (for replay)
    fingerprints: dict = field(default_factory=dict)  # frame sig -> screen fingerprint
    swipes: int = 0                                # how many of `actions` were swipes
    left_alone: list = field(default_factory=list)  # risky controls not pressed

    def to_dict(self):
        return {
            "stop_reason": self.stop_reason,
            "left_alone": self.left_alone,
            "counters": {
                "screens_discovered": self.screens_discovered,
                "screens_exhausted": self.screens_exhausted,
                "taps": self.actions - self.swipes,
                "swipes": self.swipes,
                "navigations": self.navigations,
                "relaunches": self.relaunches,
            },
            "screens": self.screens,
        }


def _element_key(element, scrolled=0.0):
    """A target's identity within a screen, stable across re-dumps. `scrolled` is
    how far the list it sits in has moved, so that scrolling does not change it."""
    return (element.resource_id, element.element_id,
            int(round(element.x)), int(math.floor(element.y + scrolled + 0.5)),
            int(round(element.width)), int(round(element.height)))


# How long the finger rests at the end of a scroll. Android takes a finger that
# has been still for 40 ms as stopped, so the list is dragged and not thrown.
SCROLL_REST_S = 0.10

# How many swipes to spend finding a list again that was thrown out of sight.
MAX_COME_BACK = 8

_EXIT_WORDS = ("back", "up", "home", "close", "cancel", "dismiss",
               "navigate", "return", "previous", "arrow")


def _looks_like_exit(element):
    """A first-sight guess that a control leaves the screen (back/up/home).

    Only a hint for the first visit — the real signal is learned (a tap that
    lands on an already-visited screen). Matches a back-ish label/resource-id,
    or a small icon parked in the top-left corner (the usual up affordance).
    """
    text = (element.element_id or "").lower()
    rid = (element.resource_id or "").lower()
    if any(w in text for w in _EXIT_WORDS) or any(w in rid for w in _EXIT_WORDS):
        return True
    return (element.width <= 160 and element.height <= 160
            and element.x <= 160 and element.y <= 280)


class AppExplorer:
    """Depth-first, cache-pruned traversal driver over the adaptive controller.

    All collaborators are injected so it runs with no device: ``dump`` returns
    the current hierarchy (an ElementTree root), ``press_back`` performs the
    system Back, ``identity_fn`` reduces a dump to a screen identity (default
    `frame_signature`), ``current_package`` (optional) reports the foreground app
    for the "left the app" guard, and ``relaunch`` (optional) brings the app back
    and powers replay recovery.
    """

    def __init__(self, controller, dump, press_back,
                 base_signature=structural_signature, merge_swaps=True,
                 current_package=None,
                 app_package=None, relaunch=None, max_actions=None, max_depth=None,
                 max_relaunches=5, settle_s=0.4, sleep=time.sleep, reporter=None,
                 min_side=20.0, max_frac=0.95, ready_tries=12, ready_interval=1.0,
                 stable_tries=3, stable_interval=0.4, dump_retries=3,
                 type_text=None, fill_forms=False,
                 confirm_stay=False, stay_grace_s=None, fingerprint=None, activity=None,
                 strategy="in-order", seed=0, max_scroll_pages=5,
                 allow_risky=False):
        # allow_risky: also press what says it deletes data or spends money.
        self.allow_risky = allow_risky
        self.left_alone = {}          # label -> None, in the order they were met
        # max_scroll_pages: how far down a list to go, in heights of the list, so
        # an endless feed ends. 0 turns scrolling off, as does a dispatcher that
        # cannot swipe.
        self.max_scroll_pages = max_scroll_pages
        self._scroll = {}             # frame -> ScrollMemory
        self.swipes = 0
        # max_actions / max_depth default to None = unlimited: the walk runs
        # until the reachable app is exhausted. Termination holds on a finite
        # app regardless — each (screen, target) is tapped once and exhausted
        # screens are not re-entered — so a cap is only a budget.
        # strategy: which control a persona tries next: "in-order" (as listed),
        # "largest-first" or "random" (reproducible from `seed`).
        self.strategy = strategy
        self.seed = seed
        self.controller = controller
        self.dump = dump
        self.press_back = press_back
        self.base_signature = base_signature
        self.merge_swaps = merge_swaps
        self.current_package = current_package
        self.app_package = app_package
        self.relaunch = relaunch
        self.max_actions = max_actions
        self.max_depth = max_depth
        self.max_relaunches = max_relaunches
        self.settle_s = settle_s
        self.sleep = sleep
        self.reporter = reporter
        self.min_side = min_side
        self.max_frac = max_frac
        self.type_text = type_text          # callable(x, y, text) or None
        self.fill_forms = fill_forms
        self._filled = set()                # frames whose text fields we filled
        # A slow / async screen (e.g. a Jetpack Compose app that renders content
        # seconds after the tap) can still be showing the *old* screen when the
        # post-tap dump samples, so a real navigation reads as a no-op "stay".
        # That branch is then pruned and the app looks "exhausted" after only a
        # few taps (the Business/Learn tabs get dropped). With confirm_stay on,
        # an apparent stay is re-sampled after `stay_grace_s` before it is
        # trusted. The grace scales with settle_s (the user's slowness hint).
        self.confirm_stay = confirm_stay
        self.stay_grace_s = (stay_grace_s if stay_grace_s is not None
                             else max(1.0, 2.0 * settle_s))
        self.ready_tries = ready_tries
        self.ready_interval = ready_interval
        self.stable_tries = stable_tries
        self.stable_interval = stable_interval
        self.dump_retries = dump_retries

        self._canon = {}              # base signature -> canonical frame id (swap merging)
        self.visited = set()          # frame ids entered at least once
        self.exhausted = set()        # frame ids with every target tapped
        self.tried = {}               # frame -> set(element keys tapped)
        self.seen = {}                # frame -> set(element keys ever enumerated)
        self.exits = set()            # (frame, key) learned to leave the screen
        self.paths = {}               # frame -> route of keys from root (for replay)
        self.actions_used = 0
        self.navigations = 0
        self.relaunches = 0
        self.first_target = None

        self._stack = []              # frames on the current DFS path (cycle guard)
        self._log = []
        self._screen_no = {}          # frame -> small integer id, discovery order
        self._screens = {}            # frame -> structured record for the graph

        # Compiled-path capture (for fast replay later). `fingerprint()` returns
        # a cheap screen fingerprint (see engine/fingerprint.py); it is sampled
        # once per screen so replay can verify it is on the right screen without
        # a full dump. `_plan` is the ordered device-action stream.
        self.fingerprint = fingerprint
        # `activity()` returns the current 'pkg/Activity' (see bridge.device
        # .foreground_activity). Recorded per tap so replay can verify the screen by
        # activity name — robust and pixel-free, unlike the screenshot fingerprint,
        # which is unreliable on photo-heavy screens (and a stuck shade corrupts).
        self.activity = activity
        self._plan = []               # ordered actions: tap / swipe / back / relaunch / settext
        self._fingerprints = {}       # frame -> fingerprint string

    def _record(self, kind, **data):
        """Append one device action to the compiled plan (order == execution)."""
        step = {"n": len(self._plan), "kind": kind}
        step.update(data)
        self._plan.append(step)

    def _fp_now(self):
        """Fingerprint the current screen (safe: None if unavailable)."""
        if self.fingerprint is None:
            return None
        try:
            return self.fingerprint() or None
        except Exception:
            return None

    def _activity_now(self):
        """Current 'pkg/Activity' for per-step replay verification (None if n/a)."""
        if self.activity is None:
            return None
        try:
            return self.activity() or None
        except Exception:
            return None

    def _snap_fingerprint(self, frame):
        if self.fingerprint is None or frame in self._fingerprints:
            return
        fp = self._fp_now()
        if fp:
            self._fingerprints[frame] = fp

    # --- naming / logging ---------------------------------------------------

    def _sid(self, frame):
        if frame not in self._screen_no:
            self._screen_no[frame] = len(self._screen_no) + 1
        return self._screen_no[frame]

    def _name(self, frame):
        return "screen#{}".format(self._sid(frame))

    def _screen(self, frame, n_targets):
        record = self._screens.get(frame)
        if record is None:
            record = {"id": self._sid(frame), "sig": frame[:10], "targets": n_targets,
                      "exhausted": False, "edges": []}
            self._screens[frame] = record
        else:
            record["targets"] = max(record["targets"], n_targets)
        return record

    def _line(self, depth, text):
        self._log.append("{}{}".format("  " * depth, text))

    def _emit(self, depth, index, label, event, record, kind="tap"):
        self._line(depth, "{}[{:>3}] {:<30} {}".format(
            kind, index, "'" + label + "'", event))
        if self.reporter is not None:
            self.reporter(index, label, record, event, depth)

    # --- guards -------------------------------------------------------------

    def _budget_left(self):
        return self.max_actions is None or self.actions_used < self.max_actions

    def _left_the_app(self):
        if self.app_package is None or self.current_package is None:
            return False
        package = self.current_package()
        return bool(package) and package != self.app_package

    def _targets(self, root):
        targets = tappable_targets(parse_hierarchy(root), self.min_side, self.max_frac)
        if self.allow_risky:
            return targets
        kept, left = leave_alone(targets)
        for element in left:
            label = " / ".join(element.element_id.split("\n"))
            if label not in self.left_alone:
                self.left_alone[label] = None
                self._line(0, f"left alone, could change data or cost money: {label!r}")
        return kept

    def _fill_forms(self, root, frame):
        """Type a placeholder into every text field on this screen once. Marks
        the frame filled so it is not retyped, and returns a fresh dump if it
        typed anything, else None (so the caller just proceeds to tap)."""
        self._filled.add(frame)
        if not (self.fill_forms and self.type_text):
            return None
        fields = text_fields(parse_hierarchy(root), self.min_side)
        if not fields:
            return None
        for f in fields:
            self.type_text(f.x, f.y, placeholder_for(f))
            self._record("settext", x=f.x, y=f.y, text=placeholder_for(f))
            self.sleep(0.2)
        self.press_back()          # drop the soft keyboard so the submit stays hittable
        self._record("back", note="drop-keyboard")
        self.sleep(self.settle_s)
        self._line(0, "filled {} text field(s) on {}".format(
            len(fields), self._name(frame)))
        return self._stable_dump()

    def _identity(self, root):
        """The screen a dump belongs to. Starts from the base signature (which
        distinguishes screens — by bounds even when there are no resource-ids),
        then maps any state that was learned to be a content-swap of a screen
        (`_canon`) back onto that screen, so chips/tabs don't split it apart."""
        base = self.base_signature(root)
        return self._canon.get(base, base)

    def _ordered_targets(self, root, frame):
        """This screen's targets in the persona's order, with likely *exit*
        controls moved to the end, so a screen's real content is tapped before
        any control that would leave it. `sorted` is stable, so document order
        is preserved within each rank."""
        keyed = [(k, e) for k, e in self._keyed(root, frame)
                 if not self._memory(frame).wait_for(e)]

        def is_exit(key, element):
            return (frame, key) in self.exits or _looks_like_exit(element)

        return sorted(keyed, key=lambda ke: (1 if is_exit(*ke) else 0,
                                             self._preference(ke[1], ke[0])))

    # --- scrolling ----------------------------------------------------------

    def _view(self, root):
        """The scrolling part of a dump, or None if there is none we can swipe."""
        if (not self.max_scroll_pages
                or getattr(self.controller, "swipe", None) is None
                or getattr(self.controller.dispatch, "swipe", None) is None):
            return None
        return scroll_view(root)

    def _memory(self, frame):
        return self._scroll.setdefault(frame, ScrollMemory())

    def _locate(self, root, frame):
        """Read back how far this screen's list is scrolled."""
        memory, view = self._memory(frame), self._view(root)
        if not memory.locate(view):
            memory.restart(view)
        return memory

    def _keyed(self, root, frame):
        """(key, element) for every target, keyed by its place in the list."""
        view, memory = self._view(root), self._memory(frame)
        inside = view.inside if view is not None else ()
        return [(memory.known(_element_key(e, memory.offset)) if e in inside
                 else _element_key(e), e) for e in self._targets(root)]

    def _is_frame(self, root, frame):
        """Is this dump `frame`, wherever its list happens to stand?"""
        if self._identity(root) == frame:
            return True
        if not self._memory(frame).recognises(self._view(root)):
            return False
        self._adopt(root, frame)
        return True

    def _adopt(self, root, frame):
        """A scrolled state is the same screen, not a new one."""
        base = self.base_signature(root)
        if base not in self.visited:
            self._canon.setdefault(base, frame)

    def _scroll_on(self, root, frame, depth):
        """Everything on show has been tried: move the list to show more.
        Returns the new dump, or None when there is nowhere left to go."""
        memory = self._memory(frame)
        if memory.view is None:
            return None
        if not memory.at_end:
            if memory.offset < self.max_scroll_pages * memory.view.height:
                return self._scroll_once(frame, "down", depth)
            memory.at_end = True         # far enough; now take the cut-off row too
            return root
        direction = memory.direction_of(self.seen[frame] - self.tried[frame])
        return None if direction is None else self._scroll_once(frame, direction, depth)

    def _swipe(self, view, frame, direction):
        """One swipe along the list. Returns its record and the settled dump."""
        x = (view.x1 + view.x2) / 2.0
        ys = (view.y1 + 0.8 * view.height, view.y1 + 0.2 * view.height)
        y1, y2 = ys if direction == "down" else ys[::-1]
        label = "scroll " + direction
        self._record("swipe", screen_sig=frame, label=label, x1=x, y1=y1, x2=x, y2=y2,
                     rest_s=SCROLL_REST_S, fp=self._fp_now(),
                     activity=self._activity_now())
        step = self._plan[-1]
        record = self.controller.swipe(x, y1, x, y2, label=label, rest_s=SCROLL_REST_S)
        step["path"] = record.sent_path  # replay needs the same distance
        self.actions_used += 1
        self.swipes += 1
        self.sleep(self.settle_s)
        root = self._stable_dump()
        step["list"] = landmarks(self._view(root))   # lets replay see how far it went
        if self._left_the_app():
            step["exits_app"] = True
            raise _LostPlace("a swipe opened another app")
        return record, root

    def _scroll_once(self, frame, direction, depth, again=True):
        """Swipe once and find out where the list is now. Returns the new dump."""
        memory = self._memory(frame)
        view, before, swipes = memory.view, memory.offset, self.swipes
        record, root = self._swipe(view, frame, direction)
        index, label = self.actions_used - 1, "scroll " + direction
        now = self._view(root)

        travel = 0.6 * view.height * (1 if direction == "down" else -1)

        if now is None or not (now.same_place(view)
                               or memory.recognises(now, before + travel)):
            memory.blocked(direction)
            memory.at_end = True
            if self._identity(root) == frame:
                self._emit(depth, index, label, "stay", record, kind="swipe")
                return root
            self._emit(depth, index, label, "opened something else, back", record,
                       kind="swipe")
            return self._back_to(frame)

        found = memory.locate(now, expected=before + travel)
        back = "up" if direction == "down" else "down"
        for _ in range(MAX_COME_BACK):   # went too far: come back until it is known
            if found or not self._budget_left():
                break
            last = now
            _, root = self._swipe(now, frame, back)
            now = self._view(root)
            if now is None or now == last:
                break                    # it will not go further back
            found = memory.locate(now, expected=before)
        if not found:
            memory.restart(now, at_end=True)
            self._emit(depth, index, label, "list changed", record, kind="swipe")
            return root

        moved = memory.offset - before
        onward = moved if direction == "down" else -moved
        if abs(moved) > MOVED_PX:
            self._adopt(root, frame)
        # Back after being thrown too far is still a move; back from one swipe
        # is a list that had been pulled past its end.
        if onward > MOVED_PX or (abs(moved) > MOVED_PX and self.swipes - swipes > 1):
            self._emit(depth, index, label, "moved {:+.0f} px".format(moved), record,
                       kind="swipe")
            return root
        self._emit(depth, index, label, "did not move" if abs(moved) <= MOVED_PX else
                   "bounced back {:.0f} px".format(-onward), record, kind="swipe")
        if self.confirm_stay and again and self._budget_left():
            return self._scroll_once(frame, direction, depth, again=False)
        memory.blocked(direction)
        return root

    def _bring_into_view(self, root, key):
        """Scroll until the control `key` shows. Returns (dump, element or None)."""
        frame = self._identity(root)
        memory = self._locate(root, frame)
        for _ in range(4 * self.max_scroll_pages + 1):
            element = next((e for k, e in self._keyed(root, frame) if k == key), None)
            if element is not None:
                return root, element
            if memory.view is None or key not in memory.keys or not self._budget_left():
                break
            direction = memory.direction_to(memory.keys[key])
            if direction is None:
                break
            before = memory.offset
            try:
                root = self._scroll_once(frame, direction, 0)
            except _LostPlace:
                break
            if abs(memory.offset - before) <= MOVED_PX:
                break
        return root, None

    def _preference(self, element, key=None):
        """Rank of a control within its screen; lower is tried earlier. Depends
        on the control alone, so a revisited screen keeps its order."""
        if self.strategy == "largest-first":
            return -element.area
        if self.strategy == "random":
            key = f"{self.seed}|{key or _element_key(element)}".encode()
            return int.from_bytes(hashlib.sha256(key).digest()[:8], "big")
        return 0

    def _tried_total(self):
        return sum(len(v) for v in self.tried.values())

    def _work_remains(self):
        for frame in self.visited:
            if frame in self.exhausted:
                continue
            if self.seen.get(frame, set()) - self.tried.get(frame, set()):
                return True
        return False

    # --- navigation control -------------------------------------------------

    def _back_to(self, frame):
        """Climb back to `frame` after exploring below it.

        Back-first, but never trusted: issue the system Back, then *verify* we
        actually landed on `frame`. Many apps — single-activity Compose ones
        especially — do not honour a LIFO back-stack: Back can jump Home, exit
        the app, or land several screens away. When Back did not restore
        `frame`, repair deterministically by relaunching and replaying the
        recorded route to it (`_replay_back_to`), which assumes nothing about
        the back-stack. Returns the dump we land on; raises `_LostPlace` only
        when the repair itself is impossible, leaving the walk's relaunch logic
        to handle the genuinely-lost case."""
        self.press_back()
        self._record("back")
        self.sleep(self.settle_s)
        if not self._left_the_app():
            root = self._stable_dump()
            if self._is_frame(root, frame):
                return root                      # the app's Back was LIFO
        return self._replay_back_to(frame)       # non-LIFO Back: repair by replay

    def _replay_back_to(self, frame):
        """Back did not restore `frame` (a non-LIFO jump, or it left the app).
        Relaunch and replay `frame`'s recorded route to stand on it again,
        without unwinding the walk or re-exploring from the root. The DFS stack
        is left untouched: logically we are still on `frame` with its ancestors
        below it."""
        if not (self.seen.get(frame, set()) - self.tried.get(frame, set())):
            # Nothing left to do on `frame` itself — we were only climbing
            # through it. Don't spend a relaunch standing back on a finished
            # screen; let the walk decide (it stops if no work remains anywhere,
            # or relaunch-recovers the specific screen that still has targets).
            raise _LostPlace("Back did not restore {} (already done)".format(
                self._name(frame)))
        if self.relaunch is None or frame not in self.paths:
            raise _LostPlace("Back did not restore {}; no replay route".format(
                self._name(frame)))
        if self.relaunches >= self.max_relaunches:
            raise _LostPlace("Back did not restore {}; relaunch cap ({}) reached".format(
                self._name(frame), self.max_relaunches))
        self.relaunches += 1
        self._line(0, "- Back missed {}; relaunch+replay to it [{}/{}]".format(
            self._name(frame), self.relaunches, self.max_relaunches))
        self.relaunch()
        self._record("relaunch")
        root = self._replay(list(self.paths[frame]), start=self._await_ready())
        if root is None or not self._is_frame(root, frame):
            raise _LostPlace("replay to {} failed".format(self._name(frame)))
        return root

    def _dump_once(self):
        """One dump, tolerant of a transient bad read. Right after a (re)launch
        the device can briefly return an empty or malformed hierarchy — the adb
        layer raises then ("no <hierarchy> element"). Retry a few times before
        turning it into a `_LostPlace`, which the walk recovers from by relaunch
        rather than crashing the whole run."""
        last = None
        for attempt in range(max(1, self.dump_retries)):
            try:
                return self.dump()
            except Exception as exc:          # transient adb / XML-parse failure
                last = exc
                self.sleep(self.stable_interval)
        note = getattr(self.controller, "inconclusive", None)
        if note is not None:
            note("screen could not be read: {}".format(last))
        raise _LostPlace("dump failed ({})".format(last))

    def _await_ready(self):
        """After a (cold) launch, the app shows a splash and then loads its first
        screen progressively. Poll until the screen has tappable targets *and*
        has stopped changing (two equal signatures in a row), so the walk reads a
        fully-loaded screen, not a splash or a half-rendered one."""
        root = self._dump_once()
        prev = None
        for _ in range(self.ready_tries):
            sig = self.base_signature(root)
            if self._targets(root) and sig == prev:
                return root
            prev = sig
            self.sleep(self.ready_interval)
            root = self._dump_once()
        return root

    def _stable_dump(self):
        """Dump, then wait until the screen stops changing — progressive content
        loading or an animation can otherwise give the same screen a different
        signature depending on how far it had rendered, which splits one screen
        into several and breaks the cache. Returns the first settled dump."""
        root = self._dump_once()
        prev = self.base_signature(root)
        for _ in range(self.stable_tries):
            self.sleep(self.stable_interval)
            nxt = self._dump_once()
            sig = self.base_signature(nxt)
            if sig == prev:
                return nxt
            prev, root = sig, nxt
        return root

    # --- the walk -----------------------------------------------------------

    def run(self):
        """Explore the reachable app, then replay-recover any screen left with
        untried targets. Returns a result. If the phone is disconnected the walk
        ends there: what it did until then is real and is kept."""
        try:
            reason = self._walk()
            reason = self._recover(reason)
        except PhoneGone as gone:
            reason = f"the phone was disconnected ({gone})"
            self.controller.timeline.conditions["stopped_early"] = reason
        return self._result(reason)

    def _walk(self):
        while True:
            try:
                root = self._await_ready()   # inside the try: a failed first/
                self._explore(root, 0, [])   # post-relaunch dump recovers, not crash
                return "exhausted the reachable app"
            except _BudgetSpent:
                return "action budget ({}) reached".format(self.max_actions)
            except _UnwindTo:
                return "unwind target was no longer on the path"
            except _LostPlace as lost:
                if not self._budget_left():
                    return "{}; budget reached".format(lost.reason)
                if not self._work_remains():
                    return "{}; nothing left to exhaust".format(lost.reason)
                if self.relaunch is None:
                    return "{}; relaunch disabled".format(lost.reason)
                if self.relaunches >= self.max_relaunches:
                    return "{}; relaunch cap ({}) reached".format(
                        lost.reason, self.max_relaunches)
                self.relaunches += 1
                self._line(0, "- {}; relaunching app [{}/{}]".format(
                    lost.reason, self.relaunches, self.max_relaunches))
                self.relaunch()
                self._record("relaunch")
                self._stack = []
                # loop: _await_ready() runs again at the top of the try

    def _explore(self, root, depth, path):
        frame = self._identity(root)
        if frame in self.exhausted:
            return                       # already fully done; caller backs out
        self.visited.add(frame)
        self._snap_fingerprint(frame)
        self.tried.setdefault(frame, set())
        self.seen.setdefault(frame, set())
        self.paths.setdefault(frame, list(path))   # first known route from root
        self._stack.append(frame)
        self._line(depth, "enter {} [{}] depth={}".format(self._name(frame), frame[:8], depth))
        try:
            while True:
                if not self._budget_left():
                    raise _BudgetSpent
                memory = self._locate(root, frame)
                targets = self._ordered_targets(root, frame)
                self.seen[frame].update(k for k, _ in targets)
                if memory.view is not None:
                    memory.keys.update((k, e.y + memory.offset) for k, e in targets
                                       if memory.holds(e))
                screen = self._screen(frame, len(self.seen[frame]) if memory.keys
                                      else len(targets))
                if self.first_target is None and targets:
                    self.first_target = targets[0][1].as_target()

                # Optionally fill any text fields once before tapping, so a
                # login/sign-up screen whose submit only needs non-empty boxes
                # can be passed instead of looping (the DFS otherwise only taps).
                if self.fill_forms and frame not in self._filled:
                    filled = self._fill_forms(root, frame)
                    if filled is not None:
                        root = filled
                        continue

                key, nxt = next(((k, e) for k, e in targets
                                 if k not in self.tried[frame]), (None, None))
                if nxt is None:
                    scrolled = self._scroll_on(root, frame, depth)
                    if scrolled is not None:
                        root = scrolled
                        continue
                    self.exhausted.add(frame)
                    screen["exhausted"] = True
                    self._line(depth, "{} exhausted ({} targets)".format(
                        self._name(frame), screen["targets"]))
                    return

                self.tried[frame].add(key)
                # Fingerprint the screen *as it looks right now*, before the tap.
                # A per-step fingerprint (not just one per screen) lets replay
                # verify tab/chip-swap states that share a structural signature.
                self._record("tap", screen_sig=frame,
                             label=(nxt.element_id or nxt.resource_id or "?")[:60],
                             target=nxt.as_target(), fp=self._fp_now(),
                             in_list=memory.holds(nxt),
                             activity=self._activity_now())
                record = self.controller.act(nxt.as_target())
                self.actions_used += 1
                index = self.actions_used - 1
                label = (nxt.element_id or nxt.resource_id or "?")[:30]
                self.sleep(self.settle_s)

                new_root = self._stable_dump()
                new_base = self.base_signature(new_root)
                new_frame = self._canon.get(new_base, new_base)

                # An apparent no-op may be a slow navigation that had not begun
                # rendering when we sampled. Give it one more grace + stable dump
                # before trusting the "stay" — this is what stops a slow Compose
                # app's tab/section taps from being silently dropped (and the app
                # wrongly declared exhausted after a handful of taps).
                if new_frame == frame and self.confirm_stay:
                    self.sleep(self.stay_grace_s)
                    retry_root = self._stable_dump()
                    retry_base = self.base_signature(retry_root)
                    retry_frame = self._canon.get(retry_base, retry_base)
                    if retry_frame != frame:
                        new_root, new_base, new_frame = retry_root, retry_base, retry_frame

                if new_frame == frame:          # no-op, or a swap state already merged
                    self._emit(depth, index, label, "stay", record)
                    root = new_root
                    continue

                # The screen changed. If the tapped control is still on screen, it
                # was a chip/tab that swapped the content in place — persisting
                # controls stay, navigation controls and dialog buttons vanish —
                # so fold this new state into the current screen and carry on.
                if (self.merge_swaps and new_base not in self._canon
                        and any(k == key for k, _ in self._keyed(new_root, frame))):
                    self._canon[new_base] = frame
                    memory.at_end = False       # other content, maybe a longer list
                    self._emit(depth, index, label, "swap (same screen)", record)
                    root = new_root
                    continue

                if self._left_the_app():        # a tap opened another app
                    # Mark this tap in the plan so replay can skip it (never
                    # re-open the share/dialer/chooser it triggered).
                    if self._plan:
                        self._plan[-1]["exits_app"] = True
                    self._emit(depth, index, label, "left-app", record)
                    screen["edges"].append({"via": label, "to": "left-app"})
                    raise _LostPlace("a tap opened another app")

                self.navigations += 1
                if new_frame in self.visited:   # went to a screen we've seen: an exit control
                    self.exits.add((frame, key))

                if new_frame in self.exhausted:            # been there, done it
                    self._emit(depth, index, label,
                               "nav->{} (done, back)".format(self._name(new_frame)), record)
                    screen["edges"].append({"via": label, "to": self._sid(new_frame),
                                            "note": "already-exhausted"})
                    root = self._back_to(frame)
                    continue

                if new_frame in self._stack:               # returned up to an ancestor
                    self._emit(depth, index, label,
                               "nav->{} (returned to ancestor)".format(self._name(new_frame)),
                               record)
                    screen["edges"].append({"via": label, "to": self._sid(new_frame),
                                            "note": "cycle"})
                    raise _UnwindTo(new_frame)

                if self.max_depth is not None and depth + 1 > self.max_depth:  # too deep
                    self._emit(depth, index, label,
                               "nav->{} (depth cap, back)".format(self._name(new_frame)), record)
                    screen["edges"].append({"via": label, "to": self._sid(new_frame),
                                            "note": "depth-capped"})
                    root = self._back_to(frame)
                    continue

                # a genuinely new screen: descend, exhaust it, then climb back
                self._emit(depth, index, label,
                           "nav->{} (descend)".format(self._name(new_frame)), record)
                screen["edges"].append({"via": label, "to": self._sid(new_frame)})
                try:
                    self._explore(new_root, depth + 1, path + [key])
                except _UnwindTo as unwind:
                    if unwind.sig != frame:
                        raise                 # a deeper tap returned above us: keep unwinding
                    root = self._stable_dump()   # the app is back on this screen; carry on
                    continue
                root = self._back_to(frame)
        finally:
            if self._stack and self._stack[-1] == frame:
                self._stack.pop()

    # --- replay recovery ----------------------------------------------------

    def _replay(self, path, start=None):
        """Relaunch leaves us at the root; re-tap `path`'s keys to reach a screen
        again. Returns the root we land on, or None if a key is no longer there."""
        root = start if start is not None else self._dump_once()
        for key in path:
            if not self._budget_left():
                return None
            root, element = self._bring_into_view(root, key)
            if element is None:
                return None
            frame = self._identity(root)
            self._record("tap", screen_sig=frame, label=(element.element_id or "?")[:60],
                         target=element.as_target(), fp=self._fp_now(),
                         in_list=self._memory(frame).holds(element),
                         activity=self._activity_now())
            self.controller.act(element.as_target())
            self.actions_used += 1
            self.sleep(self.settle_s)
            root = self._stable_dump()
        return root

    def _recover(self, reason):
        """Go back and finish any screen the main walk left with untried targets,
        by relaunching and replaying its recorded route. Each pass finishes a
        screen, makes some progress, or marks the screen unreachable, so it
        terminates. Needs `relaunch` to get a clean route from the root."""
        if self.relaunch is None:
            return reason
        unreachable = set()
        passes = 0
        while self._budget_left() and passes < 2 * len(self.visited) + 20:
            frame = next((f for f in sorted(self.visited, key=self._sid)
                          if f not in self.exhausted and f not in unreachable
                          and f in self.paths
                          and (self.seen.get(f, set()) - self.tried.get(f, set()))),
                         None)
            if frame is None:
                break
            passes += 1
            before = self._tried_total()
            untried = len(self.seen[frame] - self.tried[frame])
            self._line(0, "- recovery: replay to {} ({} untried target(s))".format(
                self._name(frame), untried))
            self.relaunches += 1
            self.relaunch()
            self._record("relaunch")
            self._stack = []
            try:
                root = self._replay(list(self.paths[frame]), start=self._await_ready())
            except _LostPlace:
                root = None
            if root is None or not self._is_frame(root, frame):
                unreachable.add(frame)
                self._line(0, "  recovery: route to {} no longer valid; skipping".format(
                    self._name(frame)))
                continue
            try:
                self._explore(root, len(self.paths[frame]), list(self.paths[frame]))
            except _BudgetSpent:
                return "{}; recovery hit the action budget".format(reason)
            except (_LostPlace, _UnwindTo):
                pass
            if self._tried_total() == before:
                unreachable.add(frame)       # no progress — give up on this one
        if self.relaunches or passes:
            return "{} (+{} recovery pass{})".format(
                reason, passes, "" if passes == 1 else "es")
        return reason

    def _result(self, reason):
        self._line(0, "=== summary: {} screens discovered, {} exhausted, {} taps, "
                      "{} swipes, {} navigations, {} relaunches; stopped: {}".format(
                          len(self.visited), len(self.exhausted),
                          self.actions_used - self.swipes, self.swipes,
                          self.navigations, self.relaunches, reason))
        screens = [self._screens[s] for s in
                   sorted(self._screens, key=lambda s: self._screens[s]["id"])]
        return ExplorationResult(
            timeline=self.controller.timeline,
            stop_reason=reason,
            screens_discovered=len(self.visited),
            screens_exhausted=len(self.exhausted),
            actions=self.actions_used,
            swipes=self.swipes,
            left_alone=list(self.left_alone),
            navigations=self.navigations,
            relaunches=self.relaunches,
            first_target=self.first_target,
            log_lines=self._log,
            screens=screens,
            plan=self._plan,
            fingerprints=self._fingerprints,
        )
