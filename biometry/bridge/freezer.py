"""Pause the app under test on purpose, to show or check the adaptive loop.

The loop only does something visible when the app misbehaves, and a healthy app
does not misbehave on request. This stops the app's process just after C2 has
opened its measuring window and wakes it a chosen time after the touch, so the
app really is unresponsive for that long and C2 measures it like any other hang.
Nothing in the engine or the probe knows about it.

It is a demonstration and a check, not an experiment: C1's stressors are the
ones EXP-02 needs. The run's conditions say so.

Only debug builds can be paused, because it is done as the app's own user
(`run-as`), which needs no root. Android calls an app "not responding" after 5
seconds, so a pause has to stay well below that.
"""
import subprocess

from bridge.checked_device import PhoneGone

LONGEST_S = 4.0


def parse_actions(text):
    """"3-7" or "3,5,9" -> the action numbers, as the runner prints them."""
    actions = set()
    for part in text.split(","):
        first, _, last = part.strip().partition("-")
        actions.update(range(int(first), int(last or first) + 1))
    return actions


class AppFreezer:
    def __init__(self, device, package, actions, hold_s=2.6, start=subprocess.Popen):
        if not 0 < hold_s <= LONGEST_S:
            raise ValueError(f"a pause must last more than 0 and at most {LONGEST_S:g} s")
        self.device = device
        self.package = package
        self.actions = set(actions)
        self.hold_s = hold_s
        self.start = start          # starts a command without waiting for it
        self.action = -1
        self._asleep = None         # process id, until its waking is arranged

    def conditions(self):
        return {"paused_on_purpose": {"actions": sorted(self.actions), "hold_s": self.hold_s}}

    def check(self):
        """Fail before the run rather than in the middle of it."""
        out = self.device.shell("run-as", self.package, "id") or ""
        if "uid=" not in out:
            raise SystemExit(f"cannot pause {self.package}: it is not a debug build")

    def _signal(self, name, pid):
        return ("run-as", self.package, "kill", f"-{name}", pid)

    def watch(self, probe):
        """Pause the app as soon as `probe` has opened its window for an action."""
        opened = probe.read_signature

        def read_signature():
            before = opened()
            self.action += 1
            if self.action in self.actions:
                pid = (self.device.shell("pidof", self.package) or "").split()
                if pid:
                    self.device.shell(*self._signal("STOP", pid[0]))
                    self._asleep = pid[0]
            return before

        probe.read_signature = read_signature
        return probe

    def wake_after(self, seconds):
        """Arrange the waking once, however many taps the action has."""
        if self._asleep is None:
            return
        pid, self._asleep = self._asleep, None
        self.start([self.device.adb, "-s", self.device.serial, "shell",
                    f"sleep {seconds:.2f}; " + " ".join(self._signal("CONT", pid))],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def wrap(self, dispatch):
        return _WakingDispatcher(dispatch, self)

    def release(self):
        """Never leave the app asleep, whatever ended the run."""
        try:
            for pid in (self.device.shell("pidof", self.package) or "").split():
                self.device.shell(*self._signal("CONT", pid))
        except PhoneGone:
            print(f"[freezer] the phone is gone: close {self.package} by hand if it hangs")


class _WakingDispatcher:
    """Sends touches through `dispatch`, and wakes the app `hold_s` after the first."""

    def __init__(self, dispatch, freezer):
        self.dispatch = dispatch
        self.freezer = freezer
        self.holds = getattr(dispatch, "holds", False)

    def __call__(self, x, y, pre_delay=0.0, touch_s=None):
        self.freezer.wake_after(pre_delay + (touch_s or 0.0) + self.freezer.hold_s)
        return self.dispatch(x, y, pre_delay, touch_s)

    def swipe(self, path, duration_s, pre_delay=0.0):
        self.freezer.wake_after(pre_delay + duration_s + self.freezer.hold_s)
        return self.dispatch.swipe(path, duration_s, pre_delay)
