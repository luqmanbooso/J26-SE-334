"""Command line of the whole framework. See README.md, "Run all four components"."""
import argparse
import json
import os
import sys
import time
from pathlib import Path

from heart_pipeline import ROOT

PROFILES = ["compound_multi_factor_chaos", "3g_network_drop", "high_cpu_stress",
            "thermal_throttling_battery_drain", "aggressive_multitasking_backgrounding", "configuration_changes"]
_PRACTICE = [("Tab 1", 270, 380, 240, 90), ("Tab 2", 810, 380, 240, 90), ("Card", 540, 840, 560, 180)]


def parser():
    ap = argparse.ArgumentParser(prog="heart_pipeline", description=__doc__)
    ap.add_argument("--package", required=True, help="the app under test, already installed")
    ap.add_argument("--serial", default=None, help="adb device; needed if several are attached")
    ap.add_argument("--profiles", nargs="*", default=PROFILES, help="names of files in 'env testing/profiles'")
    ap.add_argument("--journey", default=None, help="walk this c4.journey/1 file again instead of exploring")
    ap.add_argument("--taps", type=int, default=3, help="taps per profile (default 3)")
    ap.add_argument("--persona", default="default")
    ap.add_argument("--strength", default="exaggerated", choices=("exaggerated", "published"))
    ap.add_argument("--seed", type=int, default=2026)
    ap.add_argument("--no-c3", action="store_true", help="do not load the vision model")
    ap.add_argument("--execute", action="store_true", help="run C4's tests through Appium, not only write them")
    ap.add_argument("--heal", action="store_true", help="with --execute: repair broken locators")
    ap.add_argument("--model", default="qwen3:8b")
    ap.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    ap.add_argument("--practice", action="store_true", help="no phone: compute everything, send nothing")
    ap.add_argument("--out", default=None, help="folder of the run (default results/runs/<run id>)")
    return ap


def _healer(target, folder):
    from importlib.util import find_spec
    from c4.execution.service import ExecutionService
    from c4.healing import HealingConfig, HealingEngine, HealingService
    from c4.healing.baseline import BaselineStore
    from c4.healing.semantic import LexicalEmbedder
    from c4.store.repository import TestRepository
    sbert = find_spec("sentence_transformers") is not None
    config = HealingConfig(embedder="sbert" if sbert else "lexical")
    return HealingService(HealingEngine(config, embedder=None if sbert else LexicalEmbedder()),
                          ExecutionService(target=target), BaselineStore(folder / "baselines"),
                          TestRepository(folder / "repository"), config)


def main(argv=None, log=print):
    args = parser().parse_args(argv)
    from common.adb import NoDeviceError
    from core.profile_parser import ProfileParser
    from engine import app_session
    from heart_pipeline.finish import finish, target_config
    from heart_pipeline.loop import _Oracle, explore, walk_journey
    from orchestrator import PerturbationOrchestrator

    journey = json.loads(Path(args.journey).read_text(encoding="utf-8")) if args.journey else None
    folder = os.path.join(ROOT, "env testing", "profiles")
    profiles = [ProfileParser.parse_file(os.path.join(folder, f"{name}.yaml")) for name in args.profiles] + [None]

    run_id = f"heart_{time.strftime('%Y%m%d_%H%M%S')}"
    out = Path(args.out or os.path.join(ROOT, "results", "runs", run_id))
    out.mkdir(parents=True, exist_ok=True)
    if args.serial:
        os.environ["ANDROID_SERIAL"] = args.serial
    orchestrator = PerturbationOrchestrator(log_path=str(out / "c1_session_log.json"), force_simulation=args.practice)
    live = not orchestrator.adb.is_simulated
    if not live and not args.practice:
        log("No device answers. Start one, or use --practice.")
        return 2

    service = None
    if live and not args.no_c3:
        try:
            from vision_oracle.services.oracle_service import get_oracle_service
            service = get_oracle_service()
        except Exception as error:
            log(f"[C3] Not available, screens will not be judged: {error}")

    started, cut_short = int(time.time() * 1000), None
    if live:
        orchestrator.adb.launch_app(args.package)
        session = app_session.on_phone(args.package, orchestrator.adb.device_id, profile=args.persona,
                                       seed=args.seed, strength=args.strength, run_id=run_id)
    else:
        session = app_session.practice(_PRACTICE, args.package, profile=args.persona, seed=args.seed,
                                       strength=args.strength)
        session.controller.timeline.run_id = run_id
    oracle = _Oracle(service, orchestrator, args.package, orchestrator.adb.device_id, run_id, log)
    walked = None
    try:
        if journey:
            walked = walk_journey(session, orchestrator, journey, args.package, oracle, log)
        else:
            explore(session, orchestrator, profiles, oracle, log, taps_per_fault=args.taps)
    except (ConnectionError, NoDeviceError) as error:
        cut_short = str(error)
        log(f"[HEART] The run was cut short: {error}. Reporting what was done until then.")

    timeline = session.controller.timeline
    healer = _healer(target_config(orchestrator.adb, args.package), out) if args.execute and args.heal else None
    summary = finish(orchestrator=orchestrator, timeline=timeline, package=args.package, out_dir=out,
                     verdicts=oracle.verdicts, started_epoch_ms=started, live=live, model=args.model,
                     ollama_url=args.ollama_url, execute=args.execute and live, healer=healer, cut_short=cut_short, log=log)
    if walked:
        log(f"[C2] Journey: {walked['targets_found']} of {walked['taps']} recorded targets were on the screen.")
    return 0 if timeline.records and not cut_short else 1


if __name__ == "__main__":
    sys.exit(main())
