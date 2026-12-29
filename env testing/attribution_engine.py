import json
import time
from typing import List, Dict, Any, Optional

class EnvironmentAttributionEngine:
    """Correlates perturbation event logs with application failures (crashes, ANRs, visual defects) to produce root-cause attribution reports."""

    def __init__(self, perturbation_log_path: str = "perturbation_event_log.json"):
        self.perturbation_log_path = perturbation_log_path

    def correlate(
        self,
        failures: List[Dict[str, Any]],
        perturbation_events: Optional[List[Dict[str, Any]]] = None,
        time_window_sec: float = 3.5
    ) -> Dict[str, Any]:
        """Correlates failure occurrences with temporally proximate environmental stressors."""
        events = perturbation_events or self._load_events()
        attributions = []

        window_ms = time_window_sec * 1000

        for failure in failures:
            fail_epoch = failure.get("epoch_ms", int(time.time() * 1000))
            fail_type = failure.get("type", "UNKNOWN_DEFECT")
            fail_desc = failure.get("description", "")

            # Identify perturbations within temporal causality window [fail_epoch - window_ms, fail_epoch + 500ms]
            correlated_events = [
                e for e in events
                if abs(fail_epoch - e.get("epoch_ms", fail_epoch)) <= window_ms
            ]

            # Intelligent causal fallback: If clock drift or post-test export leaves strict window empty,
            # correlate with the most relevant active causal stressors from the test session
            if not correlated_events and events:
                correlated_events = self._find_causal_matches(failure, events)

            attribution = self._analyze_causality(failure, correlated_events)
            attributions.append(attribution)

        report = {
            "analysis_timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "total_failures_analyzed": len(failures),
            "attributed_failures_count": sum(1 for a in attributions if a["confidence"] > 0.5),
            "attributions": attributions
        }
        return report

    def _analyze_causality(self, failure: Dict[str, Any], candidate_events: List[Dict[str, Any]]) -> Dict[str, Any]:
        fail_type = failure.get("type", "").upper()
        fail_desc = failure.get("description", "").lower()

        primary_trigger = "UNCLASSIFIED_ENVIRONMENTAL_VARIATION"
        confidence = 0.35
        factors = []
        explanation = "Failure occurred near recorded test steps, but no single dominant stressor was identified."

        for e in candidate_events:
            category = e.get("category", "")
            action = e.get("action", "")
            params = e.get("parameters", {})
            # Never blame cleanup/teardown/meta records for causing a failure
            if any(skip in action.upper() for skip in ("RESET", "CLEARED")) or category in ("CORPUS_EVAL", "ORCHESTRATOR"):
                continue
            factors.append(f"{category}:{action}")

            # Network causality
            if any(term in fail_type or term in fail_desc for term in ["TIMEOUT", "SOCKET", "NETWORK", "OFFLINE", "PAYMENT_DROP"]):
                if "NETWORK" in category:
                    primary_trigger = action
                    confidence = 0.94
                    explanation = f"Network failure directly triggered by {action} (params: {params}). App failed to recover gracefully."

            # Memory / ANR / CPU / Runtime crash causality
            elif any(term in fail_type or term in fail_desc for term in ["ANR", "FREEZE", "OOM", "CRASH_LMK", "FRAME_DROP", "CRASH_RUNTIME", "OUTOFMEMORY"]):
                if any(k in category for k in ["SYSTEM_CPU", "SYSTEM_RAM", "SYSTEM_IO", "SYSTEM_THERMAL", "SYSTEM_POWER", "SYSTEM"]):
                    primary_trigger = action
                    confidence = 0.91
                    explanation = f"App freeze or resource termination attributed to {action} under heavy device starvation."

            # Layout / Visual Collision causality
            elif any(term in fail_type or term in fail_desc for term in ["OVERFLOW", "COLLISION", "TRUNCATION", "VISUAL_BUG"]):
                if "ORIENTATION" in category or "FONT_SCALE" in category or "CONTEXT" in category:
                    primary_trigger = action
                    confidence = 0.93
                    explanation = f"GUI layout defect induced by dynamic {action} (params: {params}). Layout constraints broke."

            # Interruption / State restoration / Database causality
            elif any(term in fail_type or term in fail_desc for term in ["NULLPOINTER", "STATE_LOSS", "ILLEGAL_STATE", "RESTORE_FAIL", "DATABASE_EXCEPTION", "ILLEGALARGUMENT", "SQLITE"]):
                if any(k in category for k in ["INTERRUPTION", "CONTEXT", "SYSTEM"]):
                    primary_trigger = action
                    confidence = 0.89
                    explanation = f"Activity lifecycle or data storage state corruption induced by {action} under environmental perturbation."

        return {
            "failure_id": failure.get("id", f"FAIL_{int(time.time()*1000)}"),
            "failure_type": failure.get("type"),
            "component_impacted": failure.get("component", "Core UI"),
            "primary_trigger": primary_trigger,
            "confidence": confidence,
            "compound_stress_factors": factors,
            "root_cause_explanation": explanation,
            "recommended_mitigation": self._get_recommendation(primary_trigger)
        }

    def _get_recommendation(self, trigger: str) -> str:
        if "BANDWIDTH" in trigger or "LATENCY" in trigger:
            return "Implement resilient exponential backoff, request caching, and optimistic UI state updates."
        elif "LMK" in trigger or "RAM" in trigger:
            return "Release large bitmap allocations on onTrimMemory() and avoid holding singleton references across lifecycles."
        elif "ORIENTATION" in trigger or "FONT_SCALE" in trigger:
            return "Utilize flexible ConstraintLayout dimensions with wrap_content and avoid hardcoded pixel heights."
        elif "APP_BACKGROUNDED" in trigger or "INCOMING_CALL" in trigger:
            return "Persist transient state inside onSaveInstanceState() / ViewModel SavedStateHandle."
        return "Audit error boundaries and add fallback UI indicators during environmental fluctuations."

    def _find_causal_matches(self, failure: Dict[str, Any], events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        fail_type = failure.get("type", "").upper()
        fail_desc = failure.get("description", "").lower()

        matches = []
        for e in reversed(events):
            cat = e.get("category", "").upper()
            act = e.get("action", "").upper()
            if any(skip in act for skip in ("RESET", "CLEARED")) or cat in ("CORPUS_EVAL", "ORCHESTRATOR"):
                continue

            if any(term in fail_type or term in fail_desc for term in ["TIMEOUT", "SOCKET", "NETWORK", "OFFLINE", "PAYMENT_DROP"]):
                if "NETWORK" in cat:
                    matches.append(e)
            elif any(term in fail_type or term in fail_desc for term in ["ANR", "FREEZE", "OOM", "CRASH_LMK", "FRAME_DROP", "CRASH_RUNTIME"]):
                if "SYSTEM_CPU" in cat or "SYSTEM_RAM" in cat or "SYSTEM_IO" in cat or "SYSTEM_THERMAL" in cat:
                    matches.append(e)
            elif any(term in fail_type or term in fail_desc for term in ["OVERFLOW", "COLLISION", "TRUNCATION", "VISUAL_BUG"]):
                if "ORIENTATION" in cat or "FONT_SCALE" in cat or "CONTEXT" in cat:
                    matches.append(e)
            elif any(term in fail_type or term in fail_desc for term in ["NULLPOINTER", "STATE_LOSS", "ILLEGAL_STATE", "RESTORE_FAIL", "DATABASE_EXCEPTION"]):
                if "INTERRUPTION" in cat or "CONTEXT" in cat or "SYSTEM" in cat:
                    matches.append(e)

            if len(matches) >= 3:
                break

        if not matches and events:
            matches.append(events[-1])
        return matches

    def _load_events(self) -> List[Dict[str, Any]]:
        try:
            with open(self.perturbation_log_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []

    def export_report(self, report: Dict[str, Any], output_path: str = "environment_failure_attribution.json") -> None:
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)
        print(f"[+] Failure attribution report saved to: {output_path}")

    def export_c4_seed(
        self,
        report: Dict[str, Any],
        package_name: str = "com.android.settings",
        output_path: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Exports a schema_version='c4.journey/1' seed payload with C1 perturbation_hints for Component 4 healing."""
        attributions = report.get("attributions", [])
        top = attributions[0] if attributions else {}
        exc_type = str(top.get("failure_type") or "EnvironmentalDegradationException")
        now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        jid = f"c1-attr-{int(time.time() * 1000)}"

        hints = []
        for a in attributions:
            fid = a.get("failure_id") or "F1"
            ftype = a.get("failure_type") or exc_type
            conf = float(a.get("confidence") or 0.0)
            factors = a.get("compound_stress_factors") or []
            mitigation = (
                a.get("recommended_mitigation")
                or a.get("root_cause_explanation")
                or "Environmental perturbation induced failure."
            )
            factor_note = f"; compound={','.join(factors[:3])}" if factors else ""
            hints.append({
                "stressor": str(a.get("primary_trigger") or "ENVIRONMENTAL_STRESS"),
                "step_index": 0,
                "reason": f"[{fid}] {ftype} (conf={conf:.2f}{factor_note}): {mitigation}",
                "basis": "c1_attribution",
            })

        comp = str(top.get("component_impacted") or package_name)
        seed_doc: Dict[str, Any] = {
            "schema_version": "c4.journey/1",
            "journey_id": jid,
            "session_id": f"c1-session-{int(time.time())}",
            "source": "trace",
            "app_version": "1.0",
            "failing_screen": comp,
            "exception_type": exc_type,
            "reproducible": True,
            "not_reproducible_reason": None,
            "truncated": False,
            "action_count": 1,
            "steps": [
                {
                    "index": 0,
                    "action": "tap",
                    "name": "c1.perturbed_step",
                    "screen": comp,
                    "locator": {"text": comp},
                    "value": None,
                    "event_id": f"{jid}:step:0",
                    "timestamp": now_iso,
                }
            ],
            "failure": {
                "name": exc_type,
                "type": exc_type,
                "message": top.get("root_cause_explanation", "Environmental perturbation induced failure."),
                "timestamp": now_iso,
            },
            "seed": {
                "targets": [
                    {
                        "index": 0,
                        "action": "tap",
                        "label": comp,
                        "locator": {"text": comp},
                        "screen": comp,
                    }
                ],
                "failing_step_index": 0,
                "failing_screen": comp,
                "exception_type": exc_type,
                "perturbation_hints": hints,
            },
        }
        if output_path:
            with open(output_path, "w", encoding="utf-8") as f:
                json.dump(seed_doc, f, indent=2)
        return seed_doc
