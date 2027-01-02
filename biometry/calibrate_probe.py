"""Measure what a healthy app looks like, so only worse than that is stressful.

Taps the controls of one screen with no perturbation running and writes the
app's own floors (response time, slowest frame, late frames) to a file the
runners take with --baseline. Run it once per app and phone, on a screen whose
controls visibly react, before any perturbed run:

    python calibrate_probe.py --package com.example.app
    python run_live_adaptive.py --package com.example.app \\
        --baseline results/baselines/com.example.app.json

A crash or ANR during calibration aborts it: that app is not healthy.
"""
import argparse
import time
from pathlib import Path

from bridge.adb_bridge import ADBBridge
from bridge.checked_device import PhoneGone
from bridge.device import (AdbDispatcher, foreground_activity, foreground_package,
                           wait_until_usable, warn_if_disturbed)
from bridge.frame_probe import FrameProbe, HealthBaseline
from bridge.fault_monitor import FaultMonitor
from bridge.hierarchy import parse_hierarchy, tappable_targets
from engine.caution import leave_alone
from models.cognitive import CognitiveStateModel


def measure(probe, tap, targets, recover, taps, clock=time.monotonic, report=print):
    """Tap `targets` in turn, dead centre, and return what the probe saw.

    recover: called after each tap to bring the starting screen back.
    """
    observations = []
    for i in range(taps):
        target = targets[i % len(targets)]
        probe.read_signature()
        started = clock()
        tap(target["x"], target["y"])
        probe.note_action(landed=True, input_s=clock() - started)
        seen = probe.observe()
        if seen.faults:
            raise RuntimeError(f"the app is not healthy: {seen.faults[-1].kind} "
                               f"({seen.faults[-1].detail})")
        observations.append(seen)
        report(f"  {i + 1:>3}/{taps} frames={seen.frames:<4} "
               f"response={seen.response_s:.2f}s worst={seen.worst_frame_ms:.0f}ms "
               f"late={seen.jank_pct:.0%}")
        recover()
    return observations


def too_slow_to_judge(baseline):
    """True if this app is so slow when healthy that a 2 s delay would not
    reliably register as one (FR8 needs it to)."""
    probe = FrameProbe(None, "", baseline=baseline)
    return probe.response_provocation(2.0) < CognitiveStateModel.PROVOKING


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--package", default=None, help="app under test (default: foreground)")
    ap.add_argument("--device", default=None, help="adb device serial")
    ap.add_argument("--taps", type=int, default=30)
    ap.add_argument("--out", default=None,
                    help="default: results/baselines/<package>.json")
    args = ap.parse_args()

    bridge = ADBBridge(device_id=args.device)
    warn_if_disturbed(bridge.device)
    device = bridge.device
    package = args.package or foreground_package(device)
    if not package:
        raise SystemExit("could not determine the foreground package; pass --package")
    if args.package:
        bridge.launch_package(package)
        wait_until_usable(bridge, package)
        time.sleep(1.0)
    home = foreground_activity(device)
    targets = [t.as_target() for t in leave_alone(
        tappable_targets(parse_hierarchy(bridge.dump_ui_hierarchy())))[0]]
    if not targets:
        raise SystemExit("no tappable elements on the current screen")

    def recover():
        """Go back if the tap left the starting screen."""
        if foreground_activity(device) == home:
            return
        bridge.press_back()
        time.sleep(1.0)
        if foreground_activity(device) != home:
            bridge.launch_package(package)
            wait_until_usable(bridge, package)
            time.sleep(1.0)

    print(f"[calibrate] {package}: {args.taps} taps over {len(targets)} controls")
    probe = FrameProbe(device, package, faults=FaultMonitor(device, package))
    observations = measure(probe, AdbDispatcher(bridge), targets, recover, args.taps)
    try:
        baseline = HealthBaseline.from_observations(observations)
    except ValueError as exc:
        raise SystemExit(f"[calibrate] {exc}") from None

    out = Path(args.out or f"results/baselines/{package}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    baseline.write_json(
        out, package=package, taps=len(observations),
        rendered=sum(o.frames > 0 for o in observations),
        device_model=device.shell("getprop", "ro.product.model").strip(),
        measured_utc=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    print(f"[calibrate] {baseline}\n[calibrate] saved to {out}")
    if too_slow_to_judge(baseline):
        print(f"[calibrate] WARNING: this app needs {baseline.response_s:.1f}s to react "
              "even when healthy, so a 2 s delay may go unnoticed. Close other apps, "
              "use a faster phone or pick another screen, then calibrate again.")


if __name__ == "__main__":
    try:
        main()
    except PhoneGone as gone:
        raise SystemExit(f"[calibrate] the phone was disconnected ({gone}); check the cable") from None
