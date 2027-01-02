"""A phone running one app, in virtual time.

Answers the three commands the probe uses, at the cost measured on the
SM-A226B, and reacts to a tap the way the scenario says: how long the app's
main thread is blocked, then how long it draws and how well.
"""
from dataclasses import dataclass

READ_S = 0.058      # dumpsys gfxinfo, measured on the phone
ALIVE_S = 0.10      # dumpsys activity when the app is idle
INPUT_S = 0.12      # input tap when the app is idle


@dataclass(frozen=True)
class Reaction:
    blocked_s: float = 0.0      # main thread busy before anything is drawn
    draws_s: float = 0.30       # how long it then draws; 0 = nothing to show
    jank: float = 0.05          # share of late frames
    worst_ms: float = 30.0      # slowest frame
    waits_for_input: bool = False   # blocks while still handling the tap
    stops_process: bool = False     # every thread is stopped, not just the main one


HEALTHY = Reaction()
NOTHING_THERE = Reaction(draws_s=0.0)
ENDLESS = 1e9


class FakePhone:
    def __init__(self, reaction=HEALTHY):
        self.now = 0.0
        self.reaction = reaction
        self._free_at = 0.0         # when the main thread is next free
        self._draw = (0.0, 0.0)     # interval in which frames appear
        self._read_from = 0.0       # start of the current counter window
        self.taps = []

    # --- time ---
    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    # --- the engine's dispatcher ---
    def tap(self, x, y, pre_delay=0.0):
        self.now += pre_delay
        self.taps.append((x, y))
        self.now = max(self.now + INPUT_S, self._free_at)
        r = self.reaction
        self._free_at = self.now + r.blocked_s
        self._draw = (self._free_at, self._free_at + r.draws_s)
        self._quality = r
        if r.waits_for_input:
            self.now = self._free_at

    # --- adb shell ---
    def shell(self, *args):
        if args[:2] == ("dumpsys", "gfxinfo"):
            if self.reaction.stops_process:
                self.now = max(self.now, self._free_at)
            self.now += READ_S
            return self._counters()
        if args[:2] == ("dumpsys", "activity"):
            self.now = max(self.now, self._free_at) + ALIVE_S
            return "TASK"
        raise AssertionError(f"unexpected command {args}")

    def _counters(self):
        start, end = max(self._read_from, self._draw[0]), min(self.now, self._draw[1])
        self._read_from = self.now
        frames = int(max(0.0, end - start) * 60)
        if frames == 0:
            return counters(0, 0, 4950, 4950)
        r = self._quality
        return counters(frames, round(frames * r.jank), min(r.worst_ms, 20), r.worst_ms)


def counters(frames, janky, p95, p99):
    pct = 100.0 * janky / frames if frames else 0.0
    return (f"Total frames rendered: {frames}\nJanky frames: {janky} ({pct:.2f}%)\n"
            f"50th percentile: 9ms\n90th percentile: 12ms\n"
            f"95th percentile: {p95:.0f}ms\n99th percentile: {p99:.0f}ms\n"
            f"Number High input latency: 0\n")
