"""The four components as one run: what each hands over has to arrive at the next one."""
import json
import time
from dataclasses import replace

import pytest

import heart_pipeline  # noqa: F401  puts the components on sys.path
from attribution_engine import EnvironmentAttributionEngine
from bridge.hierarchy import UiElement
from bridge.oracle_client import OracleNotifier, observation
from core import contracts
from engine.app_session import practice
from heart_pipeline import finish as finish_module
from heart_pipeline import handover
from heart_pipeline.__main__ import main
from heart_pipeline.loop import _Oracle, walk_journey
from orchestrator import PerturbationOrchestrator

APP = "com.demo.shop"
BUTTONS = [("Offers", 300, 400, 200, 90), ("Cart", 700, 400, 200, 90)]


class RecordedSteps:
    """A model that copies the journey it is shown, as C4's checks require of a real one."""
    model = "copy"

    def __init__(self):
        self.prompts = []

    def generate(self, prompt):
        self.prompts.append(prompt)
        journey, _ = json.JSONDecoder().raw_decode(prompt[prompt.index('{\n  "events"'):])
        return json.dumps({"steps": [{"action": e["action"], "target": e["locator"]} for e in journey["events"]]})


@pytest.fixture
def orchestrator(tmp_path):
    made = PerturbationOrchestrator(log_path=str(tmp_path / "log.json"), force_simulation=True)
    yield made
    made.reset_all()


@pytest.fixture
def session():
    made = practice(BUTTONS, APP, sleep=lambda s: None)
    made.controller.timeline.run_id = "run1"
    return made


def crash(at_ms, exception="java.net.SocketTimeoutException"):
    """As C1's failure_reader returns it."""
    return {"kind": "CRASH", "exception": exception, "message": f"{exception}: timeout", "epoch_ms": at_ms,
            "frame": "Checkout.pay", "signature": f"{exception} @ Checkout.pay", "stack": [], "causes": [],
            "process_start_ms": None}


def run_with(orchestrator, session, tmp_path, monkeypatch, logged=(), **kw):
    monkeypatch.setattr(finish_module, "read_app_failures", lambda *a: list(logged))
    return finish_module.finish(orchestrator=orchestrator, timeline=session.controller.timeline, package=APP,
                                out_dir=tmp_path / "run", started_epoch_ms=0, log=lambda m: None, **kw)


def read(tmp_path, name):
    assert not name.startswith(str(tmp_path))      # relative, so the run's folder can be moved
    return (tmp_path / "run" / name).read_text(encoding="utf-8")


def after_last(session):
    last = session.controller.timeline.records[-1]
    return max(last.started_epoch_ms, last.completed_epoch_ms) + 1


def tap(session):
    return session.tap(session.next_target())


def test_a_crash_becomes_a_test_that_names_its_cause(orchestrator, session, tmp_path, monkeypatch):
    orchestrator.network.inject_latency(1850)
    tap(session), tap(session)
    records = session.controller.timeline.records
    at = records[-1].started_epoch_ms + 50
    records[-1] = replace(records[-1], completed_epoch_ms=at + 400)     # it crashed before the tap was over
    run = run_with(orchestrator, session, tmp_path, monkeypatch, [crash(at)], llm=RecordedSteps())
    [failure] = run["failures"]
    assert failure["attribution"]["primary_trigger"] == "LATENCY_INJECTED"
    assert failure["attribution"]["trigger_event_id"] in failure["perturbation_event_ids"]
    assert failure["c4"]["status"] == "dry_run" and failure["c4"]["steps"] == 2
    script = read(tmp_path, failure["c4"]["script_file"])
    compile(script, "synthesized_test.py", "exec")
    assert "Offers" in script and "Cart" in script
    journey = json.loads(read(tmp_path, failure["c4"]["journey_file"]))
    [hint] = journey["seed"]["perturbation_hints"]
    assert (hint["basis"], hint["stressor"], hint["step_index"]) == ("c1_attribution", "LATENCY_INJECTED", 1)
    assert hint["params"]["latency_ms"] == 1850
    assert (tmp_path / "run" / "heart_run.html").read_text(encoding="utf-8").count("LATENCY_INJECTED") >= 2


def test_the_journey_of_a_run_can_be_walked_again_with_the_same_fault(orchestrator, session, tmp_path, monkeypatch):
    orchestrator.network.inject_latency(1850)
    tap(session), tap(session)
    at = after_last(session)
    run = run_with(orchestrator, session, tmp_path, monkeypatch, [crash(at)], llm=RecordedSteps())
    journey = json.loads(read(tmp_path, run["failures"][0]["c4"]["journey_file"]))
    again = PerturbationOrchestrator(log_path=str(tmp_path / "again.json"), force_simulation=True)
    fresh = practice(BUTTONS, APP, sleep=lambda s: None)
    lines, in_effect, tap_it = [], [], fresh.tap
    monkeypatch.setattr(fresh, "tap", lambda target: in_effect.append(
        sum(e["action"] == "LATENCY_INJECTED" for e in again.logger.events)) or tap_it(target))
    walked = walk_journey(fresh, again, journey, APP, _Oracle(None, again, APP, None, "r", lines.append), lines.append)
    assert walked == {"targets_found": 2, "taps": 2}
    latency = [e for e in again.logger.events if e["action"] == "LATENCY_INJECTED" and e["parameters"]["latency_ms"]]
    assert [e["parameters"]["latency_ms"] for e in latency] == [1850]
    assert in_effect == [0, 1]      # switched on between the two taps, as in the first run


def test_without_a_model_the_journey_is_still_written(orchestrator, session, tmp_path, monkeypatch):
    tap(session)
    monkeypatch.setattr(finish_module, "ollama_with", lambda *a: (None, "Ollama is not running"))
    at = after_last(session)
    [failure] = run_with(orchestrator, session, tmp_path, monkeypatch, [crash(at)])["failures"]
    assert failure["c4"]["status"] == "journey_only" and "Ollama" in failure["c4"]["reason"]
    assert json.loads(read(tmp_path, failure["c4"]["journey_file"]))["steps"]


def test_a_visual_defect_reaches_c4_with_its_own_verdict_and_the_swipes(orchestrator, session, tmp_path, monkeypatch):
    from c4.c3_interface.contract import C3Verdict, ScreenshotEvidence
    from c4.c3_interface.inbox_client import inbox_path
    orchestrator.context.set_font_scale(1.3)
    tap(session)
    session.controller.dispatch.swipe = lambda path, duration_s, pre_delay: "curve"
    session.controller.swipe(500, 1600, 500, 600, label="scroll down")
    tap(session), tap(session)
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    stored = C3Verdict(schema_version="2.0.0", verdict_id="v1", session_id="run1", has_gui_defect=True,
                       defect_type="text_truncation", confidence=0.9,
                       screenshot=ScreenshotEvidence(path="s.png", width=1080, height=2400))
    inbox_path(inbox, "v1").write_text(stored.model_dump_json(), encoding="utf-8")
    verdict = {"decision": "defect_detected", "verdict_id": "v1",
               "primary_finding": {"type": "text_truncation", "element_ref": f"{APP}:id/title", "explanation": "cut off"},
               "metadata": {"c4_handover": {"inbox_verdict_path": str(inbox_path(inbox, "v1"))}}}
    clean = {"decision": "no_defect_detected"}
    llm = RecordedSteps()
    run = run_with(orchestrator, session, tmp_path, monkeypatch, verdicts=[(1, clean), (3, verdict), (4, verdict)], llm=llm)
    [failure] = run["failures"]
    assert failure["times"] == 2 and failure["action"] == 3
    assert failure["attribution"]["primary_trigger"] == "FONT_SCALE_CHANGED"
    trace = json.loads(read(tmp_path, failure["trace_file"]))
    assert [s["action"] for s in trace["steps"]] == ["tap", "swipe", "tap"]
    assert failure["c4"]["c3_status"] == "used" and "text_truncation" in llm.prompts[0]
    assert run["c3"] == {"screens": 3, "defect_detected": 2, "no_defect_detected": 1}


def test_a_failure_nothing_can_explain_gets_no_hint(orchestrator, session, tmp_path, monkeypatch):
    tap(session)
    at = after_last(session)
    [failure] = run_with(orchestrator, session, tmp_path, monkeypatch,
                         [crash(at)], llm=RecordedSteps())["failures"]
    # A socket timeout, and no network fault in the log: C4's own rules would still guess "network".
    assert failure["attribution"]["attribution_basis"] == "none"
    journey = json.loads(read(tmp_path, failure["c4"]["journey_file"]))
    assert journey["seed"]["perturbation_hints"] == []


def test_a_crash_that_also_happens_without_a_fault_is_not_blamed_on_one(orchestrator, session, tmp_path, monkeypatch):
    """From the first live run: TagDrop crashes on a tap, with memory pressure and without."""
    orchestrator.network.inject_latency(1850)
    tap(session)
    under_fault = int(time.time() * 1000)
    time.sleep(0.01)
    blamed = run_with(orchestrator, session, tmp_path, monkeypatch, [crash(under_fault)], llm=RecordedSteps())
    assert blamed["failures"][0]["attribution"]["primary_trigger"] == "LATENCY_INJECTED"
    orchestrator.reset_all()
    healthy = int(time.time() * 1000) + 10_000
    run = run_with(orchestrator, session, tmp_path, monkeypatch,
                   [crash(under_fault), crash(healthy)], llm=RecordedSteps())
    [failure] = run["failures"]
    assert (failure["times"], failure["times_without_fault"]) == (2, 1)
    assert failure["attribution"]["attribution_basis"] == "none"
    assert "LATENCY_INJECTED" in failure["attribution"]["root_cause_explanation"]
    contracts.AttributionReport.model_validate(
        json.loads((tmp_path / "run" / "attribution.json").read_text(encoding="utf-8")))


def test_a_crash_both_c1_and_c2_saw_is_one_failure(orchestrator, session):
    record = tap(session)
    record.faults.append({"kind": "crash", "detail": "FATAL EXCEPTION"})
    timeline = session.controller.timeline
    logged = handover.from_device_log([crash(record.completed_epoch_ms - 50)], timeline, APP)
    assert handover.from_touches(timeline, logged, APP) == []
    assert [f["type"] for f in handover.from_touches(timeline, [], APP)] == ["CRASH"]


def test_practice_run_from_the_command_line(tmp_path):
    lines = []
    assert main(["--package", APP, "--practice", "--profiles", "3g_network_drop", "--taps", "2",
                 "--out", str(tmp_path)], log=lines.append) == 0
    run = json.loads((tmp_path / "heart_run.json").read_text(encoding="utf-8"))
    assert run["live"] is False and run["c2"]["taps"] == 4 and run["failures"] == []
    assert "Practice run without a phone" in (tmp_path / "heart_run.html").read_text(encoding="utf-8")


def test_a_run_that_loses_the_phone_is_reported_as_cut_short(tmp_path, monkeypatch):
    from common.adb import NoDeviceError
    from heart_pipeline import loop

    def lost(session, *args, **kw):
        tap(session)
        raise NoDeviceError("device offline")
    monkeypatch.setattr(loop, "explore", lost)
    assert main(["--package", APP, "--practice", "--out", str(tmp_path)], log=lambda m: None) == 1
    run = json.loads((tmp_path / "heart_run.json").read_text(encoding="utf-8"))
    assert run["cut_short"] == "device offline" and run["c2"]["taps"] == 1
    assert "cut short" in (tmp_path / "heart_run.html").read_text(encoding="utf-8")


def test_events_in_effect_follow_the_log(orchestrator):
    assert orchestrator.event_ids_in_effect() == []
    orchestrator.network.inject_latency(900)
    orchestrator.interruption.send_sms_banner("code")
    by_id = {e["event_id"]: e["action"] for e in orchestrator.logger.events}
    assert len(by_id) == len(orchestrator.logger.events)
    now = int(time.time() * 1000)
    assert {by_id[i] for i in orchestrator.event_ids_in_effect(now)} == {"LATENCY_INJECTED", "SMS_NOTIFICATION_BANNER"}
    assert {by_id[i] for i in orchestrator.event_ids_in_effect(now + 60_000)} == {"LATENCY_INJECTED"}
    orchestrator.network.inject_latency(0)
    assert orchestrator.event_ids_in_effect(now + 60_000) == []


def test_every_attribution_basis_fits_the_published_contract(orchestrator):
    now = int(time.time() * 1000)
    events = [{"event_id": "c1-1-1", "epoch_ms": now - 8000, "category": "CONTEXT_ORIENTATION",
               "action": "ORIENTATION_CHANGED", "parameters": {"mode": "portrait"}, "status": "APPLIED"}]
    report = EnvironmentAttributionEngine().correlate(
        [{"id": "F1", "type": "NULLPOINTEREXCEPTION", "epoch_ms": now}], events)
    assert report["attributions"][0]["attribution_basis"] == "latent_lifecycle"
    contracts.AttributionReport.model_validate(report)


def test_arming_a_journey_ignores_what_c1_cannot_repeat(orchestrator):
    hints = [{"stressor": "network", "step_index": 2}, {"stressor": "SOMETHING_ELSE", "step_index": 0},
             {"stressor": "FONT_SCALE_CHANGED", "step_index": 1}]       # logged, but without its value
    result = orchestrator.arm_journey({"journey_id": "j", "seed": {"perturbation_hints": hints}})
    assert [(a["step"], a["action"]) for a in result["armed"]] == [("STEP_2", "latency")]
    assert result["ignored"] == ["SOMETHING_ELSE", "FONT_SCALE_CHANGED"]


def test_every_hint_action_names_a_stressor_that_exists(orchestrator):
    registry = orchestrator.get_action_registry()
    import inspect
    for action, defaults, names in orchestrator._HINT_ACTIONS.values():
        assert set(defaults) | set(names) <= set(inspect.signature(registry[action]).parameters)


def test_c2_tells_c3_the_locator_and_c1s_events(monkeypatch, session):
    sent = []

    class Answer:
        status = 202
        def __enter__(self): return self
        def __exit__(self, *a): return False

    monkeypatch.setattr("bridge.oracle_client.urllib.request.urlopen",
                        lambda req, timeout: sent.append(json.loads(req.data)) or Answer())
    record = tap(session)
    OracleNotifier("http://x", settle_ms=0, faults_in_effect=lambda at: [f"c1-{at}"])(record)
    assert sent[0]["perturbation_event_ids"] == [f"c1-{record.started_epoch_ms}"]
    assert sent[0]["observation"]["locator"] == {"text": "Offers"}


def test_c3s_trace_uses_the_attribute_c2_found_the_button_by():
    from types import SimpleNamespace
    from vision_oracle.services.c4_handover import build_c4_trace_payload
    icon = UiElement("Share", 10, 10, 50, 50, "", "", True, desc="Share")
    record = practice([("x", 1, 1, 50, 50)], sleep=lambda s: None).tap(icon)
    capture = SimpleNamespace(
        capture_id="cap_1", session_id="s", action_id="s-1", image_sha256="0", artifact_path="x.png",
        app_package=APP, device_serial=None, observation=observation(record), target_element_id="Share",
        action_completed_epoch_ms=record.completed_epoch_ms, stress_level=0.1,
        capture_completed_epoch_ms=record.completed_epoch_ms + 5, perturbation_event_ids=["c1-1-1"])
    trace = build_c4_trace_payload([capture], capture, SimpleNamespace(
        session_id="s", primary_finding=None, findings=[], verdict_id="v"))
    step = trace["steps"][0]
    assert step["content_desc"] == "Share" and "text" not in step
    assert step["perturbation_event_ids"] == trace["failure"]["perturbation_event_ids"] == ["c1-1-1"]


def test_c4s_command_line_keeps_the_early_steps_of_a_trace(tmp_path):
    from c4.cli import main as c4
    steps = [{"timestamp": 1_767_139_200 + n, "action": "tap", "text": f"b{n}"} for n in range(18)]
    (tmp_path / "t.json").write_text(json.dumps(
        {"trace_id": "t", "steps": steps, "failure": {"type": "ANR", "timestamp": 1_767_139_300}}), encoding="utf-8")
    assert c4(["journeys", "--telemetry", str(tmp_path / "t.json"), "--source", "trace", "--out", str(tmp_path / "j")]) == 0
    [name] = [p for p in (tmp_path / "j").glob("*.json") if p.name != "journeys_index.json"]
    assert len(json.loads(name.read_text(encoding="utf-8"))["steps"]) == 18


def test_a_stored_verdict_does_not_judge_the_screen_a_test_failed_on(tmp_path):
    from c4.c3_interface.contract import C3Verdict
    from c4.c3_interface.inbox_client import InboxC3Client, inbox_path
    stored = C3Verdict(schema_version="2.0.0", verdict_id="v1", session_id="s", has_gui_defect=True,
                       defect_type="missing_component", confidence=0.95)
    inbox_path(tmp_path, "v1").write_text(stored.model_dump_json(), encoding="utf-8")
    client = InboxC3Client(tmp_path, "v1")
    assert client.get_verdict("s", None).has_gui_defect and client.last_status == "used"
    assert not client.get_verdict("s", None, screenshot_path="failed.png").has_gui_defect
    assert client.last_status == "no_evidence"


def test_freezes_after_different_buttons_are_different_failures(orchestrator, session, tmp_path, monkeypatch):
    """C3 marks the whole screen for a freeze, so only the button tells two of them apart."""
    def frozen(n):
        return {"decision": "defect_detected", "verdict_id": f"v{n}", "primary_finding": {
            "type": "frozen_state", "bbox_xyxy": [0, 0, 1080, 2400], "source": "temporal_rule", "confidence": 0.96,
            "explanation": "The app did not answer for at least 3.0 s"}}
    first, second = session.buttons()[:2]
    session.tap(first)                              # this one freezes without any fault
    time.sleep(0.01)
    orchestrator.system.set_cpu_load(90)
    time.sleep(0.01)
    session.tap(second), session.tap(second)        # this one only under C1's load
    run = run_with(orchestrator, session, tmp_path, monkeypatch, verdicts=[(n, frozen(n)) for n in (1, 2, 3)])
    own, loaded = run["failures"]
    assert (own["times"], own["times_without_fault"], own["attribution"]["attribution_basis"]) == (1, 1, "none")
    assert (loaded["times"], loaded["times_without_fault"]) == (2, 0)
    assert loaded["attribution"]["primary_trigger"] == "CPU_LOAD_INJECTED"
    journey = json.loads(read(tmp_path, loaded["c4"]["journey_file"]))
    assert journey["seed"]["perturbation_hints"][0]["params"]["target_cpu_pct"] == 90
