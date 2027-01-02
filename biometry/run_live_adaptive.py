"""Run the adaptive loop against a real app on an attached device.

Everything here is the same engine the offline demonstration runs; only the two
adapters differ — touches go out over ADB and the screen signature is read from
the device instead of a stub.

    python run_live_adaptive.py --package com.google.android.dialer --actions 60

By default the run *explores*: it taps every reachable target, follows
navigations into new screens, and uses Android Back to climb out, exhausting
the app recursively. `--sequential` is quicker and draws no map: it taps the
buttons of the page in front in turn and moves on when a tap opens another page.
"""
import argparse
import atexit
import json
import time

from bridge.adb_bridge import ADBBridge
from bridge.checked_device import PhoneGone
from bridge.freezer import AppFreezer, parse_actions
from bridge.oracle_client import OracleNotifier, faults_from_c1, new_session_id
from bridge.device import (AdbDispatcher, foreground_activity, foreground_package,
                           frame_probe, probe_conditions, screen_scale, wait_until_usable,
                           warn_if_disturbed)
from bridge.hierarchy import (frame_signature, full_signature, parse_hierarchy,
                              structural_signature, tappable_targets)
from engine.caution import leave_alone
from engine.controller import AdaptiveFeedbackController
from engine.cycle import PageCycle
from engine.store import SHARED_STORE, save_run
from engine.explorer import AppExplorer
from engine.fingerprint import ahash
from engine.visualise import plot_timeline
from models.cognitive import StaticStress
from models.profiles import (STRENGTHS, build_engine, careful_engine, engine_conditions,
                             get_profile, persona_argument)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--actions", type=int, default=None,
                    help="number of taps; omit for unlimited — explore until the "
                         "whole reachable app is exhausted (default)")
    ap.add_argument("--seed", type=int, default=2026)
    ap.add_argument("--device", default=None, help="adb device serial")
    ap.add_argument("--static", action="store_true",
                    help="use a fixed stress level — the ablation's control arm")
    ap.add_argument("--stress", type=float, default=0.05, help="level for --static")
    ap.add_argument("--px-per-mm", type=float, default=None,
                    help="device scale; read from the device when omitted")
    ap.add_argument("--package", default=None,
                    help="app under test; read from the foreground window when omitted")
    ap.add_argument("--profile", default="default", type=persona_argument,
                    help="a persona from personas/, or the path of a persona YAML file")
    ap.add_argument("--baseline", default=None,
                    help="healthy floors for this app, from calibrate_probe.py")
    ap.add_argument("--strength", default="exaggerated", choices=sorted(STRENGTHS),
                    help="how hard stress bites: 'published' matches measured human "
                         "stress, 'exaggerated' stresses the app (default)")
    ap.add_argument("--accurate", action="store_true",
                    help="MAP MODE: tap calmly and accurately regardless of --profile/--stress "
                         "so taps land and the whole app is discovered. Use this when the run's "
                         "only job is to produce a plan for replay_live.py; the persona is then "
                         "chosen at replay, not here.")
    ap.add_argument("--oracle-url", default=None,
                    help="C3 oracle base URL (e.g. http://127.0.0.1:8003); "
                         "when set, every completed action triggers a capture "
                         "(IF-C2-to-C3)")
    ap.add_argument("--c1-url", default=None,
                    help="C1 server base URL (e.g. http://127.0.0.1:8001); with --oracle-url, "
                         "each trigger then names the perturbations in effect")
    ap.add_argument("--sequential", action="store_true",
                    help="quick mode without a map: tap the buttons of the page "
                         "in front in turn instead of exploring")
    ap.add_argument("--scroll-pages", type=int, default=5,
                    help="how far down a list to scroll, in heights of the list; 0 = never")
    ap.add_argument("--max-depth", type=int, default=None,
                    help="deepest screen to descend to; omit for unlimited (default)")
    ap.add_argument("--signature", choices=["auto", "structural", "frame", "full"],
                    default="auto",
                    help="screen identity for the cache: 'auto' tells screens "
                         "apart by layout and merges in-place chip/tab swaps "
                         "(default), 'structural' makes every content state its "
                         "own screen, 'frame' uses the control set, 'full' hashes "
                         "the whole dump")
    ap.add_argument("--no-launch", action="store_true",
                    help="do not bring --package to the foreground first; explore "
                         "whatever is already on screen")
    ap.add_argument("--reset", action="store_true",
                    help="`pm clear` the app before launching, so the run starts from a "
                         "fresh install state (logged out, onboarding shown). Use the same "
                         "flag on replay_live so the saved onboarding/login flow matches — "
                         "otherwise mapping the login *logs you in*, and a later replay that "
                         "cold-starts straight to home diverges from the plan at step 0.")
    ap.add_argument("--no-relaunch", action="store_true",
                    help="do not relaunch the app if Back leaves it; just stop")
    ap.add_argument("--allow-risky", action="store_true",
                    help="also press buttons that say they delete data or spend money "
                         "(reset, delete, pay, ...); without this they are left alone")
    ap.add_argument("--max-relaunches", type=int, default=5,
                    help="how many times the app may be relaunched to continue")
    ap.add_argument("--fill-forms", action="store_true",
                    help="type a placeholder into text fields on each screen "
                         "before tapping, so a login/sign-up whose submit only "
                         "needs non-empty boxes is passed instead of looping")
    ap.add_argument("--settle", type=float, default=None,
                    help="seconds to wait for the UI to settle after each tap/back "
                         "(default 0.4, or 0.6 under --fast)")
    ap.add_argument("--stable-tries", type=int, default=None,
                    help="max re-dumps to confirm a screen stopped changing; lower = "
                         "faster but a slow-rendering app may split a screen "
                         "(default 3, or 2 under --fast)")
    ap.add_argument("--stable-interval", type=float, default=None,
                    help="seconds between those stability re-dumps "
                         "(default 0.4, or 0.2 under --fast)")
    ap.add_argument("--dump-retries", type=int, default=3,
                    help="retries on a transient empty/failed dump before giving up")
    ap.add_argument("--fast", action="store_true",
                    help="speed preset for watching a run: settle 0.6, stable-tries 2, "
                         "stable-interval 0.2 (overridden by any explicit value)")
    ap.add_argument("--confirm-stay", dest="confirm_stay", action="store_true", default=True,
                    help="re-check an apparent no-op tap after a grace delay before trusting "
                         "it — rescues slow (async / Jetpack Compose) navigations that would "
                         "otherwise be dropped, making the app look exhausted after only a few "
                         "taps. On by default for fuller whole-app coverage.")
    ap.add_argument("--no-confirm-stay", dest="confirm_stay", action="store_false",
                    help="disable the confirm-stay re-check (faster; for snappy apps)")
    ap.add_argument("--stay-grace", type=float, default=None,
                    help="seconds to wait before re-checking an apparent no-op tap "
                         "(default: max(1.0, 2*settle); raise it for a very slow app)")
    ap.add_argument("--pause-app", default=None, metavar="ACTIONS", type=parse_actions,
                    help="pause the app on purpose around these actions (e.g. 3-7) to "
                         "demonstrate the loop; debug builds only, not for experiments")
    ap.add_argument("--pause-s", type=float, default=2.6,
                    help="how long the app stays paused after the touch (at most 4)")
    ap.add_argument("--out", default="results/live_run")
    ap.add_argument("--store", nargs="?", const=str(SHARED_STORE), default=None,
                    help="also save the run to the group's database (or the one named)")
    args = ap.parse_args()

    # Resolve speed knobs: explicit value wins, else the --fast preset, else normal.
    def _pick(value, fast_value, normal):
        return value if value is not None else (fast_value if args.fast else normal)
    args.settle = _pick(args.settle, 0.6, 0.4)
    args.stable_tries = _pick(args.stable_tries, 2, 3)
    args.stable_interval = _pick(args.stable_interval, 0.2, 0.4)

    bridge = ADBBridge(device_id=args.device)
    warn_if_disturbed(bridge.device)

    # The spatial model is calibrated in millimetres against published data, so
    # the pixel scale has to be this device's, not an assumed one. Android
    # reports density in dpi; 25.4 mm to the inch.
    px_per_mm = args.px_per_mm
    if px_per_mm is None:
        px_per_mm = screen_scale(bridge.device)
        if px_per_mm is None:
            raise SystemExit("could not read device density; pass --px-per-mm")
        print(f"[live] screen density {px_per_mm:.2f} px/mm")

    package = args.package or foreground_package(bridge.device)
    if not package:
        raise SystemExit("could not determine the foreground package; pass --package")
    print(f"[live] app under test: {package}")

    # The traversal reads whatever screen is in front, so a named package has to
    # be brought to the foreground first — otherwise the run explores the
    # launcher (or whatever happened to be open) instead of the app asked for.
    # An auto-detected run skips this: it means "explore what is already here".
    if args.reset and package:
        print(f"[live] reset: pm clear {package} (fresh state)")
        bridge.device.run("shell", "pm", "clear", package)
    # Cold-start when a package was named, or whenever --reset was used: a reset
    # pm-clears the app, so without a relaunch the foreground is the *launcher* and
    # the crawl would map the home screen. Only an explicit --no-launch (or a plain
    # auto-detected run with no reset) means "explore what is already open".
    if package and not args.no_launch and (args.package or args.reset):
        print(f"[live] launching {package} to the foreground (cold start)")
        bridge.launch_package(package)
        # Wait until the app under test is *itself* foreground AND has tappable
        # targets — not the launcher (foreground right after a pm clear, and it has
        # its own tappable icons) and not a bare splash with nothing to tap.
        wait_until_usable(bridge, package)
        landed = foreground_package(bridge.device)
        if landed and landed != package:
            print(f"[live] warning: foreground is {landed}, not {package} "
                  f"(launch may have failed or the device is locked)")

    simulator, source = build_engine(args.profile, seed=args.seed, px_per_mm=px_per_mm,
                                     strength=args.strength)
    if args.static:
        source = StaticStress(args.stress)
    if args.accurate:
        # A replay taps the centre of each mapped button, so the map has to
        # record what the centre does. Even a calm hand lands beside it, and on a
        # button that spans two tabs that opened the other one. The persona is
        # applied later by replay_live.py, never baked into the map.
        simulator, source = careful_engine(args.seed, px_per_mm), StaticStress(0.0)
        print("[live] accurate map mode: persona ignored, one tap in the centre of each button")
    persona = get_profile("default" if args.accurate else args.profile)
    print(f"[live] behaviour profile: {args.profile}, stress strength: {args.strength}")

    notify = None
    if args.oracle_url:
        notify = OracleNotifier(args.oracle_url,
                                session_id=new_session_id(f"live-{args.profile}-{args.seed}"),
                                device_serial=bridge.device_id,
                                app_package=package,
                                faults_in_effect=faults_from_c1(args.c1_url) if args.c1_url else None)
        print(f"[live] triggering C3 oracle at {notify.url}")

    probe = frame_probe(bridge.device, package, args.baseline)
    dispatch, paused = AdbDispatcher(bridge), {}
    if args.pause_app:
        freezer = AppFreezer(bridge.device, package, args.pause_app, args.pause_s)
        freezer.check()
        atexit.register(freezer.release)     # also after Ctrl-C or a lost phone
        probe, dispatch, paused = freezer.watch(probe), freezer.wrap(dispatch), freezer.conditions()
        print(f"[live] DEMONSTRATION: the app is paused for {args.pause_s:g} s "
              f"at actions {sorted(args.pause_app)}")
    controller = AdaptiveFeedbackController(
        simulator=simulator,
        cognitive=source,
        probe=probe,
        dispatch=dispatch,
        notify=notify,
        land_taps=args.accurate,
        run_id=f"live-{'static' if args.static else 'adaptive'}",
        persona_id=args.profile,
        conditions={**engine_conditions(persona, args.strength, args.seed, simulator),
                    **probe_conditions(probe, args.baseline), **paused},
    )

    def _row(index, state, stress_s, ui_delay_ms, hit, label, signal, suffix=""):
        ui = f"{ui_delay_ms:>7.1f}ms" if ui_delay_ms is not None else f"{'-':>9}"
        ui = f"{ui} {signal:<7}"
        print(f"  {index:>3} {state:<11} s={stress_s:.2f} ui={ui} "
              f"{'hit' if hit or args.accurate else 'MISS'} {label:<30}{suffix}")

    if args.sequential:
        # Quick path without a map: tap the buttons of the page in front. The
        # ablation harness (run_exp02) does the same but goes back to its page.
        def read_targets():
            found = tappable_targets(parse_hierarchy(bridge.dump_ui_hierarchy()))
            return found if args.allow_risky else leave_alone(found)[0]

        def return_to_app():
            bridge.launch_package(package)
            wait_until_usable(bridge, package)

        cycle = PageCycle(lambda: foreground_activity(bridge.device),
                          read_targets, return_to_app, package)
        # There is no end to reach here, so this mode always has a count.
        seq_actions = args.actions if args.actions is not None else 60
        print(f"[live] sequential over the page in front ({seq_actions} taps)")
        ref_target = None
        for i in range(seq_actions):
            try:
                time.sleep(args.settle)     # a tap may only just be opening a page
                target = cycle.next()
                if target is None:
                    controller.timeline.conditions["stopped_early"] = "a page without buttons"
                    break
                ref_target = ref_target or target.as_target()
                record = controller.act(target.as_target())
            except PhoneGone as gone:
                controller.timeline.conditions["stopped_early"] = (
                    f"the phone was disconnected ({gone})")
                break
            _row(i, record.cognitive_state, record.stress_s, record.ui_delay_ms,
                 record.hit_flag, target.element_id[:30], record.signal)
        title = "Live adaptive run"
    else:
        base_signature = {"auto": structural_signature,
                          "structural": structural_signature,
                          "frame": frame_signature, "full": full_signature}[args.signature]
        merge_swaps = args.signature == "auto"

        def reporter(index, label, record, event, depth):
            _row(index, record.cognitive_state, record.stress_s, record.ui_delay_ms,
                 record.hit_flag, label, record.signal, suffix=f"  d{depth} {event}")

        explorer = AppExplorer(
            controller=controller,
            dump=bridge.dump_ui_hierarchy,
            press_back=bridge.press_back,
            base_signature=base_signature,
            merge_swaps=merge_swaps,
            current_package=lambda: foreground_package(bridge.device),
            app_package=package,
            relaunch=(None if args.no_relaunch
                      else (lambda: bridge.launch_package(package))),
            max_actions=args.actions,
            max_depth=args.max_depth,
            max_relaunches=args.max_relaunches,
            settle_s=args.settle,
            stable_tries=args.stable_tries,
            stable_interval=args.stable_interval,
            dump_retries=args.dump_retries,
            reporter=reporter,
            type_text=bridge.set_text,
            fill_forms=args.fill_forms,
            confirm_stay=args.confirm_stay,
            stay_grace_s=args.stay_grace,
            # Snapshot a cheap screen fingerprint per screen so the run also
            # emits a compiled plan that replay_live.py can walk fast later.
            fingerprint=lambda: ahash(bridge.device.screencap(as_pil=True)),
            # ...and the foreground activity per tap, so replay can verify the
            # screen by activity name (robust, pixel-free) rather than a screenshot.
            activity=lambda: foreground_activity(bridge.device),
            strategy=persona.exploration,
            max_scroll_pages=args.scroll_pages,
            allow_risky=args.allow_risky,
            seed=args.seed,
        )
        print("[live] exploring "
              f"(actions={'unlimited' if args.actions is None else args.actions}, "
              f"max-depth={'unlimited' if args.max_depth is None else args.max_depth}, "
              f"signature={args.signature}, "
              f"relaunch={'off' if args.no_relaunch else 'on'})")
        result = explorer.run()
        ref_target = result.first_target

        log_path = f"{args.out}_traversal.log"
        with open(log_path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(result.log_lines) + "\n")
        graph = result.to_dict()
        graph["app_package"] = package
        with open(f"{args.out}_traversal.json", "w", encoding="utf-8") as fh:
            json.dump(graph, fh, indent=2)

        # Compiled plan: the ordered device-action stream + a fingerprint per
        # screen, so `replay_live.py` can re-walk this traversal fast (no dumps)
        # as any persona. See [[ReplayEngine]].
        plan_doc = {
            "app_package": package,
            "px_per_mm": px_per_mm,
            "map": {"profile": args.profile, "seed": args.seed,
                    "signature": args.signature, "stop_reason": result.stop_reason,
                    "taps": result.actions - result.swipes, "swipes": result.swipes},
            "fingerprints": result.fingerprints,
            "steps": result.plan,
        }
        with open(f"{args.out}_plan.json", "w", encoding="utf-8") as fh:
            json.dump(plan_doc, fh, indent=2)
        print(f"wrote {args.out}_plan.json "
              f"({len(result.plan)} actions, {len(result.fingerprints)} fingerprints)")

        print(f"\n[explore] {result.screens_discovered} screens discovered, "
              f"{result.screens_exhausted} exhausted, "
              f"{result.actions - result.swipes} taps, {result.swipes} swipes, "
              f"{result.navigations} navigations, {result.relaunches} relaunches")
        print(f"[explore] stopped: {result.stop_reason}")
        if result.left_alone:
            print("[explore] left alone (could change data or cost money): "
                  + ", ".join(result.left_alone))
        print(f"wrote {log_path} and {args.out}_traversal.json")
        title = "Live adaptive run (recursive exploration)"

    save_run(controller.timeline, args.out, package, args.store)
    if controller.timeline.records and ref_target is not None:
        plot_timeline(controller.timeline, ref_target,
                      path=f"{args.out}_timeline.png", title=title)
        print(f"wrote {args.out}_timeline.json and {args.out}_timeline.png")
    else:
        print(f"wrote {args.out}_timeline.json (no actions recorded; figure skipped)")
    if "stopped_early" in controller.timeline.conditions:
        raise SystemExit(f"[live] INCOMPLETE: {controller.timeline.conditions['stopped_early']}")


if __name__ == "__main__":
    try:
        main()
    except PhoneGone as gone:
        raise SystemExit(f"[live] the phone was disconnected ({gone}); check the cable") from None
