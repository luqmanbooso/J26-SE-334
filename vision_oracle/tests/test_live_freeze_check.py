"""A screen is frozen only if the app stopped answering and the screen stayed the same."""

from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from vision_oracle.contracts.v2 import AnalysisDecision, CaptureBundle
from vision_oracle.services.liveness import check_frozen
from vision_oracle.tests.test_temporal_consistency import _make_oracle_service, _make_service_verdict

SCREEN = Image.new("RGB", (360, 640), (240, 240, 240))
OTHER = SCREEN.copy()
ImageDraw.Draw(OTHER).rectangle([20, 60, 340, 400], fill=(30, 30, 30))


@pytest.fixture
def check(tmp_path):
    service, repo = _make_oracle_service(tmp_path)

    def run(signal, blocked_ms, after=SCREEN, first=False, has_defect=False, own=None):
        for name, image in (("before", SCREEN), ("after", after)):
            image.save(tmp_path / f"{name}.png")
        common = dict(session_id="s", width=360, height=640)
        repo.save_capture(CaptureBundle(capture_id="before", action_id="a1", image_sha256="a",
                                        artifact_path=str(tmp_path / "before.png"), **common))
        capture = CaptureBundle(capture_id="after", action_id="a2", image_sha256="b", target_element_id="Refresh",
                                artifact_path=str(tmp_path / "after.png"),
                                previous_capture_id=None if first else "before",
                                observation={"app_signal": signal, "response_ms": blocked_ms},
                                freeze_check=own, **common)
        repo.save_capture(capture)
        capture = repo.get_capture("after")
        box = [20, 60, 340, 400] if has_defect else None
        verdict = _make_service_verdict(capture, has_defect=has_defect, p_defect=0.9 if has_defect else 0.1, box_xyxy=box)
        return service._apply_freeze_check(capture, after, verdict)

    yield run
    service.close()


def phone(reply, later=SCREEN):
    return SimpleNamespace(shell=lambda *a: reply, screencap=lambda as_pil: later)


@pytest.mark.parametrize("reply, later, frozen", [
    ("1798893614249 1798893617260\n", SCREEN, True),
    ("1798893614249 1798893614420\n", SCREEN, False),  # answers at once
    ("1798893614249 1798893617260\n", OTHER, False),   # busy, but still drawing
])
def test_c3_asks_the_app_itself(reply, later, frozen):
    assert check_frozen(phone(reply, later), "com.heart.demoevents", SCREEN)["frozen"] is frozen


@pytest.mark.parametrize("package, reply", [
    ("com.x; reboot", "1798893614249 1798893617260"), (None, ""), ("com.heart.demoevents", "date: bad format")])
def test_no_answer_to_the_question_is_not_a_freeze(package, reply):
    assert check_frozen(phone(reply), package, SCREEN) is None


def test_c3_check_counts_even_when_c2_saw_a_smooth_app(check):
    """The first live run: the button's press animation was drawn, so C2 reported "smooth"."""
    out = check("smooth", 197.4, own={"source": "c3_alive_check", "blocked_s": 3.01, "frozen": True})
    assert out.primary_finding.type == "frozen_state"
    assert "at least 3.0 s" in out.primary_finding.explanation


def test_blocked_app_with_unchanged_screen_is_frozen_and_c4_will_not_heal_it(check):
    from c4.c3_interface.normalize import normalize_verdict
    from c4.healing.models import HealingConfig
    from c4.healing.policy import c3_blocks_healing

    out = check("frozen", 6200.0)
    assert out.decision == AnalysisDecision.DEFECT_DETECTED
    assert out.primary_finding.type == "frozen_state"
    assert out.primary_finding.source == "temporal_rule"
    assert "6.2 s" in out.primary_finding.explanation
    assert c3_blocks_healing(normalize_verdict(out.to_c4_verdict()), HealingConfig())


@pytest.mark.parametrize("signal", ["quiet", "smooth", "slow", "missed", None])
def test_unchanged_screen_of_an_app_that_answers_is_not_frozen(check, signal):
    out = check(signal, 6200.0)
    assert out.decision == AnalysisDecision.NO_DEFECT_DETECTED
    assert "freeze_check" not in out.metadata


@pytest.mark.parametrize("case", [
    dict(blocked_ms=900.0),                 # a short hiccup
    dict(blocked_ms=None),
    dict(blocked_ms=6200.0, after=OTHER),   # it recovered and moved on
    dict(blocked_ms=6200.0, first=True),    # nothing to compare with
])
def test_one_sign_alone_is_recorded_but_not_reported(check, case):
    out = check("frozen", **case)
    assert out.decision == AnalysisDecision.NO_DEFECT_DETECTED
    assert out.metadata["freeze_check"]["frozen"] is False


def test_the_models_own_finding_is_kept(check):
    out = check("frozen", 6200.0, has_defect=True)
    assert [f.type for f in out.findings][0] == "frozen_state"
    assert len(out.findings) == 2


def test_desktop_run_reports_a_frozen_app_too(fake_phone, monkeypatch, tmp_path):
    from common.adb import AdbDevice
    from local_vision_oracle.engine import MockInferenceBackend, OracleEngine
    from vision_oracle.persistence.db import DatabaseManager
    from vision_oracle.persistence.repository import OracleRepository
    from vision_oracle.services.oracle_service import OracleService

    monkeypatch.setattr(AdbDevice, "shell", lambda *a, **k: "1798893614249 1798893617260\n")
    service = OracleService(
        engine=OracleEngine(backend=MockInferenceBackend(), engine_descriptor="mock"),
        repository=OracleRepository(DatabaseManager(tmp_path / "o.db"), artifacts_dir=tmp_path / "artifacts"))
    try:
        result = service.evaluate_device(serial=fake_phone, session_id="desk", action_id="a1",
                                         target_element_id="Refresh", app_package="com.heart.demoevents")
    finally:
        service.close()
    assert result["verdict_v2"]["primary_finding"]["type"] == "frozen_state"
    assert result["oracle_result"]["verdict"]["defect_type"] == "frozen_state"
