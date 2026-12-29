"""EXP-02 — coupling ablation, on a device under C1's stressors.

Three arms of the same engine, identical seed, identical starting screen:

    noise-only      stress pinned at 0.00 — distortion floor, no coupling
    static-stress   stress pinned at 0.45 — coupled, but blind to the app
    full-adaptive   the Markov chain driven by the frame probe

If full-adaptive looks like noise-only on a misbehaving app, the coupling
pillar of CLAIM-01 is refuted; this harness exists to make that answer cheap
to obtain and honest to report either way.

Every arm is repeated (--runs, five by default). One repetition is a block: all
arms once, with the same seed, in an order drawn anew for each block, so that a
phone getting warmer or a network getting worse does not always hit the same arm.
Each arm starts the app cold, and if a tap leads to another page the app is
brought back and its controls are read again.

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
import time
from dataclasses import asdict
from pathlib import Path

from bridge.adb_bridge import ADBBridge
from bridge.device import (AdbDispatcher, foreground_activity, foreground_package,
                           frame_probe, probe_conditions, wait_until_usable)
from bridge.hierarchy import parse_hierarchy, tappable_targets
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


def schedule(arms, runs, seed):
    """[(run, seed, arm)]: every arm once per run, each run in its own order."""
    order = random.Random(f"exp02-order-{seed}")
    plan = []
    for run in range(1, runs + 1):
        block = list(arms)
        order.shuffle(block)
        plan += [(run, seed + run - 1, arm) for arm in block]
    return plan


def _targets(bridge, name):
    targets = tappable_targets(parse_hierarchy(bridge.dump_ui_hierarchy()))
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
    targets, returns = _targets(bridge, name), 0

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

    started = time.time()
    started_epoch_ms = int(started * 1000)
    for i in range(args.actions):
        if not args.no_relaunch and foreground_activity(bridge.device) != page:
            _start(bridge, package, args)          # a tap led away from the page
            targets, returns = _targets(bridge, name), returns + 1
        target = targets[i % len(targets)]
        record = controller.act(target.as_target())
        ui = record.signal if record.ui_delay_ms is None else f"{record.ui_delay_ms:6.1f}ms"
        print(f"[{run} {name:>13}] {i:3d} {record.cognitive_state:<10} "
              f"s={record.stress_s:.2f} ui={ui} "
              f"{'hit ' if record.hit_flag else 'MISS'} {target.element_id[:20]}")
    elapsed = time.time() - started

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
    ap.add_argument("--runs", type=int, default=5,
                    help="how often to repeat every arm; the analysis compares runs, "
                         "so one run per arm cannot show a difference (default 5)")
    ap.add_argument("--no-relaunch", action="store_true",
                    help="keep the app as it is between arms instead of starting it cold")
    ap.add_argument("--settle", type=float, default=5.0,
                    help="seconds to let the app settle after each start")
    args = ap.parse_args()

    bridge = ADBBridge(device_id=args.device)
    px_per_mm = args.px_per_mm or read_px_per_mm(bridge)
    package = args.package or app_in_front(bridge)

    out_dir = Path("results/exp-02") / args.session
    if out_dir.exists() and any(out_dir.iterdir()):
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
        "profile": args.profile,
        "strength": args.strength,
        "stressor": args.stressor,
        "arms": [],
    }
    names = [a.strip() for a in args.arms.split(",") if a.strip()]
    for name in names:
        if name not in ARMS:
            raise SystemExit(f"unknown arm {name!r}; choose from {', '.join(ARMS)}")
    plan = schedule(names, args.runs, args.seed)
    print("[exp02] order: " + ", ".join(f"{r}:{n}" for r, _, n in plan))

    def save():
        with open(out_dir / "manifest.json", "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, indent=2)

    for run, seed, name in plan:
        manifest["arms"].append(run_arm(name, ARMS[name], run, seed, args, bridge,
                                        package, px_per_mm, out_dir))
        save()                       # a session cut short keeps what it has
    manifest["finished_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    save()
    print(f"[exp02] session {args.session} complete -> {out_dir}/manifest.json")
    print("[exp02] reminder: copy C1's perturbation_event_log.json into the "
          "session folder for failure attribution.")


if __name__ == "__main__":
    main()
