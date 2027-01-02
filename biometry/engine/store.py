"""Where a run's timeline goes: a file, the group's database, and C4's format.

FR10 asks for a shared results store. The group already has one SQLite file, the
one C1 writes its perturbations to, so the timeline goes there, in two tables of
its own (`c2_runs`, `c2_actions`). C1's tables are never touched. One file then
answers "what was C1 doing when this tap froze".
"""
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

SHARED_STORE = (Path(__file__).resolve().parents[2]
                / "env testing" / "results" / "heart_telemetry.db")

_TABLES = """
CREATE TABLE IF NOT EXISTS c2_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    schema_version TEXT NOT NULL,
    run_id TEXT NOT NULL,
    persona_id TEXT NOT NULL,
    app_package TEXT,
    started_iso TEXT,
    conditions_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS c2_actions (
    run INTEGER NOT NULL REFERENCES c2_runs(id),
    n INTEGER NOT NULL,
    timestamp_iso TEXT,
    gesture TEXT NOT NULL,
    x REAL, y REAL, end_x REAL, end_y REAL,
    target_element_id TEXT,
    hit_flag INTEGER,
    stress_s REAL NOT NULL,
    cognitive_state TEXT NOT NULL,
    signal TEXT,
    record_json TEXT NOT NULL,
    PRIMARY KEY (run, n)
);
"""


def _iso(epoch_ms):
    if epoch_ms is None:
        return None
    return datetime.fromtimestamp(epoch_ms / 1000.0, timezone.utc).isoformat(
        timespec="milliseconds")


def save_to_store(timeline, path=SHARED_STORE, app_package=None):
    """Add one run to the database; returns its number there.

    The columns hold the touch the app received; `record_json` also has the
    persona's own, which differs in a map or a replay."""
    doc = timeline.to_dict()
    records = doc["records"]
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(str(path), timeout=30.0)) as db, db:
        db.executescript(_TABLES)
        run = db.execute(
            "INSERT INTO c2_runs (schema_version, run_id, persona_id, app_package,"
            " started_iso, conditions_json) VALUES (?,?,?,?,?,?)",
            (doc["schema_version"], doc["run_id"], doc["persona_id"], app_package,
             _iso(records[0]["started_epoch_ms"]) if records else None,
             json.dumps(doc["conditions"]))).lastrowid
        db.executemany(
            "INSERT INTO c2_actions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [(run, n, _iso(r["completed_epoch_ms"]), r["gesture"], *a.sent_start,
              *(a.sent_end if r["gesture"] == "swipe" else (None, None)),
              r["target_element_id"],
              None if r["gesture"] == "none" else int(a.sent_hit),
              r["stress_s"], r["cognitive_state"], r["signal"], json.dumps(r))
             for n, (r, a) in enumerate(zip(records, timeline.records))])
    return run


def to_trace(timeline, app_package=None, until=None, failure=None):
    """The run in C4's neutral trace format (`--source trace`).

    Only actions that were performed become steps. The first crash or ANR seen
    becomes the failure; a run without one has steps and no failure. A tap is
    given with the attribute C4 can find its target by. Maps made before that
    was recorded have only a label, which is taken for the text on the button.

    C1 and C3 find failures of their own. `failure` is then the one to report,
    and `until` the number of actions that led to it.
    """
    given = failure is not None
    steps = []
    for a, r in list(zip(timeline.records, timeline.to_dict()["records"]))[:until]:
        if r["gesture"] == "none" or r["completed_epoch_ms"] is None:
            continue
        step = {"timestamp": _iso(r["completed_epoch_ms"]), "action": r["gesture"],
                "name": r["target_element_id"] or r["gesture"],
                "x": a.sent_start[0], "y": a.sent_start[1],
                "stress_s": r["stress_s"], "cognitive_state": r["cognitive_state"],
                "signal": r["signal"]}
        if r["gesture"] == "swipe":
            step.update(end_x=a.sent_end[0], end_y=a.sent_end[1])
        elif r["gesture"] == "back":
            del step["x"], step["y"]
        elif r["locator"] is None:
            step["text"] = r["target_element_id"]
        else:
            step.update(r["locator"])
        steps.append(step)
        if r["faults"] and not given:
            fault = r["faults"][0]
            failure = {"type": fault["kind"], "message": fault["detail"],
                       "timestamp": step["timestamp"]}
            break                       # what came after belongs to a restarted app
    trace = {"trace_id": timeline.run_id, "steps": steps}
    if app_package:
        trace["app_package"] = app_package
    if failure:
        trace["failure"] = failure
    return trace


def save_run(timeline, out, app_package=None, store=None):
    """Write `<out>_timeline.json` and `<out>_trace.json`, and the database if
    `store` names one. A database that cannot be written never loses the files."""
    timeline.write_json(f"{out}_timeline.json")
    with open(f"{out}_trace.json", "w", encoding="utf-8") as fh:
        json.dump(to_trace(timeline, app_package), fh, indent=2)
    if store:
        try:
            run = save_to_store(timeline, store, app_package)
            print(f"[store] saved as run {run} in {store}")
        except sqlite3.Error as exc:
            print(f"[store] NOT saved to {store}: {exc}")
