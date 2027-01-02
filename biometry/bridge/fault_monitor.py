"""Did the app under test crash or stop responding?

Android writes both to its event log as they happen: `am_crash` when a process
dies on an unhandled exception and `am_anr` when an app has not handled an
input event within the platform's 5 s limit. Reading that log is cheap, needs
no root, and gives the platform's own verdict, so the engine never has to
infer a crash from an empty screen.

    am_crash: [pid,user,package,flags,exception,message,file,line,...]
    am_anr:   [user,pid,package,flags,reason]
"""
import re
from dataclasses import dataclass

CRASH = "crash"
ANR = "anr"

_EVENT = re.compile(r"^\s*(\d+\.\d+)\s.*?\b(am_crash|am_anr)\s*:\s*\[(.*)\]\s*$")


@dataclass(frozen=True)
class Fault:
    kind: str        # CRASH | ANR
    process: str
    detail: str      # exception class, or the ANR reason
    epoch_s: float   # device clock


def parse_events(text):
    """Every crash and ANR in an `-v epoch` dump of the event log, in order."""
    faults = []
    for line in (text or "").splitlines():
        match = _EVENT.match(line)
        if not match:
            continue
        stamp, tag, body = match.groups()
        parts = [p.strip() for p in body.split(",")]
        if len(parts) < 5:
            continue
        # The ANR reason is free text and may hold commas; an exception class cannot.
        detail = parts[4] if tag == "am_crash" else ",".join(parts[4:]).strip()
        faults.append(Fault(CRASH if tag == "am_crash" else ANR,
                            parts[2], detail, float(stamp)))
    return faults


class FaultMonitor:
    """Reports each new fault of one package exactly once."""

    def __init__(self, device, package):
        self.device = device
        self.package = package
        self._since = None      # device-clock time already accounted for
        self._reported = set()  # faults already returned

    @property
    def started(self):
        return self._since is not None

    def start(self):
        """Ignore everything logged before now. Implied by the first `poll`."""
        now = (self.device.shell("date", "+%s") or "").strip()
        self._since = float(now) if re.fullmatch(r"\d+", now) else 0.0

    def poll(self):
        """Faults of this package since the last call, oldest first."""
        if self._since is None:
            self.start()
            return []
        text = self.device.shell("logcat", "-b", "events", "-v", "epoch", "-d",
                                 "-T", f"{self._since:.3f}")
        fresh = [f for f in parse_events(text)
                 if self._owns(f.process) and f.epoch_s >= self._since
                 and f not in self._reported]
        self._reported.update(fresh)
        if fresh:
            self._since = max(f.epoch_s for f in fresh)
        return fresh

    def _owns(self, process):
        """An app may run extra processes named `package:something`."""
        return process == self.package or process.startswith(self.package + ":")
