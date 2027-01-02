"""C2's engine for a program that drives the run itself: the group's desktop app.

The command-line runners own their loop. The app's end-to-end pipeline has its
own, with a fault of C1 before the taps and a check by C3 after each of them, so
it takes the engine one step at a time:

    session = on_phone("com.example.app", serial, profile="rushed")
    target = session.next_target()      # a button of the page in front, or None
    record = session.tap(target)        # the app's reaction has moved the stress
    session.scroll()
    session.save("results/e2e_1")       # the timeline, and the trace C4 imports

Without a phone, `practice` goes through the same steps. Gestures are computed
but not sent, and as no app reacts, nothing is ever taken for a reaction.
"""
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

from bridge.adb_bridge import ADBBridge
from bridge.checked_device import PhoneGone
from bridge.device import (AdbDispatcher, foreground_activity, foreground_package,
                           frame_probe, probe_conditions, screen_scale,
                           wait_until_usable, warn_if_disturbed)
from bridge.hierarchy import UiElement, parse_hierarchy, scroll_view, tappable_targets
from engine.caution import leave_alone
from engine.controller import AdaptiveFeedbackController
from engine.cycle import PageCycle
from engine.explorer import SCROLL_REST_S
from engine.store import save_run
from models.profiles import build_engine, engine_conditions

BASELINES = Path(__file__).resolve().parents[1] / "results" / "baselines"


@contextmanager
def _phone_needed():
    """`PhoneGone` stops a command-line run whatever it is doing. In a thread of
    the app it would end the thread without a word, so it becomes an error here."""
    try:
        yield
    except PhoneGone as gone:
        raise ConnectionError(f"the phone was disconnected ({gone})") from gone


class AppSession:
    def __init__(self, controller, cycle, package, read_screen=None, disturbed=False,
                 settle_s=0.7, sleep=time.sleep, press_back=None):
        self.controller = controller
        self.package = package
        self.disturbed = disturbed          # a message can pop up under a tap
        self._cycle = cycle
        self._read_screen = read_screen     # None: there is no phone
        self._settle_s = settle_s
        self._sleep = sleep
        self._tapped = False
        self._press_back = press_back

    @property
    def live(self):
        """Whether a real app reacts, so that the stress means something."""
        return self._read_screen is not None

    @property
    def stress(self):
        """Now, with the app's last reaction in it."""
        return self.controller.cognitive.stress

    @property
    def actions(self):
        """How many actions were done, swipes included: the last one's place in the timeline."""
        return len(self.controller.timeline.records)

    @property
    def strength(self):
        """How strongly stress shows in the touches: "exaggerated" or "published"."""
        return self.controller.timeline.conditions["strength"]

    @property
    def state(self):
        return self.controller.cognitive.state.value

    def buttons(self):
        """What the page in front offers to tap, risky buttons left out."""
        with _phone_needed():
            return self._cycle.read_targets()

    def next_target(self):
        """The next button of the page in front. A page without one, such as an open menu
        whose entries cannot be told apart from text, is left with Back first. None if
        there is no button after that either."""
        with _phone_needed():
            self._sleep(self._settle_s)     # the last tap may only be opening a page
            if self._tapped:
                # It can also have closed a dialog, or changed the page without opening another
                # one. The activity does not show that, so the buttons are read again.
                self._tapped = False
                target = self._cycle.next(changed=True)
            else:
                target = self._cycle.next()
            if target is None and self._press_back is not None:
                self.back()
                self._sleep(self._settle_s)
                target = self._cycle.next(changed=True)
            return target

    def find(self, locator):
        """The button a recorded locator names, or None if this page does not show it.
        For walking a journey of C4 again: risky buttons stay out here too."""
        with _phone_needed():
            self._sleep(self._settle_s)
            shown = [b for b in self._cycle.read_targets() if locator and any(
                locator.get(key) == value for key, value in (
                    ("text", b.text), ("content_desc", b.desc), ("resource_id", b.resource_id)) if value)]
            return shown[0] if shown else None

    def tap(self, target):
        self._tapped = True
        with _phone_needed():
            return self.controller.act(target.as_target())

    def back(self):
        """Press the Back key. None if there is no phone."""
        if self._press_back is None:
            return None
        self._tapped = True
        with _phone_needed():
            return self.controller.back(self._press_back)

    def scroll(self):
        """Swipe down the page's list. None if nothing on the page scrolls."""
        if not self.live:
            return None
        with _phone_needed():
            view = scroll_view(self._read_screen())
            if view is None:
                return None
            x = (view.x1 + view.x2) / 2.0
            record = self.controller.swipe(
                x, view.y1 + 0.8 * view.height, x, view.y1 + 0.2 * view.height,
                label="scroll down", rest_s=SCROLL_REST_S)
            self._sleep(self._settle_s)
            self._cycle.read_again()        # the list shows other buttons now
            return record

    def save(self, out):
        """Write `<out>_timeline.json` and `<out>_trace.json`."""
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        save_run(self.controller.timeline, str(out), self.package)


def on_phone(package, serial=None, profile="default", seed=2026, strength="exaggerated",
             run_id="app-e2e", bridge=None, **session):
    """A session on the attached phone. The app has to be open already."""
    with _phone_needed():
        bridge = bridge or ADBBridge(device_id=serial)
        disturbed = warn_if_disturbed(bridge.device)
        scale = screen_scale(bridge.device)
        if scale is None:
            raise ConnectionError("the phone did not say how dense its screen is")
        measured = BASELINES / f"{package}.json"
        baseline = str(measured) if measured.exists() else None
        probe = frame_probe(bridge.device, package, baseline)

        def return_to_app():
            bridge.launch_package(package)
            wait_until_usable(bridge, package)

        if foreground_package(bridge.device) != package:
            return_to_app()
        cycle = PageCycle(
            lambda: foreground_activity(bridge.device),
            lambda: leave_alone(tappable_targets(
                parse_hierarchy(bridge.dump_ui_hierarchy())))[0],
            return_to_app, package)
        controller = _controller(profile, seed, strength, scale, probe, AdbDispatcher(bridge),
                                 run_id, probe_conditions(probe, baseline))
    return AppSession(controller, cycle, package, bridge.dump_ui_hierarchy,
                      disturbed=disturbed, press_back=bridge.press_back, **session)


def practice(buttons, package="", profile="default", seed=2026, strength="exaggerated",
             **session):
    """The same steps without a phone. buttons: (name, x, y, width, height), made up."""
    targets = [UiElement(n, x, y, w, h, n, "", True) for n, x, y, w, h in buttons]
    page = f"{package}/practice"
    return AppSession(
        _controller(profile, seed, strength, 16.0, _NoApp(), _SendNothing(),
                    "app-practice", {"practice": "no phone; no gesture was sent"}),
        PageCycle(lambda: page, lambda: list(targets), lambda: None, package),
        package, **session)


def _controller(profile, seed, strength, scale, probe, dispatch, run_id, conditions):
    simulator, cognitive = build_engine(profile, seed=seed, px_per_mm=scale, strength=strength)
    return AdaptiveFeedbackController(
        simulator=simulator, cognitive=cognitive, probe=probe, dispatch=dispatch,
        run_id=run_id, persona_id=profile,
        conditions={**engine_conditions(profile, strength, seed, simulator), **conditions})


class _NoApp:
    """A probe with nothing to look at. None is no evidence, not a good sign."""
    last_signal = "no phone"

    def read_signature(self):
        return None

    def observe(self, before=None):
        return SimpleNamespace(ui_delay_ms=None, changed=False, contended=False, response_s=None)

    def provocation(self, observation):
        return None


class _SendNothing:
    def __call__(self, x, y, pre_delay=0.0):
        pass
