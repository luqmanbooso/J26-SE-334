"""
Automatic C2 + C3 -> C4 handover exporter (IF-C3-to-C4).

When Component 3 confirms a non-vetoed defect on an action-linked capture:
1. Writes the validated ``C3Verdict`` atomically into ``c4_inbox/<sha256(verdict_id)>.json``
   (matching ``c4.c3_interface.inbox_client.inbox_path`` so ``InboxC3Client`` auto-matches
   by ``session_id``).
2. Reconstructs the chronological C2 action sequence up to the failing capture from
   ``OracleRepository`` and exports a deterministic ``--source trace`` JSON record into
   ``c4_traces/<session_id>_latest_trace.json`` (and a per-verdict immutable copy) so
   Component 4 can immediately ingest the trace, create a ``FailureJourney``, and
   synthesize a replayable Appium Python regression test (``synthesized_test.py``).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import os
import re
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from vision_oracle.contracts.v2 import AnalysisDecision, CaptureBundle, VerdictEnvelopeV2
from vision_oracle.persistence.repository import OracleRepository

logger = logging.getLogger("vision_oracle.c4_handover")

_RESOURCE_ID_RE = re.compile(r"^[a-zA-Z0-9_.]+:id/[a-zA-Z0-9_.-]+$|^id/[a-zA-Z0-9_.-]+$")

# C2 observation fields copied onto each trace step. The first group is what C2's
# OracleNotifier sends now; the second is its earlier naming, which captures
# already stored in the database still use.
_OBSERVATION_STEP_KEYS = (
    "schema_version",
    "final_point",  # {"x": ..., "y": ...} now, [x, y] in older captures
    "hit",
    "repeat_taps",
    "cognitive_state",
    "app_signal",
    "response_ms",
    "hit_flag",
    "rage_taps",
    "ui_delay_ms",
    "error_px",
)


def _safe_slug(value: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_.-]+", "_", (value or "").strip())
    return cleaned.strip("_") or "session"


def _epoch_ms_to_iso(epoch_ms: int) -> str:
    ts = dt.datetime.fromtimestamp(epoch_ms / 1000.0, tz=dt.timezone.utc)
    return ts.strftime("%Y-%m-%dT%H:%M:%S.") + f"{int(epoch_ms % 1000):03d}Z"


def _parse_iso_to_epoch_ms(iso_str: Optional[str]) -> Optional[int]:
    if not iso_str:
        return None
    text = iso_str.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = dt.datetime.fromisoformat(text)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return int(round(parsed.timestamp() * 1000.0))
    except ValueError:
        return None


def _canonical_c4_action(gesture_type: Optional[str]) -> str:
    raw = (gesture_type or "tap").strip().lower()
    if raw in {"swipe", "scroll", "drag", "fling", "pan"}:
        return "scroll"
    if raw in {"back", "navigate_back", "press_back"}:
        return "back"
    if raw in {"input", "type", "text", "enter_text"}:
        return "input"
    if raw in {"navigate", "open"}:
        return "navigate"
    return "tap"


def _atomic_write_text(target: Path, content: str) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.parent / f".{target.name}.tmp_{uuid.uuid4().hex[:8]}"
    try:
        tmp.write_text(content, encoding="utf-8")
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    return target


def c4_inbox_verdict_path(inbox_dir: Path, verdict_id: str) -> Path:
    """Matches ``c4.c3_interface.inbox_client.inbox_path``."""
    digest = hashlib.sha256(verdict_id.encode("utf-8")).hexdigest()
    return Path(inbox_dir) / f"{digest}.json"


def enrich_verdict_with_capture_context(
    capture: CaptureBundle,
    verdict_v2: VerdictEnvelopeV2,
) -> VerdictEnvelopeV2:
    """Copies C2 action metadata from ``CaptureBundle`` onto ``verdict_v2.metadata``."""
    meta = dict(verdict_v2.metadata)
    if capture.action_id and "action_id" not in meta:
        meta["action_id"] = capture.action_id
    if capture.target_element_id and not meta.get("target_element_id"):
        meta["target_element_id"] = capture.target_element_id
    if capture.app_package and not meta.get("app_package"):
        meta["app_package"] = capture.app_package
    if capture.device_serial and not meta.get("device_serial"):
        meta["device_serial"] = capture.device_serial
    if capture.stress_level is not None and "stress_level" not in meta:
        meta["stress_level"] = capture.stress_level
    if capture.action_started_epoch_ms is not None and "action_started_epoch_ms" not in meta:
        meta["action_started_epoch_ms"] = capture.action_started_epoch_ms
    if capture.action_completed_epoch_ms is not None and "action_completed_epoch_ms" not in meta:
        meta["action_completed_epoch_ms"] = capture.action_completed_epoch_ms
    if capture.observation is not None and "c2_observation" not in meta:
        meta["c2_observation"] = capture.observation
    if capture.perturbation_event_ids and "perturbation_event_ids" not in meta:
        meta["perturbation_event_ids"] = capture.perturbation_event_ids
    return verdict_v2.model_copy(update={"metadata": meta})


def build_c4_trace_payload(
    session_captures: List[CaptureBundle],
    failing_capture: CaptureBundle,
    verdict_v2: VerdictEnvelopeV2,
) -> Dict[str, Any]:
    """Builds a C4 ``--source trace`` JSON object from chronological session captures."""
    session_id = verdict_v2.session_id or failing_capture.session_id or "live_session"
    primary = verdict_v2.primary_finding or (verdict_v2.findings[0] if verdict_v2.findings else None)

    ordered: List[CaptureBundle] = []
    seen_ids = set()
    for cap in session_captures:
        if not cap.image_sha256 or not cap.artifact_path:
            continue
        if cap.capture_id in seen_ids:
            continue
        seen_ids.add(cap.capture_id)
        ordered.append(cap)
        if cap.capture_id == failing_capture.capture_id:
            break
    if failing_capture.capture_id not in seen_ids:
        ordered.append(failing_capture)

    steps: List[Dict[str, Any]] = []
    last_epoch_ms = 0
    app_pkg: Optional[str] = failing_capture.app_package
    device_serial: Optional[str] = failing_capture.device_serial

    for idx, cap in enumerate(ordered):
        if cap.app_package:
            app_pkg = cap.app_package
        if cap.device_serial:
            device_serial = cap.device_serial

        obs = cap.observation if isinstance(cap.observation, dict) else {}
        gesture_type = obs.get("gesture_type")
        c4_action = _canonical_c4_action(str(gesture_type) if gesture_type else None)

        raw_epoch_ms = (
            cap.action_completed_epoch_ms
            or cap.action_started_epoch_ms
            or cap.capture_started_epoch_ms
            or cap.capture_completed_epoch_ms
            or _parse_iso_to_epoch_ms(cap.timestamp_utc)
            or 1767139200000
        )
        step_epoch_ms = max(int(raw_epoch_ms), last_epoch_ms + 10)
        last_epoch_ms = step_epoch_ms

        target = (cap.target_element_id or "").strip()
        if not target and cap.capture_id == failing_capture.capture_id and primary and primary.element_ref:
            target = primary.element_ref.strip()

        step: Dict[str, Any] = {
            "timestamp": _epoch_ms_to_iso(step_epoch_ms),
            "action": c4_action,
            "name": target or cap.action_id or f"step_{idx + 1}",
        }
        locator = obs.get("locator")
        if locator is not None:
            # C2 says which attribute its label came from: the text, the description or the id.
            step.update({str(key): str(value) for key, value in locator.items()})
        elif target:
            if _RESOURCE_ID_RE.match(target):
                step["resource_id"] = target
            else:
                step["text"] = target

        if cap.action_id:
            step["action_id"] = cap.action_id
        step["capture_id"] = cap.capture_id
        if cap.stress_level is not None:
            step["stress_level"] = cap.stress_level
        if gesture_type:
            step["gesture_type"] = gesture_type
        if getattr(cap, "perturbation_event_ids", None):
            step["perturbation_event_ids"] = list(cap.perturbation_event_ids)
        for key in _OBSERVATION_STEP_KEYS:
            if obs.get(key) is not None:
                step[key] = obs[key]
        steps.append(step)

    defect_type = primary.type if primary else "other_defect"
    element_ref = (primary.element_ref if primary else None) or failing_capture.target_element_id
    explanation = (
        primary.explanation
        if primary
        else "Visual defect detected by Component 3 frozen vision oracle."
    )
    failure_epoch_ms = max(
        last_epoch_ms + 10,
        int(failing_capture.capture_completed_epoch_ms or (last_epoch_ms + 10)),
    )

    payload: Dict[str, Any] = {
        "trace_id": session_id,
        "steps": steps,
        "failure": {
            "type": f"C3VisualDefect:{defect_type}",
            "message": (
                f"{explanation} "
                f"[verdict_id={verdict_v2.verdict_id}, element={element_ref or 'unmapped'}]"
            ),
            "timestamp": _epoch_ms_to_iso(failure_epoch_ms),
            "verdict_id": verdict_v2.verdict_id,
            "capture_id": failing_capture.capture_id,
            "action_id": failing_capture.action_id,
            "defect_type": defect_type,
            "element_ref": element_ref,
            "bbox_xyxy": primary.bbox_xyxy if primary else None,
            "confidence": primary.confidence if primary else None,
            "perturbation_event_ids": list(getattr(failing_capture, "perturbation_event_ids", None) or []),
        },
    }
    if payload["failure"]["perturbation_event_ids"]:
        # C4 keeps only the message in its journey and its prompt
        payload["failure"]["message"] += (
            " Active C1 fault: " + "; ".join(payload["failure"]["perturbation_event_ids"])
        )
    if app_pkg:
        payload["app_package"] = app_pkg
    if device_serial:
        payload["device"] = device_serial
    return payload


def deliver_defect_to_c4(
    repo: OracleRepository,
    capture: CaptureBundle,
    verdict_v2: VerdictEnvelopeV2,
    inbox_dir: Optional[Path] = None,
    traces_dir: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    """Atomically exports ``C3Verdict`` to ``c4_inbox`` and step trace to ``c4_traces``."""
    if verdict_v2.decision != AnalysisDecision.DEFECT_DETECTED:
        return None

    results_root = repo.artifacts_dir.parent
    resolved_inbox = Path(inbox_dir) if inbox_dir is not None else (results_root / "c4_inbox")
    resolved_traces = Path(traces_dir) if traces_dir is not None else (results_root / "c4_traces")

    c4_verdict_obj = verdict_v2.to_c4_verdict(schema_version="2.0.0")
    verdict_path = c4_inbox_verdict_path(resolved_inbox, verdict_v2.verdict_id)
    _atomic_write_text(verdict_path, c4_verdict_obj.model_dump_json(indent=2))

    trace_path: Optional[Path] = None
    latest_trace_path: Optional[Path] = None
    step_count = 0

    has_action_chain = bool(
        capture.action_id
        or capture.target_element_id
        or capture.observation
    )
    session_id = verdict_v2.session_id or capture.session_id or "live_session"
    session_captures = repo.list_session_captures(session_id) if session_id else [capture]
    if has_action_chain or any(c.action_id for c in session_captures):
        trace_payload = build_c4_trace_payload(session_captures, capture, verdict_v2)
        step_count = len(trace_payload.get("steps", []))
        trace_json = json.dumps(trace_payload, indent=2) + "\n"
        slug_session = _safe_slug(session_id)
        slug_verdict = _safe_slug(verdict_v2.verdict_id)
        trace_path = _atomic_write_text(
            resolved_traces / f"{slug_session}_{slug_verdict}_trace.json",
            trace_json,
        )
        latest_trace_path = _atomic_write_text(
            resolved_traces / f"{slug_session}_latest_trace.json",
            trace_json,
        )

    return {
        "status": "delivered",
        "verdict_id": verdict_v2.verdict_id,
        "trace_id": session_id,
        "inbox_verdict_path": str(verdict_path),
        "trace_path": str(trace_path) if trace_path else None,
        "latest_trace_path": str(latest_trace_path) if latest_trace_path else None,
        "step_count": step_count,
    }
