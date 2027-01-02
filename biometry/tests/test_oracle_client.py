"""IF-C2-to-C3 producer side: the trigger fires correctly and never breaks the loop."""
import json

import pytest

from bridge.oracle_client import OracleNotifier, new_session_id
from engine.controller import AdaptiveFeedbackController
from models.cognitive import StaticStress
from simulation.simulator import BiometricSimulator

TARGET = {"id": "btn_submit", "x": 540, "y": 1200, "width": 300, "height": 120}


class StubProbe:
    def read_signature(self):
        return "s"
    def observe(self, before=None):
        class Obs:
            ui_delay_ms = 12.0; changed = True; contended = False
            consecutive_unchanged = 0
        return Obs()
    def provocation(self, obs):
        return 0.0


def build(notify):
    return AdaptiveFeedbackController(
        simulator=BiometricSimulator(seed=7),
        cognitive=StaticStress(0.9),            # high stress -> bursts occur
        probe=StubProbe(),
        dispatch=lambda x, y, d=0.0: None,
        notify=notify,
        clock=iter(range(10 ** 6)).__next__,
    )


def test_one_trigger_per_action_even_with_bursts():
    calls = []
    c = build(notify=calls.append)
    timeline = c.run([TARGET] * 40)
    assert len(calls) == 40                      # bursts never double-fire
    assert any(r.rage_taps for r in timeline.records), "reseed: no burst seen"


def test_notifier_posts_the_agreed_payload_after_settling():
    sent, slept = [], []

    class FakeResp:
        status = 202
        def __enter__(self): return self
        def __exit__(self, *a): return False

    n = OracleNotifier("http://oracle:8000/", session_id="t", settle_ms=200,
                       sleep=slept.append, device_serial="SER123")
    import bridge.oracle_client as oc
    orig = oc.urllib.request.urlopen
    oc.urllib.request.urlopen = lambda req, timeout: (sent.append(req), FakeResp())[1]
    try:
        record = build(notify=None).act(TARGET)
        assert n(record) is True
    finally:
        oc.urllib.request.urlopen = orig

    assert n.url == "http://oracle:8000/api/oracle/trigger"
    assert slept == [0.2]                        # the settle wait, in seconds
    body = json.loads(sent[0].data.decode())
    assert set(body) == {"action_id", "session_id", "target_element_id",
                         "stress_level", "delay_ms", "device_serial", "app_package",
                         "action_started_epoch_ms", "action_completed_epoch_ms",
                         "observation"}
    assert body["stress_level"] == 0.9
    assert body["delay_ms"] == 200
    assert body["target_element_id"] == "btn_submit"


def test_the_trigger_waits_for_a_capture_that_takes_seconds():
    assert OracleNotifier("http://c3").timeout_s >= 8


def test_two_runs_with_the_same_settings_do_not_share_action_ids():
    a, b = new_session_id("live-default-1"), new_session_id("live-default-1")
    assert a != b and a.startswith("live-default-1-")


def test_a_dead_oracle_never_breaks_the_loop():
    n = OracleNotifier("http://127.0.0.1:1", settle_ms=0, timeout_s=0.05)
    c = build(notify=n)
    timeline = c.run([TARGET] * 5)               # must not raise
    assert len(timeline.records) == 5
    assert n.failed == 5 and n.sent == 0


@pytest.mark.parametrize("gesture", ["tap", "swipe"])
def test_c3s_endpoint_takes_the_gesture_and_its_final_point(monkeypatch, gesture):
    """Through C3's own route and model; only its screen capture is replaced."""
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    routes = pytest.importorskip("vision_oracle.api.routes_trigger")
    got = []
    monkeypatch.setattr(routes.CaptureService, "__init__", lambda self: None)
    monkeypatch.setattr(routes.CaptureService, "capture_action_evidence",
                        lambda self, **kw: got.append(kw) or {"capture_id": "c", "job_id": "j"})
    app = FastAPI()
    app.include_router(routes.router)
    client = TestClient(app)

    class Response:
        def __init__(self, r): self.status = r.status_code
        def __enter__(self): return self
        def __exit__(self, *a): return False

    monkeypatch.setattr("bridge.oracle_client.urllib.request.urlopen", lambda req, timeout: Response(
        client.post("/api/oracle/trigger", content=req.data, headers={"Content-Type": "application/json"})))

    class Dispatch:
        def __call__(self, x, y, d=0.0): pass
        def swipe(self, path, duration_s, d): return "curve"

    controller = build(notify=None)
    controller.dispatch = Dispatch()
    controller.notify = OracleNotifier("http://c3", session_id="s", settle_ms=0, app_package="com.shop")
    r = (controller.act(TARGET) if gesture == "tap"
         else controller.swipe(540, 1800, 540, 900, label="list"))
    assert controller.notify.sent == 1
    seen = got[0]
    assert seen["app_package"] == "com.shop"
    assert seen["action_completed_epoch_ms"] >= seen["action_started_epoch_ms"] - 5000
    assert seen["observation"]["gesture_type"] == gesture
    end = (r.x, r.y) if gesture == "tap" else (r.end_x, r.end_y)
    assert seen["observation"]["final_point"] == {"x": end[0], "y": end[1]}
