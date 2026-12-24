import json
import time
from typing import List, Dict, Any, Optional

class EnvironmentAttributionEngine:
    """Correlates perturbation event logs with application failures (crashes, ANRs, visual defects) to produce root-cause attribution reports."""

    UNCLASSIFIED = "UNCLASSIFIED_ENVIRONMENTAL_VARIATION"
    # Bookkeeping and observations of the app, never causes of a failure.
    NON_CAUSAL_CATEGORIES = ("CORPUS_EVAL", "ORCHESTRATOR", "SCHEDULER", "APP_TELEMETRY")
    POST_FAILURE_TOLERANCE_MS = 500
    ACTIVE_STRESSOR_DISCOUNT = 0.9
    # Parameters meaning "this stressor was switched off" rather than applied.
    _OFF_PARAMS = (("latency_ms", 0), ("loss_pct", 0), ("active", False), ("target_cpu_pct", 0),
                   ("ram_pct", 0), ("force_idle", False), ("dark_mode", False),
                   ("mode", "normal"), ("enabled", False))

    def __init__(self, perturbation_log_path: str = "perturbation_event_log.json"):
        self.perturbation_log_path = perturbation_log_path

    @staticmethod
    def _failure_epoch_ms(failure: Dict[str, Any]) -> int:
        """Failure time from epoch_ms, failure_timestamp (epoch s) or a 'YYYY-MM-DD HH:MM:SS' / ISO
        timestamp (local time); falls back to now only when none is given or parseable."""
        if failure.get("epoch_ms") is not None:
            return int(failure["epoch_ms"])
        if failure.get("failure_timestamp") is not None:
            try:
                return int(float(failure["failure_timestamp"]) * 1000)
            except (TypeError, ValueError):
                pass
        ts = failure.get("timestamp")
        if isinstance(ts, (int, float)):
            return int(ts * 1000) if ts < 1e11 else int(ts)
        if isinstance(ts, str) and ts.strip():
            from datetime import datetime
            raw = ts.strip().replace("Z", "+00:00")
            for parse in (datetime.fromisoformat, lambda s: datetime.strptime(s, "%Y-%m-%d %H:%M:%S")):
                try:
                    return int(parse(raw).timestamp() * 1000)
                except ValueError:
                    continue
        return int(time.time() * 1000)

    @classmethod
    def _active_stressor_events(cls, events: List[Dict[str, Any]], fail_epoch: int) -> List[Dict[str, Any]]:
        """Replays the log up to the failure and returns the injection events still in effect."""
        active: Dict[str, Dict[str, Any]] = {}
        for e in sorted(events, key=lambda ev: ev.get("epoch_ms", 0)):
            if e.get("epoch_ms", 0) > fail_epoch:
                break
            cat = str(e.get("category", "")).upper()
            act = str(e.get("action", "")).upper()
            params = e.get("parameters") or {}
            if cat in cls.NON_CAUSAL_CATEGORIES or e.get("status") == "FAILED":
                continue
            if "FULL_RESET" in act:
                active.clear()
                continue
            if any(k in act for k in ("RESET", "CLEARED", "TERMINATED", "EXPIRED")):
                family = cat.split("_")[0]
                expired = str(params.get("expired", "")).upper()
                if expired:                      # SYSTEM / STRESS_TTL_EXPIRED {"expired": "cpu"}
                    active.pop(f"{family}_{expired}", None)
                elif "_" in cat and not any(w in act for w in ("NOMINAL", "DEFAULTS")):
                    # One stressor ended (SYSTEM_CPU / CPU_LOAD_CLEARED, INTERRUPTION_CALL /
                    # CALL_TERMINATED): RAM pressure or an interruption schedule stays active.
                    active.pop(cat, None)
                else:                            # a stressor-wide revert (NETWORK_RESET_NOMINAL, ...)
                    for key in [k for k in active if k.split("_")[0] == family]:
                        del active[key]
                continue
            if any(params.get(k, object()) == v for k, v in cls._OFF_PARAMS):
                active.pop(cat, None)
                continue
            active[cat] = e
        return list(active.values())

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
            fail_epoch = self._failure_epoch_ms(failure)
            fail_type = failure.get("type", "UNKNOWN_DEFECT")
            fail_desc = failure.get("description", "")

            # Causality window [fail_epoch - window_ms, fail_epoch + 500 ms]: a stressor injected
            # after the failure cannot have caused it (500 ms tolerates logging/clock skew).
            correlated_events = [
                e for e in events
                if -self.POST_FAILURE_TOLERANCE_MS <= fail_epoch - e.get("epoch_ms", fail_epoch) <= window_ms
            ]
            attribution = self._analyze_causality(failure, correlated_events)

            # A stressor injected earlier but still switched on at failure time is a cause too,
            # even if unrelated events happened inside the window. Confidence is discounted
            # because the injection is not temporally proximate.
            if attribution["primary_trigger"] == self.UNCLASSIFIED and events:
                active = self._active_stressor_events(events, fail_epoch)
                if active:
                    candidate = self._analyze_causality(failure, active)
                    if candidate["primary_trigger"] != self.UNCLASSIFIED:
                        candidate["confidence"] = round(candidate["confidence"] * self.ACTIVE_STRESSOR_DISCOUNT, 2)
                        candidate["root_cause_explanation"] += " (stressor still active at failure time, injected outside the causality window)"
                        candidate["attribution_basis"] = "active_stressor"
                        attribution = candidate

            # Last resort for post-hoc exports where failure clocks do not line up with the log.
            if attribution["primary_trigger"] == self.UNCLASSIFIED and not correlated_events and events:
                attribution = self._analyze_causality(failure, self._find_causal_matches(failure, events))
                attribution.setdefault("attribution_basis", "session_fallback")

            attribution.setdefault("attribution_basis", "causality_window")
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

        primary_trigger = self.UNCLASSIFIED
        confidence = 0.35
        factors = []
        explanation = "Failure occurred near recorded test steps, but no single dominant stressor was identified."

        for e in candidate_events:
            category = e.get("category", "")
            action = e.get("action", "")
            params = e.get("parameters", {})
            # Never blame cleanup/teardown/meta records for causing a failure
            if any(skip in action.upper() for skip in ("RESET", "CLEARED")) or category in self.NON_CAUSAL_CATEGORIES:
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
        elif "APP_BACKGROUNDED" in trigger or "INCOMING_CALL" in trigger or "INTERRUPTION" in trigger:
            return "Persist transient state inside onSaveInstanceState() / ViewModel SavedStateHandle."
        return "Audit error boundaries and add fallback UI indicators during environmental fluctuations."

    def _find_causal_matches(self, failure: Dict[str, Any], events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        fail_type = failure.get("type", "").upper()
        fail_desc = failure.get("description", "").lower()

        matches = []
        for e in reversed(events):
            cat = e.get("category", "").upper()
            act = e.get("action", "").upper()
            if any(skip in act for skip in ("RESET", "CLEARED")) or cat in self.NON_CAUSAL_CATEGORIES:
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
