"""Attribution on real crashes the engine was not developed on.

Engine v3 was written after the Themis replay showed v2 naming the right event in 5 of 15 crashes. Those
15 crashes cannot test v3, so this experiment looks for others and measures their cause.

Discovery. Old releases from the Themis dataset (no account needed; not the APKs used in the replay) are
explored with seeded Monkey taps. Four events chosen at random from EVENTS happen at fixed points, and one
display setting (the preset) is changed before the app starts. The first Java crash ends the session.
In half of the sessions Android reclaims the app while it is in the background (`am kill`).

Ground truth. Each distinct crash (app + exception + first app frame) is replayed 3 times with no event.
  - It occurs in 2 or 3 of these: not caused by an event. If it still occurs 2 or 3 times without the
    preset, the correct answer is "unclassified"; if never, the preset is the cause.
  - It never occurs: each event that preceded it is replayed alone, 3 times. The events that bring the
    crash back at least twice are its causes.
  - Anything else is not reproducible and is left out, with the reason.
Crashes of the Themis replay are left out as well. The rules and the engine were committed before the first
counted run; `engine_sha` records the engine file used.

Round 2 (added on 2 Jan 2027, before any scoring, to get more crashes; the live answers to the first crashes
of round 1 had been seen). Same apps, rules and engine, with sessions 4-7 in place of 0-3. Crashes already
found in round 1 are skipped. score_unseen.py reports the rounds separately and together.

F-Droid round (2 Jan 2027, engine v4). v4 fixes a v3 bug seen in the rounds above (a return logged just before
the restored process starts was discarded), so those crashes are used up. This round draws 100 other apps with
fetch_fdroid_apps.py. The rules are the same except that every session contains "leave" and Android reclaims the
app in two of three sessions, because that is the situation the fix is about. The main comparison is v4 against
v3 on all crashes with an established cause. App list, rules and engine were committed before the first run.

The full records are stored, so any engine version can be scored on identical input (score_unseen.py).

Run:  ANDROID_SERIAL=emulator-5554 python evaluation/unseen_crash_experiment.py [sessions] [--resume] [--only TEXT]
      [--round2 | --fdroid] [--limit N]      (--limit: stop after N more apps, to restart the emulator)
"""
import glob
import hashlib
import json
import os
import random
import re
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Set

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [ROOT, HERE]

from core.failure_reader import read_app_failures, to_attribution_input  # noqa: E402
from orchestrator import PerturbationOrchestrator  # noqa: E402
from themis_replay_experiment import THEMIS_DIR, fresh_data  # noqa: E402

OUT = os.path.join(ROOT, "results", "unseen_crash_experiment.json")
OUT3 = os.path.join(ROOT, "results", "unseen_crash_experiment_fdroid.json")
OUT2 = os.path.join(ROOT, "results", "unseen_crash_experiment_round2.json")
NEED_ACCOUNT = ("WordPress", "commons", "nextcloud", "Frost", "MaterialFBook")
USED_IN_REPLAY = ("#8972.apk", "#8973.apk", "#744.apk", "#1837.apk")
REPLAYED_CRASHES = ("DeckSelectionDialog", "TagsDialog", "PlanInstance", "RecyclerPreloadModelProvider")
TRIES = 3
SLOT_SEC = {"leave": 6.0, "rotate": 2.0, "font": 2.0, "dark": 2.0, "battery": 1.0, "sms": 1.0}


def _leave(o, pkg, reclaim):
    o.interruption.background_app(0)
    time.sleep(1.5)
    if reclaim:
        o.adb.run_shell(f"am kill {pkg}")
        time.sleep(0.5)
    o.interruption.resume_app(pkg)


EVENTS = {
    "leave": (_leave, ("APP_BACKGROUNDED", "APP_RESUMED")),
    "rotate": (lambda o, p, r: o.context.set_orientation("landscape"), ("ORIENTATION_CHANGED",)),
    "font": (lambda o, p, r: o.context.set_font_scale(1.3), ("FONT_SCALE_CHANGED",)),
    "dark": (lambda o, p, r: o.context.set_dark_mode(True), ("DARK_MODE_TOGGLED",)),
    "battery": (lambda o, p, r: o.system.set_battery(15), ("BATTERY_PRESSURE",)),
    "sms": (lambda o, p, r: o.interruption.trigger_sms("555", "hello"), ("SMS_NOTIFICATION_BANNER",)),
}


def taps(o: PerturbationOrchestrator, pkg: str, seed: int, n: int) -> None:
    o.adb.run_shell(o.adb.keep_rotation_lock(
        f"timeout 30 monkey -p {pkg} -s {seed} --throttle 150 --pct-touch 80 --pct-motion 8 --pct-majornav 6 "
        f"--pct-nav 6 --pct-trackball 0 --pct-syskeys 0 --pct-appswitch 0 --pct-flip 0 --pct-anyevent 0 "
        f"--pct-pinchzoom 0 -v {n} >/dev/null 2>&1"))


def signature(f: Dict[str, Any]) -> str:
    return re.sub(r":\d+\)", ")", f["signature"])


def session(o: PerturbationOrchestrator, app: Dict[str, str], plan: Dict[str, Any], active: Set[str],
            use_preset: bool = True, until: int = 4) -> Dict[str, Any]:
    """Plays a plan with only the `active` events; skipped ones are replaced by an equal wait."""
    pkg, sh = app["pkg"], o.adb.run_shell
    o.reset_all()
    fresh_data(sh, pkg)
    first = len(o.logger.events)
    if use_preset:
        EVENTS[plan["preset"]][0](o, pkg, False)
    time.sleep(1)
    sh("logcat -b crash -b main -b system -b events -c")
    start = int(time.time() * 1000)
    sh(f"am start -n {pkg}/{app['activity']} >/dev/null 2>&1")
    time.sleep(4)
    taps(o, pkg, plan["seed"], 20)
    for i, ev in enumerate([None] + plan["slots"][:until]):
        if ev:
            t0 = time.time()
            if ev in active:
                EVENTS[ev][0](o, pkg, plan["reclaim"])
            time.sleep(max(0.0, SLOT_SEC[ev] - (time.time() - t0)))
            taps(o, pkg, plan["seed"] + i, 12)
        crashes = [f for f in read_app_failures(o.adb, pkg, start - 1000) if f["kind"] == "CRASH"]
        if crashes:
            return {"crash": crashes[0], "slot": i, "events": o.logger.events[first:]}
    return {"crash": None, "slot": None, "events": []}


def alive(o: PerturbationOrchestrator) -> None:
    if o.adb.run_shell("echo alive").strip() != "alive":
        raise SystemExit("[UNSEEN] device lost; continue with --resume.")


def ground_truth(o: PerturbationOrchestrator, app: Dict[str, str], plan: Dict[str, Any], slot: int,
                 sig: str) -> Dict[str, Any]:
    def hits(active: Set[str], preset: bool = True) -> int:
        n = 0
        for _ in range(TRIES):
            alive(o)
            c = session(o, app, plan, active, preset, max(slot, 1))["crash"]
            n += bool(c) and signature(c) == sig
        return n

    none = hits(set())
    out: Dict[str, Any] = {"no_event": none, "alone": {}, "causes": None}
    if none >= 2:
        out["no_event_no_preset"] = bare = hits(set(), False)
        if bare >= 2:
            out["causes"] = []
        elif bare == 0:
            out["causes"] = [plan["preset"]]
        else:
            out["left_out"] = "unclear whether the preset matters"
    elif none == 1:
        out["left_out"] = "sometimes occurs without any event"
    else:
        for ev in plan["slots"][:slot]:
            out["alone"][ev] = hits({ev})
        causes = [ev for ev, n in out["alone"].items() if n >= 2]
        if causes:
            out["causes"] = causes
        else:
            out["left_out"] = "no single event brings it back reliably"
    return out


def find_apps() -> List[Dict[str, str]]:
    aapt = sorted(glob.glob(os.path.join(os.environ["LOCALAPPDATA"], "Android", "Sdk", "build-tools", "*", "aapt.exe")))[-1]
    apps = []
    for apk in sorted(glob.glob(os.path.join(THEMIS_DIR, "*", "*.apk"))):
        name = os.path.basename(apk)
        pilot = bool(os.environ.get("UNSEEN_PILOT"))      # script trials use only the already known APKs
        if os.path.basename(os.path.dirname(apk)) in NEED_ACCOUNT or name.endswith(USED_IN_REPLAY) != pilot:
            continue
        info = subprocess.run([aapt, "dump", "badging", apk], capture_output=True).stdout.decode("utf-8", "replace")
        pkg = re.search(r"package: name='([^']+)'", info)
        acts = [a for a in re.findall(r"launchable-activity: name='([^']+)'", info) if "leakcanary" not in a]
        if pkg and acts:
            apps.append({"apk": apk, "name": name, "pkg": pkg.group(1), "activity": acts[0]})
    return apps


def fdroid_apps() -> List[Dict[str, str]]:
    from fetch_fdroid_apps import BASE, LIST
    return [{"apk": os.path.join(BASE, "apks", a["file"]), "name": a["file"], "pkg": a["pkg"], "activity": a["activity"]}
            for a in json.load(open(LIST, encoding="utf-8"))["apps"]]


def make_plan(name: str, s: int, fdroid: bool) -> Dict[str, Any]:
    rng = random.Random(f"{name}/{s}")
    preset = rng.choice(["dark", "font"])
    if fdroid:
        slots = ["leave"] + rng.sample([e for e in EVENTS if e not in (preset, "leave")], 3)
        rng.shuffle(slots)
        return {"seed": 9000 + 100 * s, "preset": preset, "reclaim": s % 3 != 0, "slots": slots}
    return {"seed": 9000 + 100 * s, "preset": preset, "reclaim": s % 2 == 1,
            "slots": rng.sample([e for e in EVENTS if e != preset], 4)}


def main(sessions: int = 3, resume: bool = False, only: Optional[str] = None, out_path: str = OUT,
         first: int = 0, fdroid: bool = False, limit: Optional[int] = None) -> None:
    log = f"unseen_crash_events{'_fdroid' if fdroid else '_round2' if first else ''}.json"
    o = PerturbationOrchestrator(log_path=os.path.join(ROOT, "results", log))
    if o.adb.is_simulated:
        raise SystemExit("This experiment needs a live device.")
    sh = o.adb.run_shell
    sh("svc power stayon true; input keyevent KEYCODE_WAKEUP; wm dismiss-keyguard")
    sha = hashlib.sha256(open(os.path.join(ROOT, "attribution_engine.py"), "rb").read().replace(b"\r\n", b"\n")).hexdigest()
    out: Dict[str, Any] = {"sdk": sh("getprop ro.build.version.sdk").strip(), "sessions_per_app": sessions,
                           "engine_sha": sha, "apps": {}, "crashes": []}
    if resume and os.path.exists(out_path):
        out = json.load(open(out_path, encoding="utf-8"))
        if out["engine_sha"] != sha:
            raise SystemExit("The engine changed since this experiment began; start it again.")
    earlier: List[Dict[str, Any]] = []
    if first:
        r1 = json.load(open(OUT, encoding="utf-8"))
        if r1["engine_sha"] != sha:
            raise SystemExit("The engine changed since round 1.")
        earlier = r1["crashes"]
        out["first_session"] = first
    done = 0
    for app in fdroid_apps() if fdroid else find_apps():
        name = app["name"]
        if name in out["apps"] or (only and only not in name):
            continue
        if limit is not None and done >= limit:
            print("[UNSEEN] LIMIT", flush=True)
            return
        done += 1
        alive(o)
        sh(f"pm uninstall {app['pkg']}")
        ins = subprocess.run([o.adb._resolve_adb_binary(), "-s", o.adb.device_id, "install", "-r", "-g", "-t", app["apk"]],
                             capture_output=True, text=True, timeout=300)
        if "Success" not in ins.stdout:
            out["apps"][name] = {"installed": False, "reason": (ins.stdout + ins.stderr).strip()[-160:]}
            print(f"[UNSEEN] {name}: not installable", flush=True)
            continue
        found: List[Dict[str, Any]] = []
        n_crash = 0
        for s in range(first, first + sessions):
            plan = make_plan(name, s, fdroid)
            alive(o)
            r = session(o, app, plan, set(plan["slots"]))
            if not r["crash"]:
                continue
            n_crash += 1
            sig, c = signature(r["crash"]), r["crash"]
            text = " ".join([c["message"], *c["causes"], *c["stack"]])
            known = [x for x in earlier + out["crashes"] + found if x["pkg"] == app["pkg"] and x["signature"] == sig]
            if known or any(t in text for t in REPLAYED_CRASHES):
                continue
            rep = o.attribution_engine.correlate(to_attribution_input([c], app["pkg"]), r["events"])["attributions"][0]
            found.append({"app": name, "pkg": app["pkg"], "signature": sig, "plan": plan, "slot": r["slot"],
                          "failure": to_attribution_input([c], app["pkg"])[0], "events": r["events"],
                          "answer_live": rep["primary_trigger"], "confidence_live": rep["confidence"],
                          "truth": ground_truth(o, app, plan, r["slot"], sig)})
            print(f"[UNSEEN] {name} {sig[:110]} | truth {found[-1]['truth']} | C1 {rep['primary_trigger']}", flush=True)
        alive(o)
        o.reset_all()
        sh(f"pm uninstall {app['pkg']}")
        out["apps"][name] = {"installed": True, "sessions_with_crash": n_crash}
        out["crashes"] += found
        with open(out_path, "w", encoding="utf-8") as fh:
            json.dump(out, fh, indent=1)
        print(f"[UNSEEN] {name}: {n_crash}/{sessions} sessions crashed, {len(found)} new", flush=True)
    print("[UNSEEN] DONE", flush=True)


if __name__ == "__main__":
    a = sys.argv[1:]
    text = a[a.index("--only") + 1] if "--only" in a else None
    second, fd = "--round2" in a, "--fdroid" in a
    lim = int(a.pop(a.index("--limit") + 1)) if "--limit" in a else None
    nums = [x for x in a if x.isdigit()]
    main(int(nums[0]) if nums else 3, "--resume" in a, text,
         os.environ.get("UNSEEN_OUT", OUT3 if fd else OUT2 if second else OUT), 4 if second else 0, fd, lim)
