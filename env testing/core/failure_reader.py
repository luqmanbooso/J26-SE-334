"""Reads an app's real failures (Java crashes, native crashes, ANRs) from logcat.

One parser for every C1 consumer: the RQ3 experiment, the stress-scenario endpoint and the desktop
findings export. A failure carries the time logcat recorded, converted to the host clock that the
perturbation event log uses, so attribution sees when it really happened.
"""
import re
import time
from typing import Any, Dict, List, Optional

_FATAL_RE = re.compile(r"^\s*(\d+\.\d+)\s+\d+\s+\d+\s+E AndroidRuntime:\s?(.*)$")
_TOMB_RE = re.compile(r"^\s*(\d+\.\d+)\s+\d+\s+\d+\s+F DEBUG\s*:\s?(.*)$")
_ANR_RE = re.compile(r"^\s*(\d+\.\d+)\s+\d+\s+\d+\s+E ActivityManager:\s+ANR in (\S+)")

CRASH_CMD = "logcat -d -b crash -v epoch"
ANR_CMD = "logcat -d -b main,system -v epoch -s ActivityManager:E"


def parse_failures(crash_log: str, main_log: str, pkg: str, clock_offset_ms: int = 0) -> List[Dict[str, Any]]:
    """Failures of `pkg` in `logcat -v epoch` output. clock_offset_ms = host clock - device clock."""
    out: List[Dict[str, Any]] = []
    block: Optional[Dict[str, Any]] = None
    root = ".".join(pkg.split(".")[:2])

    def add(kind: str, exception: str, message: str, frame: str, t_s: float, signature: str) -> None:
        out.append({"kind": kind, "exception": exception, "message": message, "frame": frame,
                    "epoch_ms": int(t_s * 1000) + clock_offset_ms, "signature": signature})

    def close() -> None:
        if block and block["pkg"] == pkg:
            frame = next((f for f in block["frames"] if root in f), block["frames"][0] if block["frames"] else "")
            exc = block["exc"] or "UnknownException"
            name = exc.split(":")[0].strip()
            add("CRASH", name, exc, frame, block["t"], f"{name} @ {frame}")

    for line in crash_log.splitlines():
        m = _FATAL_RE.match(line)
        if not m:
            t = _TOMB_RE.match(line)
            if t and f">>> {pkg} <<<" in t.group(2):
                add("NATIVE_CRASH", "NativeCrash", t.group(2), "", float(t.group(1)), f"NativeCrash @ {pkg}")
            continue
        t_s, msg = float(m.group(1)), m.group(2)
        if msg.startswith("FATAL EXCEPTION"):
            close()
            block = {"t": t_s, "pkg": None, "exc": None, "frames": []}
        elif block is not None:
            if msg.startswith("Process:"):
                block["pkg"] = msg.split("Process:")[1].split(",")[0].strip()
            elif msg.strip().startswith("at "):
                block["frames"].append(msg.strip()[3:])
            elif block["exc"] is None and msg.strip() and not msg.startswith("Caused by"):
                block["exc"] = msg.strip()
    close()
    for line in main_log.splitlines():
        m = _ANR_RE.match(line)
        if m and m.group(2).split(":")[0] == pkg:
            add("ANR", "ANR", line.strip(), "", float(m.group(1)), f"ANR @ {pkg}")
    return out


def device_clock_offset_ms(adb: Any) -> int:
    """Host clock minus device clock, to the nearest half round trip; 0 if the device cannot be read."""
    before = time.time()
    raw = adb.run_shell("date +%s.%N")
    after = time.time()
    try:
        return int(((before + after) / 2.0 - float(raw.strip())) * 1000.0)
    except ValueError:
        return 0


def read_app_failures(adb: Any, pkg: str, since_epoch_ms: Optional[int] = None) -> List[Dict[str, Any]]:
    """Failures of `pkg` now in the device's log buffers; since_epoch_ms (host clock) drops older ones."""
    if adb.is_simulated:
        return []
    offset = device_clock_offset_ms(adb)
    found = parse_failures(adb.run_shell(CRASH_CMD), adb.run_shell(ANR_CMD), pkg, offset)
    return [f for f in found if since_epoch_ms is None or f["epoch_ms"] >= since_epoch_ms]


def to_attribution_input(failures: List[Dict[str, Any]], pkg: str) -> List[Dict[str, Any]]:
    """Maps parsed failures to the records EnvironmentAttributionEngine.correlate() takes."""
    return [{
        "id": f"{pkg}#{i}",
        "type": f["exception"].split(".")[-1].upper() if f["kind"] == "CRASH" else f["kind"],
        "description": f["message"], "component": pkg, "epoch_ms": f["epoch_ms"],
    } for i, f in enumerate(failures)]
