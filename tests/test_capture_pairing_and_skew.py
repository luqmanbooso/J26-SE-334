"""
Capture timing and pre-action pairing (IF-C2-to-C3 gaps, research note EXP-21).

1. Skew must include the hierarchy dump itself, and must use the time a cached
   dump was actually taken, so a slow or old hierarchy is marked stale.
2. Each capture links to the newest earlier real capture of the same session
   and device: the frame the C2 action started from.
"""

import io
import sqlite3
import tempfile
import time
from pathlib import Path

import pytest
from PIL import Image

from vision_oracle.contracts.v2 import CaptureBundle
from vision_oracle.persistence.db import DatabaseManager
from vision_oracle.persistence.repository import OracleRepository
from vision_oracle.services.capture_service import CaptureService, previous_session_capture_id
from vision_oracle.services.oracle_service import OracleService, set_oracle_service
from local_vision_oracle.engine import OracleEngine, MockInferenceBackend

XML = '<hierarchy rotation="0"><node class="android.widget.FrameLayout" bounds="[0,0][1080,2400]"/></hierarchy>'


def _png(color=(240, 240, 240)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (1080, 2400), color).save(buf, format="PNG")
    return buf.getvalue()


class FakeDevice:
    """Stands in for common.adb.AdbDevice: a screenshot, a timed dump, a cache clock."""

    def __init__(self, serial="emu-1", dump_s=0.0, cached_age_s=None, simulated_fresh_s=None):
        self.serial = serial
        self.dump_s = dump_s
        self.cached_age_s = cached_age_s
        self.simulated_fresh_s = simulated_fresh_s
        self.last_requested_max_age_s = None
        self._last = None
        self._png = _png()

    def screencap(self, as_pil=False):
        return self._png

    def shell(self, *args):
        return "mCurrentFocus=Window{1 u0 com.example.app/com.example.app.Main}"

    def dump_hierarchy(self, max_age_s=0.0):
        self.last_requested_max_age_s = max_age_s
        if self.cached_age_s is not None:
            # A dump taken earlier by another caller, reused from the cache.
            self._last = time.monotonic() - self.cached_age_s
            return XML
        if self.simulated_fresh_s is not None:
            self._last = time.monotonic() + self.simulated_fresh_s
            return XML
        time.sleep(self.dump_s)
        self._last = time.monotonic()
        return XML

    @property
    def last_dump_monotonic(self):
        return self._last


@pytest.fixture
def env():
    root = Path(tempfile.mkdtemp(prefix="c3-test-pairing-"))
    repo = OracleRepository(DatabaseManager(root / "pairing.db"), root / "images")
    backend = MockInferenceBackend(default_response='{"has_defect": false}', simulated_latency_ms=1)
    svc = OracleService(OracleEngine(backend=backend), repo)
    set_oracle_service(svc)
    yield {"repo": repo, "svc": svc, "cap": CaptureService(repo)}
    try:
        svc.close()
    except Exception:
        pass


def test_skew_includes_the_dump_time(env):
    res = env["cap"].capture_action_evidence("a1", "s_skew", device=FakeDevice(dump_s=0.08))
    assert res["hierarchy_dump_ms"] >= 70
    assert res["inter_modality_skew_ms"] >= 70
    assert env["repo"].get_capture(res["capture_id"]).hierarchy_dump_ms >= 70


def test_old_cached_dump_is_marked_stale(env):
    res = env["cap"].capture_action_evidence("a1", "s_stale", device=FakeDevice(cached_age_s=1.5))
    assert res["inter_modality_skew_ms"] >= 1400
    bundle = env["repo"].get_capture(res["capture_id"])
    assert bundle.hierarchy_status == "stale"
    assert bundle.raw_hierarchy is None


def test_fresh_fast_dump_is_available(env):
    dev = FakeDevice(dump_s=0.0)
    res = env["cap"].capture_action_evidence("a1", "s_fresh", device=dev)
    assert dev.last_requested_max_age_s == 0.0
    bundle = env["repo"].get_capture(res["capture_id"])
    assert bundle.hierarchy_status == "available"
    assert bundle.raw_hierarchy == XML


def test_real_phone_two_second_fresh_dump_within_c2_barrier_stays_available(env):
    # Option A: uiautomator dump takes ~2.4s on a real phone while C2 waits up to 10s.
    res = env["cap"].capture_action_evidence(
        "a1",
        "s_fresh_2400ms",
        target_element_id="com.example.app:id/btn_pay",
        stress_level=0.82,
        app_package="com.example.app",
        action_started_epoch_ms=1767139201000,
        action_completed_epoch_ms=1767139201350,
        observation={"gesture_type": "tap", "final_point": [512.0, 1410.0]},
        device=FakeDevice(simulated_fresh_s=2.4),
    )
    bundle = env["repo"].get_capture(res["capture_id"])
    assert bundle.hierarchy_status == "available"
    assert bundle.raw_hierarchy == XML
    assert bundle.target_element_id == "com.example.app:id/btn_pay"
    assert bundle.stress_level == pytest.approx(0.82)
    assert bundle.action_started_epoch_ms == 1767139201000
    assert bundle.action_completed_epoch_ms == 1767139201350
    assert bundle.observation["gesture_type"] == "tap"
    assert bundle.observation["final_point"] == [512.0, 1410.0]


def test_hung_fresh_dump_past_c2_ten_second_barrier_is_marked_stale(env):
    res = env["cap"].capture_action_evidence(
        "a1", "s_hung_11s", device=FakeDevice(simulated_fresh_s=11.0)
    )
    bundle = env["repo"].get_capture(res["capture_id"])
    assert bundle.hierarchy_status == "stale"
    assert bundle.raw_hierarchy is None


def test_captures_chain_to_their_previous_frame(env):
    cap, repo = env["cap"], env["repo"]
    ids = [cap.capture_action_evidence(f"act{i}", "s_chain", image_bytes_override=_png())["capture_id"]
           for i in range(3)]
    assert repo.get_capture(ids[0]).previous_capture_id is None
    assert repo.get_capture(ids[1]).previous_capture_id == ids[0]
    assert repo.get_capture(ids[2]).previous_capture_id == ids[1]
    assert repo.get_previous_capture(ids[2]).capture_id == ids[1]
    assert repo.get_previous_capture(ids[0]) is None


def test_sessions_are_never_paired_across(env):
    cap, repo = env["cap"], env["repo"]
    cap.capture_action_evidence("x1", "s_one", image_bytes_override=_png())
    other = cap.capture_action_evidence("y1", "s_two", image_bytes_override=_png())
    assert repo.get_capture(other["capture_id"]).previous_capture_id is None


def test_idempotent_retry_does_not_create_a_new_link(env):
    cap = env["cap"]
    first = cap.capture_action_evidence("dup", "s_dup", image_bytes_override=_png())
    again = cap.capture_action_evidence("dup", "s_dup", image_bytes_override=_png())
    assert again["status"] == "already_captured"
    assert again["capture_id"] == first["capture_id"]


def _bundle(cid, serial="emu-1", sha="a" * 64, path="x.png"):
    return CaptureBundle(capture_id=cid, width=10, height=10, image_sha256=sha,
                         artifact_path=path, device_serial=serial)


def test_previous_skips_placeholders_and_other_devices():
    caps = [
        _bundle("real_emu1"),
        _bundle("other_device", serial="phone-2"),
        _bundle("placeholder", sha="", path=""),
    ]
    assert previous_session_capture_id(caps, "emu-1") == "real_emu1"
    assert previous_session_capture_id(caps, "phone-2") == "other_device"
    assert previous_session_capture_id(caps, None) == "other_device"
    assert previous_session_capture_id([], "emu-1") is None


def test_old_database_gains_the_new_columns():
    root = Path(tempfile.mkdtemp(prefix="c3-test-migrate-"))
    db_path = root / "old.db"
    conn = sqlite3.connect(db_path)
    conn.execute("""CREATE TABLE captures (
        capture_id TEXT PRIMARY KEY, session_id TEXT, app_package TEXT, device_serial TEXT,
        image_path TEXT NOT NULL, image_sha256 TEXT NOT NULL, width INTEGER NOT NULL,
        height INTEGER NOT NULL, hierarchy_xml TEXT, hierarchy_status TEXT NOT NULL,
        inter_modality_skew_ms REAL, created_at TEXT NOT NULL)""")
    conn.commit()
    conn.close()
    DatabaseManager(db_path)
    conn = sqlite3.connect(db_path)
    cols = {row[1] for row in conn.execute("PRAGMA table_info(captures)")}
    conn.close()
    assert {"previous_capture_id", "hierarchy_dump_ms"} <= cols


class _FocusStub:
    """Answers `dumpsys` like Android 17 with Google Clock in front."""

    FOCUS = ("  mCurrentFocus=Window{14de4ca u0 com.google.android.deskclock/com.android.deskclock.DeskClock}\n"
             "  mFocusedApp=ActivityRecord{86858601 u0 com.google.android.deskclock/com.android.deskclock.DeskClock t29}\n")

    def __init__(self, displays=FOCUS, full=""):
        self.answers = {
            ("dumpsys", "window", "displays"): displays,
            ("dumpsys", "window"): full,
            ("dumpsys", "window", "windows"): "WINDOW MANAGER WINDOWS\n",
            ("dumpsys", "activity", "top"): "  ACTIVITY com.google.android.apps.nexuslauncher/.Launcher 1 pid=1\n",
        }

    def shell(self, *args):
        return self.answers[args]


def test_foreground_app_is_not_mistaken_for_the_launcher():
    from vision_oracle.services.capture_service import extract_foreground_package

    assert extract_foreground_package(_FocusStub()) == "com.google.android.deskclock"


def test_foreground_app_skips_the_screen_saved_at_the_last_anr():
    from vision_oracle.services.capture_service import extract_foreground_package

    full = ("  mCurrentFocus=Window{1 u0 com.old.frozen/com.old.frozen.Main}\n"
            "WINDOW MANAGER DISPLAY CONTENTS (dumpsys window displays)\n" + _FocusStub.FOCUS)
    assert extract_foreground_package(_FocusStub(displays="", full=full)) == "com.google.android.deskclock"


def test_foreground_app_behind_the_notification_shade():
    from vision_oracle.services.capture_service import extract_foreground_package

    shade = "  mCurrentFocus=Window{2 u0 NotificationShade}\n" + _FocusStub.FOCUS.splitlines()[1]
    assert extract_foreground_package(_FocusStub(displays=shade)) == "com.google.android.deskclock"
