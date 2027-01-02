"""Does C1 trigger real, documented environment-dependent crashes? (live device, Themis benchmark)

Themis (Su et al., ESEC/FSE 2021) ships real crash bugs of open-source Android apps with the buggy
APK, a reproduction script and the crash stack. This experiment takes the bugs whose published steps
include an environmental event (rotation, or leaving and re-entering the app), replays the published
taps, and lets C1 produce the environmental event:

  WITH_C1 : the published taps, with C1 injecting the event at the published position
  WITHOUT : exactly the same taps, with an equally long wait in place of the event

Both arms also get the same two decoy perturbations early in the run, so that attribution has to
choose between several logged events. A run counts as a hit only if the crash matches the published
one: same exception class and the same class of the app in the stack.

Selection is fixed before running: every Themis bug whose script or notes name an environmental
event, except those listed in EXCLUDED with the reason. FirefoxLite#4942 was excluded during pilot
runs, before it had produced any result. Pilot runs were used only to make the taps reach the
published trigger; they are not counted. The dataset is not part of this repository.

A run is void, and repeated, when its taps never reach the trigger or when Android restarts during it
(a full run was abandoned because the emulator's GPU-backed display service hung). The rule is the
same for both arms, and void runs are reported. A run that produced the crash is never void.

AmazeFileManager#1837 is kept although the pilot showed the crash without any rotation: the
published steps include a rotation, and the WITHOUT arm exists to show when it is not needed.

Run:  python evaluation/themis_replay_experiment.py [runs_per_arm] [--only BUG_ID]
      THEMIS_DIR (default "D:/Datasets/Themis Dataset"); ANDROID_SERIAL selects the device.
Out:  results/themis_replay_experiment.json
"""
import json
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from typing import Any, Callable, Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from core.failure_reader import read_app_failures, to_attribution_input  # noqa: E402
from orchestrator import PerturbationOrchestrator  # noqa: E402

THEMIS_DIR = os.environ.get("THEMIS_DIR", "D:/Datasets/Themis Dataset")

EXCLUDED = {
    "AnkiDroid#10545": "needs a device-wide language change, which C1 can make without root only on Android 16; the APK is 32-bit x86",
    "AmazeFileManager#2736": "needs split screen, which C1 does not provide",
    "FirefoxLite#4942": "needs the developer option 'Don't keep activities', which C1 does not provide",
    "Markor#1698": "the dataset states it reproduces only on Android 6.0 and 7.1",
    "AntennaPod#5636": "needs a subscribed podcast with a playable episode (third-party content)",
    "Frost#1323": "needs a Facebook login",
    "commons#1385": "needs a Wikimedia login",
}


MAX_ATTEMPTS = 4


class Ui:
    """Finds and taps elements through uiautomator dumps, so nothing is installed on the device."""

    def __init__(self, o: PerturbationOrchestrator):
        self.sh = o.adb.run_shell

    def nodes(self) -> List[Dict[str, str]]:
        self.sh("rm -f /sdcard/c1_ui.xml; uiautomator dump /sdcard/c1_ui.xml >/dev/null 2>&1")
        raw = self.sh("cat /sdcard/c1_ui.xml")
        try:
            return [n.attrib for n in ET.fromstring(raw[raw.index("<?xml"):]).iter("node")]
        except (ValueError, ET.ParseError):
            return []

    def find(self, timeout: float = 12.0, **want: str) -> Optional[Dict[str, str]]:
        end = time.time() + timeout
        while True:
            for n in self.nodes():
                if all((n.get(k.replace("_", "-")) or "") == v if k != "id" else
                       n.get("resource-id", "").split("/")[-1] == v for k, v in want.items()):
                    return n
            if time.time() > end:
                return None
            time.sleep(0.5)

    def tap(self, long: bool = False, optional: bool = False, timeout: float = 12.0, **want: str) -> None:
        n = self.find(timeout, **want)
        if n is None:
            if optional:
                return
            raise LookupError(f"not on screen: {want}")
        x1, y1, x2, y2 = map(int, re.findall(r"-?\d+", n["bounds"]))
        x, y = (x1 + x2) // 2, (y1 + y2) // 2
        self.sh(f"input swipe {x} {y} {x} {y} 900" if long else f"input tap {x} {y}")
        time.sleep(1.0)

    def keyboard_search(self) -> None:
        """Presses the on-screen keyboard's action key; uiautomator dumps do not include the keyboard."""
        m = re.search(r"cur=(\d+)x(\d+)", self.sh("dumpsys window displays | grep -m1 cur="))
        w, h = int(m.group(1)), int(m.group(2))
        fx, fy = (0.864, 0.95) if w > h else (0.92, 0.89)
        self.sh(f"input tap {int(w * fx)} {int(h * fy)}")
        time.sleep(2)

    def type(self, text: str, **want: str) -> None:
        self.tap(**want)
        self.sh(f"input text {text}")
        time.sleep(0.6)


Step = Callable[[PerturbationOrchestrator, Ui, str], None]


def _leave_and_return(o: PerturbationOrchestrator, ui: Ui, pkg: str) -> None:
    o.interruption.background_app(0)
    time.sleep(2)
    o.interruption.resume_app(pkg)


def _leave(o: PerturbationOrchestrator, ui: Ui, pkg: str) -> None:
    o.interruption.background_app(0)


def _amaze_before(o, ui, pkg):
    # Android 11 hides the published folder (Android/data), so a similar one is made: 12 entries, 3 of
    # which match, because the published crash reads entry 6 of a result list that has 3.
    ui.sh("for i in 1 2 3; do mkdir -p /sdcard/Alarms/com.example.app$i; done; "
          "for i in 1 2 3 4 5 6 7 8 9; do mkdir -p /sdcard/Alarms/a_folder$i; done")
    ui.tap(text="Alarms")
    ui.tap(id="search")
    ui.type("com", id="search_edit_text")


def _anki_deck_before(o, ui, pkg):
    ui.tap(id="fab_main")
    ui.tap(id="add_note_action")
    ui.tap(id="note_deck_spinner")
    ui.tap(id="deck_picker_dialog_action_add_deck")
    ui.type("test", id="action_edit")


def _anki_tags_before(o, ui, pkg):
    ui.tap(id="fab_main")
    ui.tap(id="add_note_action")
    ui.sh("input keyevent KEYCODE_BACK")      # hides the keyboard, as in the published script
    time.sleep(1)
    ui.tap(id="CardEditorTagText")
    ui.tap(id="tags_dialog_action_add")
    ui.type("test", id="input")


def _expenses_before(o, ui, pkg):
    for _ in range(4):                        # first-run wizard, not part of the published steps
        ui.tap(id="suw_navbar_next", optional=True, timeout=3)
    ui.tap(id="suw_navbar_done", optional=True, timeout=3)
    ui.tap(id="MANAGE_TEMPLATES_COMMAND")
    ui.tap(id="CREATE_COMMAND")
    ui.type("test", id="Title")
    ui.type("555", id="AmountEditText")
    ui.sh("input keyevent KEYCODE_BACK")
    ui.tap(id="PlanRow")
    ui.tap(text="Daily")
    ui.tap(id="CREATE_COMMAND")
    ui.tap(id="PLANNER_COMMAND")
    ui.tap(id="label", long=True)


# id -> apk, package, published trigger, taps before it, C1's event, taps after it, exception, app class in the stack
BUGS: Dict[str, Dict[str, Any]] = {
    "AmazeFileManager#1837": {
        "apk": "AmazeFileManager/AmazeFileManager-3.4.2-#1837.apk", "pkg": "com.amaze.filemanager.debug",
        "trigger": "rotate to landscape during a search, and back", "before": _amaze_before,
        "event": lambda o, ui, p: o.context.set_orientation("landscape"),
        "after": lambda o, ui, p: ui.keyboard_search(),
        "event2": lambda o, ui, p: o.context.set_orientation("portrait"),      # the published script rotates back
        "exception": "IndexOutOfBoundsException", "app_class": "RecyclerPreloadModelProvider", "expect": "ORIENTATION"},
    "AnkiDroid#8972": {
        "apk": "AnkiDroid/AnkiDroid-2.15.1-#8972.apk", "pkg": "com.ichi2.anki",
        "trigger": "leave and re-enter the app with the new-deck dialog open", "before": _anki_deck_before,
        "event": _leave_and_return,
        "after": lambda o, ui, p: ui.tap(id="md_buttonDefaultPositive", optional=True),
        "exception": "IllegalStateException", "app_class": "DeckSelectionDialog", "expect": "APP_"},
    "AnkiDroid#8973": {
        "apk": "AnkiDroid/AnkiDroid-2.15.1-#8973.apk", "pkg": "com.ichi2.anki",
        "trigger": "leave and re-enter the app with the new-tag dialog open", "before": _anki_tags_before,
        "event": _leave_and_return,
        "after": lambda o, ui, p: ui.tap(id="md_buttonDefaultPositive", optional=True),
        "exception": "IllegalStateException", "app_class": "TagsDialog", "expect": "APP_"},
    "MyExpenses#744": {
        "apk": "MyExpenses/myExpenses-r454-debug-#744.apk", "pkg": "org.totschnig.myexpenses.debug",
        "trigger": "leave the app with a planner instance selected", "before": _expenses_before,
        "event": _leave, "after": lambda o, ui, p: None,
        "exception": "RuntimeException", "app_class": "", "message": "HashSet", "expect": "APP_"},
}


def matches(bug: Dict[str, Any], f: Dict[str, Any], log: str) -> bool:
    return (f["exception"].split(".")[-1] == bug["exception"] and bug["app_class"] in log
            and bug.get("message", "") in log)


def decoys(o: PerturbationOrchestrator) -> None:
    o.system.set_battery(15)
    o.context.set_dark_mode(True)
    time.sleep(1)


def fresh_data(sh: Callable[[str], str], pkg: str) -> None:
    """Clears the app's data, which also revokes its permissions, and grants them again.

    AnkiDroid keeps its collection on shared storage, which `pm clear` leaves behind.
    """
    sh(f"am force-stop {pkg}; pm clear {pkg}; rm -rf /sdcard/AnkiDroid")
    for perm in ("READ_EXTERNAL_STORAGE", "WRITE_EXTERNAL_STORAGE", "READ_CALENDAR", "WRITE_CALENDAR"):
        sh(f"pm grant {pkg} android.permission.{perm} 2>/dev/null")


def run_once(o: PerturbationOrchestrator, ui: Ui, bug: Dict[str, Any], with_c1: bool) -> Dict[str, Any]:
    pkg, sh = bug["pkg"], o.adb.run_shell
    o.reset_all()
    fresh_data(sh, pkg)
    decoys(o)
    sh("logcat -b crash -b main -b system -c")
    start = int(time.time() * 1000)
    o.adb.launch_app(pkg)
    time.sleep(4)
    rec: Dict[str, Any] = {"arm": "WITH_C1" if with_c1 else "WITHOUT", "hit": False, "void": None, "error": None}
    system_pid, reached = sh("pidof system_server").strip(), False
    try:
        bug.get("setup", lambda *_: None)(o, ui, pkg)
        bug["before"](o, ui, pkg)
        reached, t0 = True, time.time()
        if with_c1:
            bug["event"](o, ui, pkg)
            bug["event_sec"] = time.time() - t0
        else:
            time.sleep(bug.get("event_sec", 4.0))
        time.sleep(1.5)
        bug["after"](o, ui, pkg)
        if with_c1 and "event2" in bug:
            bug["event2"](o, ui, pkg)
        time.sleep(3)
    except LookupError as e:          # the script lost its way: not evidence either way, unless it crashed
        rec["error"] = str(e)
    log = sh("logcat -d -b crash")
    fails = read_app_failures(o.adb, pkg, since_epoch_ms=start - 1000)
    hits = [f for f in fails if matches(bug, f, log)]
    rec["hit"] = bool(hits)
    rec["failures"] = [f["signature"] for f in fails]
    if hits:
        rep = o.correlate_failures(to_attribution_input(hits[:1], pkg))["attributions"][0]
        rec.update(trigger=rep["primary_trigger"], confidence=rep["confidence"],
                   attributed_correctly=bug["expect"] in str(rep["primary_trigger"]).upper())
    elif not reached:
        rec["void"] = "trigger not reached"
    elif sh("pidof system_server").strip() != system_pid:
        rec["void"] = "Android restarted"
    o.reset_all()
    return rec


def fisher_greater(a: int, n1: int, b: int, n2: int) -> float:
    """One-sided Fisher exact test: P(at least `a` of the hits fall in arm 1)."""
    from math import comb
    k = a + b
    return sum(comb(n1, x) * comb(n2, k - x) for x in range(a, min(k, n1) + 1) if k - x <= n2) / comb(n1 + n2, k)


def main(runs: int = 5, only: Optional[str] = None) -> None:
    o = PerturbationOrchestrator(log_path=os.path.join(ROOT, "results", "themis_replay_events.json"))
    if o.adb.is_simulated:
        raise SystemExit("The Themis replay needs a live device.")
    ui = Ui(o)
    o.adb.run_shell("svc power stayon true; input keyevent KEYCODE_WAKEUP; wm dismiss-keyguard")
    out: Dict[str, Any] = {"device": o.adb.get_device_info(), "sdk": o.adb.run_shell("getprop ro.build.version.sdk").strip(),
                           "runs_per_arm": runs, "excluded": EXCLUDED, "bugs": {}}
    for bid, bug in BUGS.items():
        if only and only != bid:
            continue
        apk = os.path.join(THEMIS_DIR, bug["apk"])
        o.adb.run_shell(f"pm uninstall {bug['pkg']}")
        ins = subprocess.run([o.adb._resolve_adb_binary(), "-s", o.adb.device_id, "install", "-r", "-g", "-t", apk],
                             capture_output=True, text=True, timeout=300)
        if "Success" not in ins.stdout:
            out["bugs"][bid] = {"trigger": bug["trigger"], "installed": False, "reason": (ins.stdout + ins.stderr)[-300:]}
            print(f"[THEMIS] {bid}: not installable", flush=True)
            continue
        recs: List[Dict[str, Any]] = []
        for i in range(runs):
            for with_c1 in ((True, False) if i % 2 == 0 else (False, True)):
                if o.adb.run_shell("echo alive").strip() != "alive":
                    raise SystemExit(f"[THEMIS] device lost during {bid}; results so far are saved, {bid} is not.")
                for _ in range(MAX_ATTEMPTS):
                    recs.append(run_once(o, ui, bug, with_c1))
                    print(f"[THEMIS] {bid} {recs[-1]}", flush=True)
                    if not recs[-1]["void"]:
                        break
                    time.sleep(20)
                else:
                    raise SystemExit(f"[THEMIS] {bid}: {MAX_ATTEMPTS} void runs in a row; {bid} is not saved.")
        valid = [r for r in recs if not r["void"]]
        w = [r for r in valid if r["arm"] == "WITH_C1"]
        c = [r for r in valid if r["arm"] == "WITHOUT"]
        hw, hc = sum(r["hit"] for r in w), sum(r["hit"] for r in c)
        out["bugs"][bid] = {
            "trigger": bug["trigger"], "installed": True, "hits_with_c1": hw, "hits_without": hc, "runs_per_arm": runs,
            "void_runs": len(recs) - len(valid), "errors_after_trigger": sum(bool(r["error"]) for r in valid), "fisher_p_one_sided": fisher_greater(hw, len(w), hc, len(c)),
            "attributed_correctly": sum(bool(r.get("attributed_correctly")) for r in w), "runs": recs}
        o.adb.run_shell(f"pm uninstall {bug['pkg']}")
        with open(os.path.join(ROOT, "results", "themis_replay_experiment.json"), "w", encoding="utf-8") as fh:
            json.dump(out, fh, indent=2)
        print(f"[THEMIS] {bid}: with C1 {hw}/{runs}, without {hc}/{runs}", flush=True)


if __name__ == "__main__":
    a = sys.argv[1:]
    only_bug = a[a.index("--only") + 1] if "--only" in a else None
    nums = [x for x in a if x.isdigit()]
    main(int(nums[0]) if nums else 5, only_bug)
