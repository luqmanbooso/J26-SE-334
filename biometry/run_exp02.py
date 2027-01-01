"""EXP-02 — coupling ablation, on a device under C1's stressors.

Three arms of the same engine, identical seed, identical starting screen:

    noise-only      stress pinned at 0.00 — distortion floor, no coupling
    static-stress   stress pinned at 0.45 — coupled, but blind to the app
    full-adaptive   the Markov chain driven by the frame probe

If full-adaptive looks like noise-only on a misbehaving app, the coupling
pillar of CLAIM-01 is refuted; this harness exists to make that answer cheap
to obtain and honest to report either way.

Every arm is repeated (--runs, eight by default). One repetition is a block: all
arms once, with the same seed, in an order drawn anew for each block, so that a
phone getting warmer or a network getting worse does not always hit the same arm.
Each arm starts the app cold, and if a tap leads to another page the app is
brought back and its controls are read again.

If the phone is disconnected during an arm, that arm is thrown away and done
again once the phone is back; the manifest lists every such interruption. If it
stays away the session stops, and --resume goes on with the arms still missing.

--pause-every 2 stops after every second run and waits for Enter: time to let the
phone cool and to start C1's fault again before its one-hour limit switches it off.
The battery temperature before and after each arm goes in the manifest.

Run it while C1's perturbation engine is stressing the app under test:

    ../.venv/bin/python run_exp02.py --actions 60 --seed 2026 \\
        --stressor "C1 cpu+latency preset B" --session pilot-1

Each arm writes its timeline JSON and figure into results/exp-02/<session>/,
plus one manifest.json recording device, package, density, stressor label,
arm order and timing — so the analysis can state its own provenance.
"""
import argparse
import json
import random
import re
import subprocess
import time
from dataclasses import asdict
from pathlib import Path

from bridge.adb_bridge import ADBBridge
from bridge.checked_device import PhoneGone
from bridge.device import (AdbDispatcher, foreground_activity, foreground_package,
                           frame_probe, probe_conditions, wait_until_usable,
                           warn_if_disturbed)
from bridge.hierarchy import parse_hierarchy, tappable_targets
from engine.caution import leave_alone
from engine.controller import AdaptiveFeedbackController
from engine.visualise import plot_timeline
from models.cognitive import StaticStress
from models.profiles import STRENGTHS, build_engine, get_profile, persona_argument

ARMS = {
    # name -> fixed stress level, or None for the adaptive chain
    "noise-only": 0.0,
    "static-stress": 0.45,
    "full-adaptive": None,
}


def split_names(text):
    return [part.strip() for part in text.split(",") if part.strip()]


def read_px_per_mm(bridge):
    out = bridge.device.shell("wm", "density")
    dpi = next((float(tok) for tok in out.replace(":", " ").split()
                if tok.replace(".", "", 1).isdigit()), None)
    if dpi is None:
        raise SystemExit("could not read device density; pass --px-per-mm")
    return dpi / 25.4


def app_in_front(bridge):
    package = foreground_package(bridge.device)
    if package is None:
        raise SystemExit("could not determine the foreground package; pass --package")
    return package


def device_name(bridge):
    """Model and Android version. Not the serial number: results are published."""
    def prop(name):
        return (bridge.device.shell("getprop", name) or "").strip() or "unknown"
    return f"{prop('ro.product.model')}, Android {prop('ro.build.version.release')}"


def battery_celsius(bridge):
    """Battery temperature, or None if the phone does not say. Android has no open
    reading of the processor's, and this one rises with it."""
    found = re.search(r"^\s*temperature:\s*(-?\d+)",
                      bridge.device.shell("dumpsys", "battery") or "", re.M)
    return int(found.group(1)) / 10 if found else None


def code_version():
    """The commit this runs from; "+changes" if a Python file differs from it."""
    def git(*args):
        return subprocess.run(["git", *args], cwd=Path(__file__).resolve().parent,
                              capture_output=True, text=True)
    try:
        commit = git("rev-parse", "--short=10", "HEAD")
        if commit.returncode:
            return "unknown"
        changed = git("status", "--porcelain", "--", "*.py").stdout.strip()
    except OSError:
        return "unknown"
    return commit.stdout.strip() + ("+changes" if changed else "")


def schedule(arms, runs, seed):
    """[(run, seed, arm)]: every arm once per run, each run in its own order."""
    order = random.Random(f"exp02-order-{seed}")
    plan = []
    for run in range(1, runs + 1):
        block = list(arms)
        order.shuffle(block)
        plan += [(run, seed + run - 1, arm) for arm in block]
    return plan


# With five runs per arm even arms fully apart give p = 0.095 after correction
# for the twelve tests made; with eight, 0.002. See analyze_exp02.py.
DEFAULT_RUNS = 8
PHONE_WAIT_S = 120.0
MAX_TRIES = 3
# What must be the same for a session to be continued.
SAME = ("device", "package", "px_per_mm", "seed", "runs", "actions", "profile",
        "strength", "stressor", "arm_names", "relaunch", "settle_s", "baseline",
        "excluded_targets", "code_version")


def resumed(now, before):
    """The manifest of a session cut short, if this call has the same settings."""
    if "finished_utc" in before:
        raise SystemExit("this session is complete; there is nothing to resume")
    other = [k for k in SAME if now[k] != before.get(k)]
    if other:
        raise SystemExit("cannot resume with other settings: " + ", ".join(
            f"{k} was {before.get(k)!r}, now {now[k]!r}" for k in other))
    return before


def run_plan(plan, manifest, one_arm, wait_until_back, save, between_runs=None):
    """Do every arm of the plan that the manifest does not hold yet.

    between_runs: called with the number of runs finished, before the next begins.
    """
    done = {(a["run"], a["arm"]) for a in manifest["arms"]}
    last = None
    for run, seed, name in plan:
        if (run, name) in done:
            continue
        if between_runs and last not in (None, run):
            between_runs(last)
        last = run
        for attempt in range(1, MAX_TRIES + 1):
            try:
                manifest["arms"].append(one_arm(run, seed, name))
                save()                   # a session cut short keeps what it has
                break
            except PhoneGone as gone:
                manifest["interrupted"].append(
                    {"run": run, "arm": name,
                     "at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
                save()
                print(f"[exp02] the phone was disconnected ({gone}); "
                      f"run {run} {name} is thrown away and done again")
                if attempt == MAX_TRIES or not wait_until_back():
                    raise SystemExit("[exp02] stopped. Check the cable, then use the same "
                                     "command with --resume to go on.") from None


def pause_every(runs, bridge, ask=input):
    """A between_runs that waits for Enter after every `runs` runs."""
    def pause(finished):
        if finished % runs:
            return
        warm = battery_celsius(bridge)
        print(f"[exp02] pause after run {finished}. Battery: "
              + ("unknown" if warm is None else f"{warm:.1f} °C"))
        print("[exp02] if C1's tool is restarted, first save its log in the session folder "
              f"as perturbation_event_log_{finished}.json: it starts an empty one")
        try:
            ask("[exp02] let the phone cool, start C1's fault again, then press Enter: ")
        except EOFError:
            raise SystemExit("[exp02] nobody can press Enter here. Use the same command "
                             "with --resume in a terminal to go on.") from None
    return pause


def _targets(bridge, name, exclude=()):
    targets, _ = leave_alone(tappable_targets(parse_hierarchy(bridge.dump_ui_hierarchy())))
    targets = [t for t in targets if t.element_id not in exclude]
    if not targets:
        raise SystemExit(f"[{name}] no tappable elements on the current screen")
    return targets


def _start(bridge, package, args):
    if not args.no_relaunch:
        bridge.launch_package(package)
        wait_until_usable(bridge, package)
        time.sleep(args.settle)


def run_arm(name, level, run, seed, args, bridge, package, px_per_mm, out_dir):
    """One arm once: same seed, same profile, only the stress source differs."""
    simulator, cognitive = build_engine(args.profile, seed=seed,
                                        px_per_mm=px_per_mm, strength=args.strength)
    if level is not None:
        cognitive = StaticStress(level)

    _start(bridge, package, args)
    page = foreground_activity(bridge.device)
    exclude = split_names(args.exclude)
    targets, returns = _targets(bridge, name, exclude), 0

    probe = frame_probe(bridge.device, package, args.baseline)
    controller = AdaptiveFeedbackController(
        simulator=simulator,
        cognitive=cognitive,
        probe=probe,
        dispatch=AdbDispatcher(bridge),
        run_id=f"exp02-{name}-run{run}",
        persona_id=args.profile,
        conditions={"persona": asdict(get_profile(args.profile)), "strength": args.strength, "alpha": simulator.coupling.alpha,
                    **probe_conditions(probe, args.baseline)},
    )

    warm_before = battery_celsius(bridge)
    started = time.time()
    started_epoch_ms = int(started * 1000)
    for i in range(args.actions):
        if not args.no_relaunch and foreground_activity(bridge.device) != page:
            _start(bridge, package, args)          # a tap led away from the page
            targets, returns = _targets(bridge, name, exclude), returns + 1
        target = targets[i % len(targets)]
        record = controller.act(target.as_target())
        ui = record.signal if record.ui_delay_ms is None else f"{record.ui_delay_ms:6.1f}ms"
        print(f"[{run} {name:>13}] {i:3d} {record.cognitive_state:<10} "
              f"s={record.stress_s:.2f} ui={ui} "
              f"{'hit ' if record.hit_flag else 'MISS'} {target.element_id[:20]}")
    elapsed = time.time() - started
    warm_after = battery_celsius(bridge)

    stem = out_dir / (f"{name}_timeline" if args.runs == 1 else f"{name}_run{run}_timeline")
    controller.timeline.write_json(f"{stem}.json")
    try:
        plot_timeline(controller.timeline, targets[0].as_target(),
                      path=f"{stem}.png",
                      title=f"EXP-02 {name} — {args.stressor}")
    except Exception as exc:                      # a figure must never lose a run
        print(f"[{name}] figure skipped: {exc}")
    return {"arm": name, "run": run, "seed": seed, "fixed_stress": level,
            "actions": args.actions, "returns_to_page": returns,
            "targets_on_screen": len(targets), "elapsed_s": round(elapsed, 1),
            "started_epoch_ms": started_epoch_ms,
            "battery_c": [warm_before, warm_after],
            "timeline": f"{stem}.json"}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--actions", type=int, default=60)
    ap.add_argument("--seed", type=int, default=2026)
    ap.add_argument("--device", default=None)
    ap.add_argument("--package", default=None)
    ap.add_argument("--px-per-mm", type=float, default=None)
    ap.add_argument("--profile", default="default", type=persona_argument,
                    help="a persona from personas/, or the path of a persona YAML file")
    ap.add_argument("--baseline", default=None,
                    help="healthy floors for this app, from calibrate_probe.py")
    ap.add_argument("--strength", default="exaggerated", choices=sorted(STRENGTHS),
                    help="how hard stress bites: 'published' matches measured human "
                         "stress, 'exaggerated' stresses the app (default)")
    ap.add_argument("--stressor", required=True,
                    help="what C1 is doing to the app, verbatim — goes in the manifest")
    ap.add_argument("--session", required=True,
                    help="subfolder under results/exp-02/, e.g. pilot-1")
    ap.add_argument("--arms", default=",".join(ARMS),
                    help="comma list; default runs all three")
    ap.add_argument("--runs", type=int, default=DEFAULT_RUNS,
                    help="how often to repeat every arm; the analysis compares runs, "
                         "so one run per arm cannot show a difference (default 8)")
    ap.add_argument("--exclude", default="",
                    help="comma list of element ids never to tap, e.g. Call,Home")
    ap.add_argument("--pause-every", type=int, default=0, metavar="RUNS",
                    help="wait for Enter after this many runs (one run is all three "
                         "arms once); 0, the default, never waits")
    ap.add_argument("--resume", action="store_true",
                    help="go on with a session that was cut short, with the same settings")
    ap.add_argument("--no-relaunch", action="store_true",
                    help="keep the app as it is between arms instead of starting it cold")
    ap.add_argument("--settle", type=float, default=5.0,
                    help="seconds to let the app settle after each start")
    args = ap.parse_args()

    bridge = ADBBridge(device_id=args.device)
    warn_if_disturbed(bridge.device)
    px_per_mm = args.px_per_mm or read_px_per_mm(bridge)
    package = args.package or app_in_front(bridge)

    out_dir = Path("results/exp-02") / args.session
    if args.resume and not (out_dir / "manifest.json").exists():
        raise SystemExit(f"{out_dir} has no manifest.json, so there is nothing to resume")
    if not args.resume and out_dir.exists() and any(out_dir.iterdir()):
        raise SystemExit(f"{out_dir} already holds results — pick a new --session "
                         "rather than overwriting evidence")
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"[exp02] device {bridge.device_id} · {package} · "
          f"{px_per_mm:.2f} px/mm · stressor: {args.stressor}")

    manifest = {
        "experiment": "EXP-02 coupling ablation",
        "session": args.session,
        "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "device": device_name(bridge),
        "package": package,
        "px_per_mm": round(px_per_mm, 3),
        "seed": args.seed,
        "runs": args.runs,
        "actions": args.actions,
        "profile": args.profile,
        "strength": args.strength,
        "stressor": args.stressor,
        "arm_names": split_names(args.arms),
        "relaunch": not args.no_relaunch,
        "settle_s": args.settle,
        "excluded_targets": split_names(args.exclude),
        "code_version": code_version(),
        # The values, not the path: the file can be measured anew under one name.
        "baseline": (json.loads(Path(args.baseline).read_text(encoding="utf-8"))
                     if args.baseline else None),
        "arms": [],
        "interrupted": [],
    }
    names = manifest["arm_names"]
    for name in names:
        if name not in ARMS:
            raise SystemExit(f"unknown arm {name!r}; choose from {', '.join(ARMS)}")
    plan = schedule(names, args.runs, args.seed)
    print("[exp02] order: " + ", ".join(f"{r}:{n}" for r, _, n in plan))
    if args.resume:
        manifest = resumed(manifest, json.loads(
            (out_dir / "manifest.json").read_text(encoding="utf-8")))
        print(f"[exp02] resuming: {len(manifest['arms'])} of {len(plan)} arms are done")

    def save():
        with open(out_dir / "manifest.json", "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, indent=2)

    run_plan(plan, manifest,
             lambda run, seed, name: run_arm(name, ARMS[name], run, seed, args, bridge,
                                             package, px_per_mm, out_dir),
             lambda: bridge.device.wait_until_back(PHONE_WAIT_S), save,
             pause_every(args.pause_every, bridge) if args.pause_every > 0 else None)
    manifest["finished_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    save()
    print(f"[exp02] session {args.session} complete -> {out_dir}/manifest.json")
    print("[exp02] reminder: copy C1's perturbation_event_log.json into the session "
          "folder, next to any part saved in a pause, for failure attribution.")


if __name__ == "__main__":
    try:
        main()
    except PhoneGone as gone:
        raise SystemExit(f"[exp02] the phone was disconnected ({gone}); check the cable") from None
