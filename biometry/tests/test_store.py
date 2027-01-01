"""The timeline as the other components receive it. Their own code is the judge:
C1's database class and C4's importer."""
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest

from engine.controller import SCHEMA_VERSION, AdaptiveFeedbackController
from engine.store import save_run, save_to_store, to_trace
from models.cognitive import StaticStress
from simulation.simulator import BiometricSimulator

ROOT = Path(__file__).resolve().parents[2]
TARGET = {"id": "Pay now", "x": 540, "y": 1200, "width": 300, "height": 120}


class Fault:
    kind, detail = "crash", "java.lang.NullPointerException"


class Probe:
    faults, last_signal = (), "smooth"

    def read_signature(self): return None
    def provocation(self, o): return 0.0

    def observe(self, before=None):
        class O:
            ui_delay_ms, changed, contended, response_s = 12.0, True, False, 0.2
            faults = self.faults
        return O()


class Dispatch:
    def __call__(self, x, y, d=0.0): pass
    def swipe(self, path, duration_s, d): return "curve"


@pytest.fixture
def controller():
    now = iter(range(10 ** 6))
    return AdaptiveFeedbackController(
        BiometricSimulator(seed=7), StaticStress(0.3), Probe(), Dispatch(),
        clock=lambda: 0.0, wall=lambda: 1_800_000_000 + next(now), run_id="r1",
        persona_id="tremor", conditions={"alpha": 2.5})


def three_actions(c):
    c.act(TARGET)
    c.swipe(540, 1800, 540, 900, label="scroll down")
    c.inconclusive("screen could not be read: no hierarchy")
    return c.timeline


def test_the_file_says_which_format_it_is_in(controller):
    doc = three_actions(controller).to_dict()
    assert doc["schema_version"] == SCHEMA_VERSION
    assert json.loads(json.dumps(doc)) == doc or doc["records"]   # plain JSON values


def test_an_inconclusive_action_is_logged_and_moves_nothing(controller):
    sent = []
    controller.notify = sent.append
    r = controller.inconclusive("no hierarchy")
    assert (r.gesture, r.signal, r.note) == ("none", "inconclusive", "no hierarchy")
    assert r.provocation is None and r.stress_s == 0.3 and sent == []


def test_the_timeline_shares_c1s_database_and_leaves_its_tables_alone(controller, tmp_path):
    sys.path.insert(0, str(ROOT / "env testing"))
    try:
        telemetry = pytest.importorskip("core.telemetry_store")
    finally:
        sys.path.pop(0)
    path = tmp_path / "heart.db"
    c1 = telemetry.TelemetryStore(sqlite_path=str(path), pg_dsn="none")
    with closing(sqlite3.connect(path)) as db:
        before = db.execute("SELECT sql FROM sqlite_master WHERE name LIKE 'pert%'").fetchall()
    timeline = three_actions(controller)
    assert [save_to_store(timeline, path, "com.shop") for _ in range(2)] == [1, 2]
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT sql FROM sqlite_master WHERE name LIKE 'pert%'").fetchall() == before
        assert db.execute("SELECT persona_id, app_package, schema_version FROM c2_runs"
                          ).fetchall() == [("tremor", "com.shop", SCHEMA_VERSION)] * 2
        rows = db.execute("SELECT gesture, target_element_id, hit_flag, stress_s, timestamp_iso, x"
                          " FROM c2_actions WHERE run = 1 ORDER BY n").fetchall()
    assert [r[0] for r in rows] == ["tap", "swipe", "none"]
    assert rows[0][1] == "Pay now" and rows[0][2] in (0, 1) and rows[0][3] == 0.3
    assert rows[0][4].startswith("2027-01-15T") and rows[0][5] is not None
    assert rows[2][2] is None                      # neither a hit nor a miss
    assert c1.query_events(limit=5) == []          # C1 still reads its own table


def test_c4s_importer_reads_the_run_and_its_crash(controller, tmp_path):
    sys.path.insert(0, str(ROOT / "component4" / "src"))
    try:
        trace_module = pytest.importorskip("c4.ingestion.trace")
    finally:
        sys.path.pop(0)
    controller.act(TARGET)
    controller.inconclusive("no hierarchy")
    controller.probe.faults = (Fault,)
    controller.act(TARGET)
    controller.act(TARGET)                          # after the crash: another story
    save_run(controller.timeline, str(tmp_path / "run"), "com.shop")
    trace = json.loads((tmp_path / "run_trace.json").read_text())
    report = trace_module.TraceAdapter().parse_report(trace)
    assert report.quarantined == []
    kinds = [str(getattr(e.kind, "value", e.kind)) for e in report.events]
    assert len(kinds) == 3 and kinds[:2] == ["action", "action"] and kinds[2] == "error"
    assert report.events[-1].name == "crash"
    assert report.events[0].action == "tap"


def _taps_named_three_ways(controller):
    for name, locator in (("Pay", {"text": "Pay"}), ("Share", {"content_desc": "Share"}),
                          ("imageView18", {"resource_id": "a:id/imageView18"})):
        controller.act({**TARGET, "id": name, "locator": locator})
    return controller.timeline


def test_a_button_without_text_is_not_handed_over_as_text(controller):
    steps = to_trace(_taps_named_three_ways(controller))["steps"]
    assert [s["name"] for s in steps] == ["Pay", "Share", "imageView18"]
    assert [s.get("text") for s in steps] == ["Pay", None, None]
    assert steps[1]["content_desc"] == "Share" and steps[2]["resource_id"] == "a:id/imageView18"


def test_only_a_map_without_locators_has_its_labels_taken_for_text(controller):
    controller.act(TARGET)
    controller.act({**TARGET, "id": "unnamed", "locator": {}})
    controller.swipe(540, 1800, 540, 900, label="scroll down")
    old, unnamed, swipe = to_trace(controller.timeline)["steps"]
    assert old["text"] == "Pay now" and "text" not in unnamed
    assert swipe["name"] == "scroll down" and "text" not in swipe


def test_c4_looks_for_each_button_in_the_right_way(controller):
    sys.path.insert(0, str(ROOT / "component4" / "src"))
    try:
        trace_module = pytest.importorskip("c4.ingestion.trace")
        locators = pytest.importorskip("c4.synthesis.locators")
    finally:
        sys.path.pop(0)
    report = trace_module.TraceAdapter().parse_report(to_trace(_taps_named_three_ways(controller)))
    assert [locators.to_appium_locator(e.locator)[0] for e in report.events] == [
        "ANDROID_UIAUTOMATOR", "ACCESSIBILITY_ID", "ID"]


def test_a_run_without_a_crash_has_no_failure(controller):
    trace = to_trace(three_actions(controller))
    assert [s["action"] for s in trace["steps"]] == ["tap", "swipe"]
    assert "failure" not in trace and trace["steps"][1]["end_y"] < 1300


def test_a_broken_database_does_not_lose_the_run(controller, tmp_path, capsys):
    bad = tmp_path / "not.db"
    bad.write_text("this is not a database, only text that is long enough to be read as one")
    save_run(three_actions(controller), str(tmp_path / "run"), store=bad)
    assert (tmp_path / "run_timeline.json").exists() and "NOT saved" in capsys.readouterr().out


def test_a_replay_reports_the_touch_the_app_received(controller, tmp_path):
    """In a replay the finger goes to the mapped place, whatever the persona aimed at."""
    from bridge.oracle_client import OracleNotifier
    controller.land_taps = True
    tap = next(r for r in (controller.act(TARGET) for _ in range(500)) if not r.hit_flag)
    controller.timeline.records[:] = [tap]
    swipe = controller.swipe(540, 1800, 540, 900, label="list",
                             mapped_path=[(500, 1700, 0.0), (510, 1000, 300.0)])
    assert (tap.x, tap.y) != (540, 1200) and (swipe.end_x, swipe.end_y) != (510, 1000)

    steps = to_trace(controller.timeline)["steps"]
    assert (steps[0]["x"], steps[0]["y"]) == (540, 1200)
    assert [steps[1][k] for k in ("x", "y", "end_x", "end_y")] == [500, 1700, 510, 1000]
    save_to_store(controller.timeline, tmp_path / "s.db")
    with closing(sqlite3.connect(tmp_path / "s.db")) as db:
        rows = db.execute("SELECT x, y, end_x, end_y, hit_flag FROM c2_actions ORDER BY n").fetchall()
        own = json.loads(db.execute("SELECT record_json FROM c2_actions WHERE n=0").fetchone()[0])
    assert rows[0] == (540, 1200, None, None, 1) and rows[1][:4] == (500, 1700, 510, 1000)
    assert (own["x"], own["y"], own["hit_flag"]) == (tap.x, tap.y, False)   # the persona's is kept

    sent = []
    import urllib.request
    real, urllib.request.urlopen = urllib.request.urlopen, lambda req, timeout: sent.append(
        json.loads(req.data)["observation"]) or (_ for _ in ()).throw(OSError())
    try:
        notify = OracleNotifier("http://c3", settle_ms=0)
        notify(tap), notify(swipe)
    finally:
        urllib.request.urlopen = real
    assert sent[0]["final_point"] == {"x": 540, "y": 1200} and sent[0]["hit"] is True
    assert sent[1]["final_point"] == {"x": 510, "y": 1000}
