"""
Full closed-loop Option A integration test: C2 -> C3 -> C4 (APK action trace to Appium script).

Verifies:
1. C2 ``OracleNotifier`` sends Option A metadata only (action_id, session_id, target_element_id,
   stress_level, app_package, device_serial, start/finish epoch_ms, observation with gesture_type
   and final_point) with a 10s barrier timeout.
2. C3 ``POST /api/oracle/trigger`` captures screenshot + fresh ``dump_hierarchy(max_age_s=0.0)``
   synchronously before replying 202, persists action metadata, runs async VLM + Arm B2 XML
   grounder (extracting Android ``resource-id``), and automatically delivers:
     - ``c4_inbox/<sha256(verdict_id)>.json`` (validated ``C3Verdict``)
     - ``c4_traces/<session_id>_latest_trace.json`` (``--source trace`` JSON)
3. C4 ``TelemetryIngestionService`` (``EventSource.TRACE``) + ``SessionizationService`` +
   ``InboxC3Client`` + ``SynthesisService`` ingests the exported trace with zero quarantined
   records, matches the ``C3Verdict`` by ``session_id`` automatically, and generates a
   compilable Appium Python regression script (``synthesized_test.py``).
"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parents[1]
for candidate in (
    REPO_ROOT,
    REPO_ROOT / "biometry",
    REPO_ROOT / "vision_oracle",
    REPO_ROOT / "component4" / "src",
):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

from bridge.oracle_client import OracleNotifier  # noqa: E402
from c4.c3_interface.inbox_client import InboxC3Client  # noqa: E402
from c4.config import TargetAppConfig  # noqa: E402
from c4.ingestion import TelemetryIngestionService  # noqa: E402
from c4.schemas import EventSource  # noqa: E402
from c4.sessionization import SessionizationService  # noqa: E402
from c4.sessionization.config import SessionizationConfig  # noqa: E402
from c4.synthesis.service import SynthesisService  # noqa: E402
from local_vision_oracle.engine import MockInferenceBackend, OracleEngine  # noqa: E402
from vision_oracle.server import create_app  # noqa: E402
from vision_oracle.contracts.v2 import JobState  # noqa: E402
from vision_oracle.persistence.db import DatabaseManager  # noqa: E402
from vision_oracle.persistence.repository import OracleRepository  # noqa: E402
from vision_oracle.services.oracle_service import OracleService, set_oracle_service  # noqa: E402


SCREEN_XML = """<hierarchy rotation="0">
  <node index="0" text="" resource-id="" class="android.widget.FrameLayout" package="com.demo.shop" bounds="[0,0][1080,2400]">
    <node index="0" text="Choose Service" resource-id="com.demo.shop:id/toolbar_title" class="android.widget.TextView" package="com.demo.shop" bounds="[80,96][620,180]" />
    <node index="1" text="nullnull" resource-id="com.demo.shop:id/service_title_row0" class="android.widget.TextView" package="com.demo.shop" bounds="[72,580][420,660]" />
  </node>
</hierarchy>"""


def _frame_png(step: int) -> bytes:
    img = Image.new("RGB", (1080, 2400), (248, 249, 252))
    draw = ImageDraw.Draw(img)
    if step == 3:
        # Distinct region change inside [72, 580, 420, 660] so S2 temporal veto keeps the new defect
        draw.rectangle([72, 580, 420, 660], fill=(220, 38, 38))
    else:
        draw.rectangle([80, 96 + step * 30, 500, 170 + step * 30], fill=(79, 70, 229))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class SequentialAdbStub:
    """Simulates live post-action screenshots and fresh 2.1s UIAutomator dumps."""

    def __init__(self, serial: str = "emulator-5554") -> None:
        self.serial = serial
        self.calls = 0
        self.max_ages: list[float] = []
        self._last_dump_mono: float | None = None

    def screencap(self, as_pil: bool = False):
        self.calls += 1
        raw = _frame_png(self.calls)
        return Image.open(io.BytesIO(raw)) if as_pil else raw

    def shell(self, *args):
        return "mCurrentFocus=Window{1 u0 com.demo.shop/com.demo.shop.MainActivity}"

    def dump_hierarchy(self, max_age_s: float = 0.0) -> str:
        self.max_ages.append(max_age_s)
        # Simulate a real-phone 2.1s post-screenshot fresh dump without slowing the unit test
        self._last_dump_mono = time.monotonic() + 2.1
        return SCREEN_XML

    @property
    def last_dump_monotonic(self) -> float | None:
        return self._last_dump_mono


class SequencedOracleBackend(MockInferenceBackend):
    """Returns clean verdicts for steps 1-2 and a data_binding_null defect on step 3."""

    def __init__(self) -> None:
        super().__init__(simulated_latency_ms=1)
        self.step = 0

    def generate(self, messages, image: Image.Image, **kwargs) -> str:
        self.step += 1
        if self.step < 3:
            return json.dumps({
                "has_defect": False,
                "defect_type": "none",
                "confidence": 0.97,
                "bounding_box": None,
                "affected_element_id": None,
                "explanation": "Clean screen rendering without visual or functional defects.",
            })
        # Normalized [0..1000] box [ymin, xmin, ymax, xmax] over [72, 580, 420, 660] on 1080x2400 -> [242, 67, 275, 389]
        return json.dumps({
            "has_defect": True,
            "defect_type": "data_binding_null",
            "bounding_box": [242, 67, 275, 389],
            "confidence": 0.96,
            "explanation": "Placeholder text 'nullnull' rendered in service list item.",
        })


@dataclass
class C2ActionStub:
    target_element_id: str
    x: float
    y: float
    stress_s: float
    gesture_type: str = "tap"
    delay_s: float = 0.12
    ui_delay_ms: float = 45.0
    responded: bool = True
    rage_taps: int = 0
    hit_flag: bool = True
    cognitive_state: str = "elevated"
    contended: bool = False
    error_px: float = 9.5


class DeterministicSynthesisLLM:
    """Stubs Ollama Qwen3 during test synthesis while exercising real StepParser + AppiumScriptGenerator."""

    def __init__(self, expected_steps: list[dict]) -> None:
        self.expected_steps = expected_steps
        self.prompts: list[str] = []

    def generate(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return json.dumps({"steps": self.expected_steps})


def test_option_a_c2_to_c3_to_c4_end_to_end_trace_and_appium_synthesis():
    root = Path(tempfile.mkdtemp(prefix="heart-e2e-opt-a-"))
    repo = OracleRepository(DatabaseManager(root / "oracle.db"), root / "artifacts")
    svc = OracleService(OracleEngine(backend=SequencedOracleBackend()), repo)
    set_oracle_service(svc)
    app = create_app()
    adb_stub = SequentialAdbStub(serial="emulator-5554")

    try:
        with TestClient(app) as http_client:
            def _post_via_testclient(req, timeout):
                assert timeout == 10.0
                resp = http_client.post(
                    "/api/oracle/trigger",
                    content=req.data,
                    headers={"Content-Type": "application/json"},
                )

                class _Wrap:
                    status = resp.status_code
                    body = resp.json()
                    def __enter__(self): return self
                    def __exit__(self, *a): return False

                return _Wrap()

            session_id = "e2e_apk_shop_01"
            notifier = OracleNotifier(
                "http://127.0.0.1:8003",
                session_id=session_id,
                settle_ms=0,
                device_serial="emulator-5554",
                app_package="com.demo.shop",
                include_observation=True,
            )

            actions = [
                C2ActionStub("com.demo.shop:id/nav_services", 270.0, 2210.0, 0.35, gesture_type="tap"),
                C2ActionStub("service_list_scroll", 540.0, 900.0, 0.62, gesture_type="swipe"),
                C2ActionStub("Choose Service", 310.0, 620.0, 0.88, gesture_type="rage_burst", rage_taps=2),
            ]

            with (
                patch("vision_oracle.services.capture_service.AdbDevice.resolve_serial", return_value="emulator-5554"),
                patch("vision_oracle.services.capture_service.AdbDevice", return_value=adb_stub),
                patch("bridge.oracle_client.urllib.request.urlopen", side_effect=_post_via_testclient),
            ):
                for act in actions:
                    assert notifier(act) is True

            assert notifier.sent == 3 and notifier.failed == 0
            # Option A: C3 requested fresh dump (max_age_s=0.0) on all 3 triggers
            assert adb_stub.max_ages == [0.0, 0.0, 0.0]

            # Wait for C3 async job worker to finish all 3 jobs
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                jobs = repo.list_recent_jobs(limit=10)
                if len(jobs) == 3 and all(j["state"] == JobState.COMPLETED.value for j in jobs):
                    break
                time.sleep(0.05)

            jobs = repo.list_recent_jobs(limit=10)
            assert len(jobs) == 3
            assert all(j["state"] == JobState.COMPLETED.value for j in jobs)

            # Verify step 3 verdict grounded to Android resource-id and exported to C4
            cap3 = repo.get_capture_by_action(f"{session_id}-0003", session_id=session_id)
            assert cap3 is not None
            assert cap3.hierarchy_status == "available"  # 2.1s fresh dump was NOT discarded!
            assert cap3.observation["gesture_type"] == "rage_burst"
            assert cap3.observation["final_point"] == [310.0, 620.0]

            verdict3 = repo.get_verdict_by_capture(cap3.capture_id)
            assert verdict3 is not None
            assert verdict3.decision.value == "defect_detected"
            assert verdict3.primary_finding is not None
            assert verdict3.primary_finding.type == "data_binding_null"
            assert verdict3.primary_finding.element_ref == "com.demo.shop:id/service_title_row0"

            c4_ho = verdict3.metadata.get("c4_handover")
            assert c4_ho is not None and c4_ho["status"] == "delivered"

            inbox_dir = root / "c4_inbox"
            trace_file = Path(c4_ho["latest_trace_path"])
            assert trace_file.is_file()

            # --- Component 4 Real Ingestion + Sessionization + C3 Inbox Matching + Appium Synthesis ---
            report = TelemetryIngestionService().parse_file_report(trace_file, EventSource.TRACE)
            assert len(report.quarantined) == 0
            journeys = SessionizationService(SessionizationConfig(max_actions=30)).process(report.events)
            assert len(journeys) == 1
            journey = journeys[0]
            assert journey.session_id == session_id
            assert journey.metadata["reproducible"] is True
            assert [e.action for e in journey.events] == ["tap", "scroll", "tap"]
            assert journey.events[0].locator == {"resource_id": "com.demo.shop:id/nav_services"}
            assert journey.events[2].locator == {"text": "Choose Service"}
            assert journey.failure.attributes["app_package"] == "com.demo.shop"

            c3_inbox_client = InboxC3Client(inbox_dir)
            llm = DeterministicSynthesisLLM([
                {"action": "tap", "target": {"resource_id": "com.demo.shop:id/nav_services"}},
                {"action": "scroll", "target": {"text": "service_list_scroll"}},
                {"action": "tap", "target": {"text": "Choose Service"}},
            ])
            synth_service = SynthesisService(
                llm=llm,
                c3_client=c3_inbox_client,
                use_c3=True,
                target=TargetAppConfig(
                    package="com.demo.shop",
                    activity=".MainActivity",
                    udid="emulator-5554",
                ),
            )
            synth_res = synth_service.synthesize(journey)
            assert synth_res.status == "generated", synth_res.reason
            assert synth_res.c3_used is True
            assert synth_res.c3_status == "used"
            assert synth_res.c3_verdict is not None
            assert synth_res.c3_verdict.defect_type == "data_binding_null"
            assert synth_res.script is not None
            compile(synth_res.script, "synthesized_test.py", "exec")
            assert "com.demo.shop:id/nav_services" in synth_res.script
            assert "data_binding_null" in llm.prompts[0]
    finally:
        svc.close()
