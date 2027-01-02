"""The desktop app's own pipeline loop, run for real without a window, a phone or C3's weights."""
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import heart_pipeline  # noqa: F401  puts the components on sys.path

app = pytest.importorskip("heart_desktop_app")
APP = "com.demo.shop"


@pytest.fixture
def window(tmp_path, monkeypatch):
    from heart_pipeline import finish
    from orchestrator import PerturbationOrchestrator
    monkeypatch.setattr(app, "ROOT_DIR", str(tmp_path))
    monkeypatch.setattr(app.time, "sleep", lambda s: None)
    monkeypatch.setattr(app.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0, stdout="", stderr=""))
    monkeypatch.setattr(finish, "ollama_with", lambda *a: (None, "no model in this test"))
    # The chart is C2's own and has its tests; here it would overwrite the one of the last real run.
    monkeypatch.setitem(__import__("sys").modules, "results.generate_clean_timelines",
                        SimpleNamespace(plot_live_pipeline_timeline=lambda *a, **k: None))
    self = MagicMock()
    self.orchestrator = PerturbationOrchestrator(log_path=str(tmp_path / "log.json"), force_simulation=True)
    self.adb = SimpleNamespace(is_simulated=True, device_id=None)
    self.app_selector.get.return_value = APP
    self._orig_w, self._orig_h, self._bio_stress, self._e2e_pipeline_active = 1080, 2400, 0.0, True
    self._reports_catalog, self._wait_for_fault.return_value = {}, True
    self.lines = []
    self._append_log.side_effect = self.lines.append
    self._ui_call.side_effect = lambda call: call()
    self.ENV_PROFILES = {name: {"name": name} for name in (
        "Compound Multi-Factor Chaos", "3G Cellular Network Drop", "High CPU Starvation (95%)",
        "Thermal Overheat & 3% Battery", "Aggressive OS Interruption Storm", "Nominal Baseline (Clean Reset)")}

    def apply(name):
        self.orchestrator.reset_all()
        if not name.startswith("Nominal"):
            self.orchestrator.network.inject_latency(1200)
    self._apply_env_profile.side_effect = apply
    yield self
    self.orchestrator.reset_all()


def run(window, tmp_path):
    WORKER(window)
    assert not [line for line in window.lines if "ERROR" in line or "hand-over" in line], window.lines
    [folder] = (tmp_path / "results" / "runs").iterdir()
    return json.loads((folder / "heart_run.json").read_text(encoding="utf-8")), folder


WORKER = next(cls for cls in vars(app).values()
              if isinstance(cls, type) and "_e2e_pipeline_worker" in vars(cls))._e2e_pipeline_worker


def test_a_defect_of_c3_goes_through_c1_to_c4(window, tmp_path, monkeypatch):
    asked = []

    def evaluate_device(**kw):
        asked.append(kw)
        found = len(asked) == 5
        return {"verdict_v2": {"decision": "defect_detected" if found else "no_defect_detected", "verdict_id": "v5",
                               "primary_finding": {"type": "unrendered_asset", "element_ref": f"{APP}:id/photo",
                                                   "explanation": "the photo is missing", "confidence": 0.9} if found else None}}
    monkeypatch.setattr(app, "VISION_ORACLE_AVAILABLE", True)
    monkeypatch.setattr(app, "get_oracle_service", lambda: SimpleNamespace(evaluate_device=evaluate_device), raising=False)
    summary, folder = run(window, tmp_path)
    assert len(asked) == 18
    assert asked[0]["observation"]["locator"] == {"text": "Navigation Tab 1"}
    assert asked[4]["perturbation_event_ids"] and asked[17]["perturbation_event_ids"] == []      # last: no fault
    assert summary["c3"] == {"screens": 18, "defect_detected": 1, "no_defect_detected": 17}
    [failure] = summary["failures"]
    assert failure["action"] == 5 and failure["attribution"]["primary_trigger"] == "LATENCY_INJECTED"
    journey = json.loads((folder / failure["c4"]["journey_file"]).read_text(encoding="utf-8"))
    assert journey["action_count"] == 5 and journey["seed"]["perturbation_hints"][0]["params"]["latency_ms"] == 1200


def test_a_c3_that_fails_is_counted_as_an_error_not_as_clean(window, tmp_path, monkeypatch):
    def broken():
        raise FileNotFoundError("no weights")
    monkeypatch.setattr(app, "VISION_ORACLE_AVAILABLE", True)
    monkeypatch.setattr(app, "get_oracle_service", broken, raising=False)
    summary, _ = run(window, tmp_path)
    assert summary["c3"] == {"screens": 18, "error": 18} and summary["failures"] == []
