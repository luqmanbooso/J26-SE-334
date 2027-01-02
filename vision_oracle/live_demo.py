"""Live closed loop on one phone: C1 breaks the network, C2 taps, C3 judges each screen, C4 gets the defects.

The app is vision_oracle/demo_app. Its bug is planted: a failed request is shown as the text "null".
The run has three parts of equal length: no fault, C1's fault, fault removed. C3 is not told which
part it is in. Start C3 first:  python -m uvicorn vision_oracle.server:app --port 8003
"""
import argparse
import json
import sqlite3
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT / "biometry", ROOT / "env testing", ROOT):
    sys.path.insert(0, str(folder))

from bridge.oracle_client import OracleNotifier, new_session_id  # noqa: E402
from common.adb import AdbDevice  # noqa: E402
from common.perturbation import perturbation_id  # noqa: E402
from engine import app_session  # noqa: E402

PACKAGE = "com.heart.demoevents"
SERVER_PORT = 8090
EVENTS = {
    "jazz": {"date": "Friday 8 January, 7 pm", "venue": "Barefoot Garden Cafe", "price": "Rs. 1,500"},
    "food": {"date": "Saturday 9 January, 5 pm", "venue": "Galle Face Green", "price": "Free entry"},
    "books": {"date": "Sunday 10 January, 9 am", "venue": "BMICH Hall A", "price": "Rs. 100"},
    "run": {"date": "Sunday 10 January, 8 pm", "venue": "Independence Square", "price": "Rs. 2,000"},
}


class EventServer(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps(EVENTS[self.path.rsplit("/", 1)[-1]]).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


def wait_until_unlocked(device, timeout_s=540):
    print("Unlock the phone now and leave it alone. The run starts by itself.", flush=True)
    end = time.time() + timeout_s
    while "showing=true" in device.shell("dumpsys", "window", "policy").replace(" ", ""):
        if time.time() > end:
            raise SystemExit("the phone stayed locked")
        time.sleep(1)


def verdicts(session_id, expected, timeout_s=240):
    """C3's stored result for each action of the session, in order."""
    store = ROOT / "vision_oracle" / "results" / "oracle_store.db"
    query = ("select c.action_id, c.capture_id, c.hierarchy_status, c.app_package, c.image_path, c.action_metadata_json, "
             "v.verdict_id, v.decision, v.metadata_json from captures c join verdicts v on v.capture_id = c.capture_id "
             "where c.session_id = ? order by c.action_id")
    end = time.time() + timeout_s
    while True:
        db = sqlite3.connect(f"file:{store.as_posix()}?mode=ro", uri=True)
        db.row_factory = sqlite3.Row
        rows = [dict(r) for r in db.execute(query, (session_id,))]
        for row in rows:
            row["findings"] = [dict(f) for f in db.execute("select * from findings where verdict_id = ?", (row["verdict_id"],))]
        db.close()
        if len(rows) >= expected or time.time() > end:
            return rows
        time.sleep(2)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--serial")
    parser.add_argument("--taps", type=int, default=6, help="taps in each of the three parts")
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--oracle-url", default="http://127.0.0.1:8003")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    from orchestrator import PerturbationOrchestrator
    with urllib.request.urlopen(args.oracle_url + "/health/ready", timeout=5) as ready:
        print("[C3]", ready.read().decode()[:160])
    serial = AdbDevice.resolve_serial(args.serial)
    device = AdbDevice(serial=serial, verify=True)
    c1 = PerturbationOrchestrator(log_path=str(args.out / "c1_events.json"), device_id=serial)
    server = ThreadingHTTPServer(("127.0.0.1", SERVER_PORT), EventServer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    device.run("reverse", f"tcp:{SERVER_PORT}", f"tcp:{SERVER_PORT}")

    wait_until_unlocked(device)
    session_id = new_session_id("live-closed-loop")
    faults, steps = [], []
    try:
        device.run("shell", "am", "force-stop", PACKAGE)
        session = app_session.on_phone(PACKAGE, serial, seed=args.seed, strength="published", run_id=session_id)
        notifier = OracleNotifier(args.oracle_url, session_id=session_id, device_serial=serial,
                                  app_package=PACKAGE, active_faults=lambda: faults,
                                  timeout_s=45)  # some phones need several tries to read a layout
        session.controller.notify = notifier
        for part in ("no fault", "network fault", "fault removed"):
            if part == "network fault":
                if not c1.network.inject_packet_loss(100, seed=args.seed):
                    raise RuntimeError("the phone refused C1's fault")
                faults.append(perturbation_id(c1.logger.events[-1]))
            elif part == "fault removed":
                c1.network.revert()
                faults.clear()
            for _ in range(args.taps):
                target = session.next_target()
                if target is None:
                    raise RuntimeError("no button on the screen: was the phone locked?")
                touch = session.tap(target)
                steps.append({"part": part, "target": target.element_id, "hit": touch.hit_flag, "stress": touch.stress_s})
                print(f"[{part}] tap '{target.element_id}' hit={touch.hit_flag} stress={touch.stress_s:.2f}")
        session.save(str(args.out / "c2"))
    finally:
        c1.network.revert()
        c1.logger.save()
        device.run("reverse", "--remove", f"tcp:{SERVER_PORT}")
        server.shutdown()

    rows = verdicts(session_id, notifier.sent)
    by_action = {row["action_id"]: row for row in rows}
    for number, step in enumerate(steps, 1):
        row = by_action.get(f"{session_id}-{number:04d}")
        if row is None:
            step["decision"] = "no verdict"
            continue
        image = Path(row["image_path"])
        (args.out / f"{number:02d}.png").write_bytes(image.read_bytes())
        xml = sqlite3.connect(f"file:{(ROOT / 'vision_oracle/results/oracle_store.db').as_posix()}?mode=ro", uri=True).execute(
            "select hierarchy_xml from captures where capture_id = ?", (row["capture_id"],)).fetchone()[0] or ""
        meta = json.loads(row["metadata_json"] or "{}")
        step.update(
            action_id=row["action_id"], decision=row["decision"], p_defect=meta.get("defect_probability"),
            # What the layout says, read separately from the model's answer.
            null_on_screen='text="null"' in xml, hierarchy=row["hierarchy_status"], app=row["app_package"],
            perturbation_event_ids=json.loads(row["action_metadata_json"] or "{}").get("perturbation_event_ids"),
            findings=[{k: f.get(k) for k in f if k in ("type", "defect_type", "element_ref", "confidence")} for f in row["findings"]],
            c4_handover=meta.get("c4_handover"), verdict_metadata=meta)
        print(number, step["part"], "| null on screen:", step["null_on_screen"], "|", step["decision"], step["p_defect"], step["findings"])
    report = {"session_id": session_id, "serial": serial, "bug": "planted in vision_oracle/demo_app",
              "triggers_sent": notifier.sent, "triggers_failed": notifier.failed, "steps": steps}
    (args.out / "summary.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()
