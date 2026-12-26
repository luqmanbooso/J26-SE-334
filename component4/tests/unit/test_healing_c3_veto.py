"""A confident C3 finding that the element is missing blocks a locator repair."""

import json
from types import SimpleNamespace

import pytest

from c4.c3_interface.contract import C3Verdict
from c4.config import TargetAppConfig
from c4.execution.models import ExecutionResult, ExecutionStatus, FailureInfo, FailureKind
from c4.healing.engine import HealingEngine
from c4.healing.models import HealingConfig, HealingDecision, HealingStatus
from c4.healing.policy import c3_blocks_healing
from c4.healing.semantic import LexicalEmbedder
from c4.healing.service import HealingService
from c4.pipeline import Pipeline
from c4.synthesis.service import SynthesisResult

SCRIPT = (
    "from appium.webdriver.common.appiumby import AppiumBy\n\n\n"
    "def step_0(driver) -> None:\n"
    "    driver.find_element(AppiumBy.ID, 'com.example:id/pay').click()\n"
)


def _verdict(defect="missing_component", confidence=0.9, has_defect=True):
    return C3Verdict(schema_version="1.0", verdict_id="v", session_id="s", has_gui_defect=has_defect,
                     defect_type=defect if has_defect else None, confidence=confidence)


@pytest.mark.parametrize("verdict,expected", [
    (None, False),
    (_verdict(), True),
    (_verdict("frozen_state", 0.8), True),
    (_verdict(confidence=0.79), False),
    (_verdict("component_overlap"), False),
    (_verdict("text_truncation"), False),
    (_verdict(has_defect=False), False),
    (C3Verdict(schema_version="1.0", verdict_id="v", has_gui_defect=None, confidence=0.99), False),
])
def test_only_a_confident_missing_component_or_frozen_screen_blocks_healing(verdict, expected) -> None:
    assert c3_blocks_healing(verdict, HealingConfig(embedder="lexical")) is expected


def test_the_veto_confidence_is_configurable_and_validated() -> None:
    assert c3_blocks_healing(_verdict(confidence=0.6), HealingConfig(embedder="lexical", c3_veto_confidence=0.5))
    assert not c3_blocks_healing(_verdict(confidence=0.9), HealingConfig(embedder="lexical", c3_veto_confidence=1.0))
    with pytest.raises(ValueError):
        HealingConfig(embedder="lexical", c3_veto_confidence=1.5)


class _CountingEngine(HealingEngine):
    def __init__(self):
        super().__init__(HealingConfig(embedder="lexical"), LexicalEmbedder())
        self.calls = 0

    def heal(self, *args, **kwargs):
        self.calls += 1
        return HealingDecision(status=HealingStatus.REFUSED_LOW_CONFIDENCE, step_index=0, action="tap",
                               original_locator={}, embedder="lexical", threshold=0.5, latency_ms=0.0)


class _NeverRun:
    def execute(self, *args, **kwargs):
        raise AssertionError("a vetoed repair must not be re-run")


def _failure(kind, tmp_path):
    page = tmp_path / "page.xml"
    page.write_text("<hierarchy><node class='android.widget.FrameLayout' bounds='[0,0][10,10]'/></hierarchy>", encoding="utf-8")
    return ExecutionResult(run_id="r", journey_id="j", status=ExecutionStatus.FAILED,
                           started_at="2026-01-01T00:00:00Z", elapsed_seconds=0.0,
                           failure=FailureInfo(step_index=0, action="tap", kind=kind, page_source_path=str(page)))


def _synthesis():
    return SynthesisResult(journey_id="j", status="generated", steps=[], script=SCRIPT, attempts=[],
                           c3_used=False, prompt_version="t", model=None, elapsed_seconds=0.0)


def test_the_service_refuses_without_trying_a_repair_and_records_why(tmp_path) -> None:
    engine = _CountingEngine()
    service = HealingService(engine, _NeverRun())

    outcome = service.heal_and_rerun(_synthesis(), _failure(FailureKind.LOCATOR_NOT_FOUND, tmp_path),
                                     tmp_path / "run", "j", c3_verdict=_verdict())

    decision = outcome.rounds[0].decision
    assert outcome.final_status == "refused" and outcome.versions == [] and engine.calls == 0
    assert decision.status is HealingStatus.REFUSED_VISUAL_DEFECT and decision.healed_script is None
    assert decision.original_locator == {"by": "ID", "value": "com.example:id/pay"} and decision.action == "tap"
    assert "missing_component" in decision.reason and "0.90" in decision.reason
    report = json.loads((tmp_path / "run" / "healing_report.json").read_text(encoding="utf-8"))
    assert report["final_status"] == "refused"


@pytest.mark.parametrize("verdict", [None, _verdict(confidence=0.5), _verdict("component_overlap"), _verdict(has_defect=False)])
def test_other_verdicts_leave_the_normal_repair_path_untouched(tmp_path, verdict) -> None:
    engine = _CountingEngine()
    service = HealingService(engine, _NeverRun())

    outcome = service.heal_and_rerun(_synthesis(), _failure(FailureKind.LOCATOR_NOT_FOUND, tmp_path),
                                     tmp_path / "run", "j", c3_verdict=verdict)

    assert engine.calls == 1 and outcome.final_status == "refused"
    assert outcome.rounds[0].decision.status is HealingStatus.REFUSED_LOW_CONFIDENCE


def test_a_non_locator_failure_is_still_not_applicable_whatever_c3_says(tmp_path) -> None:
    service = HealingService(_CountingEngine(), _NeverRun())
    outcome = service.heal_and_rerun(_synthesis(), _failure(FailureKind.INFRASTRUCTURE, tmp_path),
                                     tmp_path / "run", "j", c3_verdict=_verdict())
    assert outcome.final_status == "not_applicable" and outcome.rounds == []


class _Healer:
    def __init__(self):
        self.seen = []

    def heal_and_rerun(self, *args, **kwargs):
        from c4.healing.service import HealingOutcome
        self.seen.append(kwargs)
        return HealingOutcome(final_status="refused")


class _Execution:
    def execute(self, *args, **kwargs):
        return ExecutionResult(run_id="journey", journey_id="journey", status=ExecutionStatus.FAILED,
                               started_at="2026-01-01T00:00:00Z", elapsed_seconds=0.0,
                               failure=FailureInfo(kind=FailureKind.LOCATOR_NOT_FOUND))


class _Synth:
    def synthesize(self, journey):
        return _synthesis().model_copy(update={"journey_id": "journey"})


def _run_pipeline(monkeypatch, tmp_path, handoff, *, c3_strict=False, return_details=False):
    healer = _Healer()
    pipeline = Pipeline(object(), TargetAppConfig(package="p", activity=".A"),
                        ingestion=SimpleNamespace(parse_file=lambda *a: ["e"]),
                        sessionization=SimpleNamespace(process=lambda events: [SimpleNamespace(journey_id="journey", session_id="s")]),
                        synthesis=_Synth(), execution=_Execution(), healer=healer, use_c3=False,
                        c3_strict=c3_strict)
    monkeypatch.setattr(Pipeline, "_c3_execution_handoff", lambda self, *a, **k: handoff)
    records = pipeline.run("t.json", tmp_path / "runs")
    if return_details:
        return healer.seen, records
    return healer.seen[0]


def test_the_pipeline_passes_the_failure_screen_verdict_to_healing_when_c3_was_used(monkeypatch, tmp_path) -> None:
    verdict = _verdict()
    assert _run_pipeline(monkeypatch, tmp_path, (verdict, "used"))["c3_verdict"] is verdict


@pytest.mark.parametrize("handoff", [None, (_verdict(), "unavailable"), (_verdict(), "no_evidence")])
def test_the_pipeline_passes_nothing_when_c3_gave_no_real_evidence(monkeypatch, tmp_path, handoff) -> None:
    assert _run_pipeline(monkeypatch, tmp_path, handoff)["c3_verdict"] is None


@pytest.mark.parametrize(
    "handoff,expected_c3_status",
    [
        (None, "no_evidence"),
        ((_verdict(), "unavailable"), "unavailable"),
        ((_verdict(), "invalid"), "invalid"),
        ((_verdict(has_defect=False), "no_evidence"), "no_evidence"),
    ],
)
def test_strict_pipeline_does_not_heal_without_a_valid_failure_screen_verdict(
    monkeypatch, tmp_path, handoff, expected_c3_status
) -> None:
    seen, records = _run_pipeline(
        monkeypatch, tmp_path, handoff, c3_strict=True, return_details=True
    )

    assert seen == []
    assert records[0].status == "error"
    assert records[0].c3_status == expected_c3_status
    assert records[0].healing is None


def test_a_vetoed_run_still_records_the_synthesized_version_like_every_other_refusal(tmp_path) -> None:
    from c4.store.repository import TestRepository

    repository = TestRepository(tmp_path / "repository")
    service = HealingService(_CountingEngine(), _NeverRun(), repository=repository)

    outcome = service.heal_and_rerun(_synthesis(), _failure(FailureKind.LOCATOR_NOT_FOUND, tmp_path),
                                     tmp_path / "run", "j", c3_verdict=_verdict())

    assert outcome.final_status == "refused" and outcome.versions == [1]
    assert [entry["reason"] for entry in repository.history("j")] == ["synthesized"]


def test_a_script_that_does_not_parse_is_still_refused_not_crashed(tmp_path) -> None:
    broken = _synthesis().model_copy(update={"script": "def step_0(driver:\n"})
    service = HealingService(_CountingEngine(), _NeverRun())

    outcome = service.heal_and_rerun(broken, _failure(FailureKind.LOCATOR_NOT_FOUND, tmp_path),
                                     tmp_path / "run", "j", c3_verdict=_verdict())

    decision = outcome.rounds[0].decision
    assert outcome.final_status == "refused" and decision.original_locator == {} and decision.action is None


class _SynthWithEvidence:
    """Synthesis already saw a confident missing component on the reported screen."""

    def synthesize(self, journey):
        return _synthesis().model_copy(update={"journey_id": "journey", "c3_verdict": _verdict(), "c3_status": "used"})


def test_the_generation_time_verdict_never_blocks_a_repair_of_the_failure_screen(monkeypatch, tmp_path) -> None:
    healer = _Healer()
    pipeline = Pipeline(object(), TargetAppConfig(package="p", activity=".A"),
                        ingestion=SimpleNamespace(parse_file=lambda *a: ["e"]),
                        sessionization=SimpleNamespace(process=lambda events: [SimpleNamespace(journey_id="journey", session_id="s")]),
                        synthesis=_SynthWithEvidence(), execution=_Execution(), healer=healer, use_c3=False)
    monkeypatch.setattr(Pipeline, "_c3_execution_handoff", lambda self, *a, **k: None)

    pipeline.run("t.json", tmp_path / "runs")

    assert healer.seen[0]["c3_verdict"] is None
