"""What a run found, in the terms of the component that gets it next.

C1, C2 and C3 each see failures in their own way: an exception in the device log, a fault seen
after a tap, a screen that looks wrong. Here they become one list, C1 says which perturbation can
have caused each, and every distinct one becomes a trace that C4 can import.
"""
from attribution_engine import EnvironmentAttributionEngine
from core.failure_reader import to_attribution_input
from engine.store import to_trace

# C3's defect types in the words C1's engine classifies by. A type that is missing here says nothing
# about a cause in the environment, and C1 then leaves it unexplained.
_C3_AS_C1 = {
    "component_overlap": "VISUAL_BUG",
    "text_truncation": "VISUAL_BUG",
    "broken_layout": "VISUAL_BUG",
    "suspected_unresponsive": "FREEZE",
    "frozen_state": "FREEZE",
    "unrendered_asset": "NETWORK",
}
# C1 reads a crash's time from the log, C2 notices it when the tap is over.
_SAME_FAILURE_MS = 10_000


def _action_before(timeline, epoch_ms):
    """How many actions had begun when this happened."""
    return sum(1 for r in timeline.records
               if r.started_epoch_ms is not None and r.started_epoch_ms <= epoch_ms)


def from_device_log(logged, timeline, package):
    """Crashes and ANRs as C1's failure_reader returns them."""
    found = []
    for raw, record in zip(logged, to_attribution_input(logged, package)):
        found.append({
            "source": "c1_device_log", "type": raw["exception"] if raw["kind"] == "CRASH" else raw["kind"],
            "message": raw["message"], "epoch_ms": raw["epoch_ms"], "key": raw["signature"],
            "action": _action_before(timeline, raw["epoch_ms"]), "for_c1": record})
    return found


def from_touches(timeline, already, package):
    """Faults C2 saw after an action and the device log did not show."""
    found = []
    for n, record in enumerate(timeline.records, start=1):
        for fault in record.faults:
            when = record.completed_epoch_ms
            if any(abs(f["epoch_ms"] - when) < _SAME_FAILURE_MS for f in already):
                continue
            kind = fault["kind"].upper()
            found.append({
                "source": "c2_fault_monitor", "type": kind, "message": fault["detail"], "epoch_ms": when,
                "key": f"{kind} @ {record.target_element_id}", "action": n,
                "for_c1": {"id": f"{package}#touch{n}", "type": "CRASH_RUNTIME" if kind == "CRASH" else kind,
                           "description": fault["detail"], "component": package, "epoch_ms": when}})
    return found


def from_verdict(verdict, action, epoch_ms, touched=None):
    """C3's `verdict_v2`, or None if it does not report a defect. `touched` is the button of the action."""
    if verdict.get("decision") != "defect_detected":
        return None
    finding = verdict.get("primary_finding") or (verdict.get("findings") or [{}])[0]
    kind = str(finding.get("type") or "other_defect")
    element = finding.get("element_ref")
    # A freeze covers the whole screen: only the button tells one from another.
    where = element or (touched if kind == "frozen_state" else None) or finding.get("bbox_xyxy")
    return {
        "source": "c3_vision_oracle", "type": f"C3VisualDefect:{kind}",
        "message": finding.get("explanation") or kind, "epoch_ms": epoch_ms,
        "key": f"{kind} @ {where}", "action": action,
        "verdict_id": verdict.get("verdict_id"), "confidence": finding.get("confidence"),
        "bbox_xyxy": finding.get("bbox_xyxy"), "element_ref": element,
        "for_c1": {"id": verdict.get("verdict_id"), "type": _C3_AS_C1.get(kind, "C3_DEFECT"),
                   "description": kind, "component": element or "screen", "epoch_ms": epoch_ms}}


def distinct(failures):
    """Each failure once, at its first time: a test for the tenth repeat adds nothing."""
    first = {}
    for failure in sorted(failures, key=lambda f: f["epoch_ms"]):
        known = first.setdefault(failure["key"], {**failure, "times": 0, "seen_at_ms": []})
        known["times"] += 1
        known["seen_at_ms"].append(failure["epoch_ms"])
    return list(first.values())


def explain(failures, events):
    """C1's attribution of each failure, and the perturbations that were in effect. In place.

    A run has a part without faults. C1's engine judges one failure at a time and cannot use it: a
    failure that also happened there does not need the perturbation the engine would name."""
    engine = EnvironmentAttributionEngine()
    report = engine.correlate([f["for_c1"] for f in failures], events)
    for failure, attribution in zip(failures, report["attributions"]):
        without = sum(1 for at in failure["seen_at_ms"] if not engine.events_in_effect(events, at))
        failure["times_without_fault"] = without
        if without and attribution["attribution_basis"] != "none":
            attribution.update(
                root_cause_explanation=f"It does not need the environment: it also happened {without} time(s) with no "
                                       f"perturbation in effect. By type alone C1 would have named "
                                       f"{attribution['primary_trigger']}.",
                primary_trigger=engine.UNCLASSIFIED, confidence=0.35, attribution_basis="none",
                trigger_event_id=None, trigger_parameters={},
                recommended_mitigation="Look for the cause in the app's own code.")
        failure["attribution"] = attribution
        failure["perturbation_event_ids"] = [
            e["event_id"] for e in engine.events_in_effect(events, failure["epoch_ms"]) if e.get("event_id")]
    report["attributed_failures_count"] = sum(a["confidence"] > 0.5 for a in report["attributions"])
    return report


def trace_for(failure, number, timeline, package):
    """C4's trace of the actions that led to a failure, with the environment it happened in."""
    last = max(0, failure["action"] - 1)
    # A step carries the time it was over. An app can crash before that, and C4, which goes by time,
    # would then drop the very step that crashed it.
    over = [r.completed_epoch_ms for r in timeline.records[:failure["action"]] if r.completed_epoch_ms]
    trace = to_trace(timeline, package, until=failure["action"], failure={
        "type": failure["type"], "message": failure["message"],
        "timestamp": max([failure["epoch_ms"], *over]),
        "perturbation_event_ids": failure["perturbation_event_ids"]})
    trace["trace_id"] = f"{timeline.run_id}-f{number}"
    # The steps are the actions that were performed, so the index can be lower than the action's.
    trace["failure"]["perturbation_hints"] = EnvironmentAttributionEngine.journey_hints(
        [failure["attribution"]], step_index=min(last, max(0, len(trace["steps"]) - 1)))
    return trace
