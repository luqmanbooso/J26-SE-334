import json
import os
import time
from typing import List, Dict, Any, Optional

from core.contracts import ATTRIBUTION_SCHEMA

class EnvironmentAttributionEngine:
    """Correlates perturbation event logs with application failures (crashes, ANRs, visual defects) to produce root-cause attribution reports."""

    UNCLASSIFIED = "UNCLASSIFIED_ENVIRONMENTAL_VARIATION"
    # Bookkeeping and observations of the app, never causes of a failure.
    NON_CAUSAL_CATEGORIES = ("CORPUS_EVAL", "DEPLOYMENT", "ORCHESTRATOR", "SCHEDULER", "APP_TELEMETRY")
    POST_FAILURE_TOLERANCE_MS = 500
    ACTIVE_STRESSOR_DISCOUNT = 0.9
    # Parameters meaning "this stressor was switched off" rather than applied.
    _OFF_PARAMS = (("latency_ms", 0), ("loss_pct", 0), ("active", False), ("target_cpu_pct", 0),
                   ("ram_pct", 0), ("force_idle", False), ("dark_mode", False),
                   ("mode", "normal"), ("enabled", False),
                   ("profile", "full"), ("profile", "lte"), ("state", "Normal"), ("state", "Nominal"))
    # Back to the default configuration: nothing stays in force afterwards, but the change itself
    # recreates the activity, so inside the causality window it can still be the cause.
    _DEFAULT_CONFIG_PARAMS = (("mode", "portrait"), ("font_scale", 1.0))
    # One-off events. They can cause a failure right after they happen but do not persist, so they
    # are never "still active" once the causality window has passed.
    MOMENTARY_ACTIONS = ("SMS_NOTIFICATION_BANNER", "DISK_IO_BOTTLENECK", "LMK_TRIM_BROADCAST",
                         "SCHEDULED_INTERRUPTION_FIRED", "HANDOVER_INITIATED", "HANDOVER_COMPLETED")
    # A failure stamped before the logged session has no temporal evidence: keep it below the 0.5 line
    # that counts as "attributed".
    SESSION_FALLBACK_DISCOUNT = 0.5

    # Android destroys, saves or recreates an activity when the user leaves it or the configuration
    # changes. The damage can surface later, at the next tap, so for lifecycle failures these events
    # stay suspects after the causality window ("latent"), at a lower confidence.
    LIFECYCLE_FAMILIES = ("INTERRUPTION", "CONTEXT")
    LATENT_DISCOUNT = 0.8
    LATENT_HORIZON_MS = 10_000            # a plain state failure: about one or two user steps
    LATENT_EVIDENCE_HORIZON_MS = 60_000   # lifecycle code in the stack, process start unknown
    RESTART_GAP_MS = 2_000                # a process started this soon after a return was started by it
    # What the framework leaves in the stack, the message or the "Caused by" chain. "leave": state is
    # saved and the activity stopped. "relaunch": a configuration change. "either": the activity or
    # fragment is gone or being restored, which both can cause.
    LIFECYCLE_EVIDENCE = (
        ("relaunch", ("HANDLERELAUNCHACTIVITY", "PERFORMCONFIGURATIONCHANGED", "HANDLECONFIGURATIONCHANGED",
                      "HANDLEACTIVITYCONFIGURATIONCHANGED"), ("CONTEXT", "INTERRUPTION")),
        ("leave", ("PARCELABLE ENCOUNTERED", "NOTSERIALIZABLEEXCEPTION", "TRANSACTIONTOOLARGE", "STOPINFO.RUN",
                   "ACTIVITYSTOPPED", "HANDLESTOPACTIVITY", "HANDLEPAUSEACTIVITY", "SAVEINSTANCESTATE",
                   "UNABLE TO PAUSE ACTIVITY", "UNABLE TO STOP ACTIVITY"), ("INTERRUPTION", "CONTEXT")),
        ("either", ("NOT ATTACHED TO", "RESTOREINSTANCESTATE", "RESTORESAVEDSTATE", "RESTOREALLSTATE",
                    "FRAGMENT$INSTANTIATIONEXCEPTION", "UNABLE TO INSTANTIATE FRAGMENT", "BADPARCELABLE",
                    "UNMARSHALLING", "ACTIVITY HAS BEEN DESTROYED", "UNABLE TO RESUME ACTIVITY"),
         ("INTERRUPTION", "CONTEXT")),
    )
    # Failures whose own type names another cause are never read as lifecycle failures.
    _NOT_LIFECYCLE_TYPES = ("TIMEOUT", "SOCKET", "UNKNOWNHOST", "CONNECTEXCEPTION", "SSL", "OUTOFMEMORY", "ANR")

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
            if act in cls.MOMENTARY_ACTIONS:
                continue
            if act == "APP_RESUMED" or any(params.get(k, object()) == v
                                           for k, v in cls._OFF_PARAMS + cls._DEFAULT_CONFIG_PARAMS):
                active.pop(cat, None)
                continue
            active[cat] = e
        return list(active.values())

    # Failure classes, tried in this order. Each lists the stressor families that can cause it,
    # most specific first, and the confidence when the cause sits in the causality window.
    # Terms are matched case-insensitively against the failure's type and description.
    FAILURE_CLASSES = (
        ("network", ("TIMEOUT", "SOCKET", "NETWORK", "OFFLINE", "PAYMENT_DROP", "UNKNOWNHOST",
                     "UNREACHABLE", "CONNECTEXCEPTION", "SSLEXCEPTION", "HTTP"),
         ("NETWORK",), 0.94),
        ("layout", ("OVERFLOW", "COLLISION", "TRUNCATION", "VISUAL_BUG", "CLIPPED"),
         ("CONTEXT",), 0.93),
        ("state", ("NULLPOINTER", "STATE_LOSS", "ILLEGAL_STATE", "ILLEGALSTATE", "RESTORE_FAIL",
                   "DATABASE_EXCEPTION", "ILLEGALARGUMENT", "SQLITE", "ONSAVEINSTANCESTATE",
                   "UNABLE TO START ACTIVITY"),
         ("INTERRUPTION", "CONTEXT", "SYSTEM"), 0.89),
        ("resource", ("ANR", "FREEZE", "OOM", "CRASH_LMK", "FRAME_DROP", "CRASH_RUNTIME",
                      "OUTOFMEMORY", "NOT RESPONDING", "KILLED"),
         ("SYSTEM",), 0.91),
    )
    SECONDARY_FAMILY_DISCOUNT = 0.9

    @classmethod
    def lifecycle_evidence(cls, failure: Dict[str, Any]) -> Optional[tuple]:
        """(kind, families) when the failure shows lifecycle code or messages, else None."""
        if any(t in str(failure.get("type", "")).upper() for t in cls._NOT_LIFECYCLE_TYPES):
            return None
        text = "\n".join([str(failure.get("type", "")), str(failure.get("description", "")),
                          *map(str, failure.get("causes") or []), *map(str, failure.get("stack") or [])]).upper()
        for kind, terms, families in cls.LIFECYCLE_EVIDENCE:
            if any(t in text for t in terms):
                return kind, families
        return None

    @classmethod
    def classify_failure(cls, failure: Dict[str, Any]) -> Optional[tuple]:
        """The failure class (name, families, confidence) for a failure, or None."""
        evidence = cls.lifecycle_evidence(failure)
        if evidence:
            return "state", evidence[1] + ("SYSTEM",), 0.89
        own = f"{failure.get('type', '')} {failure.get('description', '')}".upper()
        for text in (own, " ".join(map(str, failure.get("causes") or [])).upper()):   # the root cause last
            for name, terms, families, conf in cls.FAILURE_CLASSES:
                if any(t in text for t in terms):
                    return name, families, conf
        return None

    def _latent_events(self, failure: Dict[str, Any], events: List[Dict[str, Any]], fail_epoch: int) -> List[Dict[str, Any]]:
        """Lifecycle events that may have damaged the app before the causality window opened."""
        info = self.classify_failure(failure)
        if not info or info[0] != "state":
            return []
        started = failure.get("process_start_ms")
        if not self.lifecycle_evidence(failure):
            since = fail_epoch - self.LATENT_HORIZON_MS
        else:
            since = started if started is not None else fail_epoch - self.LATENT_EVIDENCE_HORIZON_MS
            since = min([since] + [e["epoch_ms"] for e in self._left_before_restart(events, started)])
        return [e for e in events if since <= e.get("epoch_ms", 0) <= fail_epoch
                and str(e.get("category", "")).upper().split("_")[0] in self.LIFECYCLE_FAMILIES]

    def _left_before_restart(self, events: List[Dict[str, Any]], started: Optional[int]) -> List[Dict[str, Any]]:
        """The event that made Android restore a reclaimed app, which can be the cause although it predates
        the process: leaving the app if it was still away when its process started, or else the return
        that started the process (C1 logs the return just before Android reports the new process)."""
        if started is None:
            return []
        away = [e for e in self._active_stressor_events(events, started) if e.get("action") == "APP_BACKGROUNDED"]
        if away:
            return away
        before = sorted((e for e in events if e.get("epoch_ms", 0) <= started and e.get("status") != "FAILED"
                         and e.get("action") in ("APP_BACKGROUNDED", "APP_RESUMED")), key=lambda e: e.get("epoch_ms", 0))
        if [e["action"] for e in before[-2:]] == ["APP_BACKGROUNDED", "APP_RESUMED"] \
                and started - before[-1]["epoch_ms"] <= self.RESTART_GAP_MS:
            return before[-1:]
        return []

    def _can_cause_state_failure(self, e: Dict[str, Any], started: Optional[int], left_ids: set) -> bool:
        """A lifecycle event only affects a process that was already running (or is being restored);
        of the system stressors only memory pressure destroys app state."""
        if id(e) in left_ids:
            return True
        cat = str(e.get("category", "")).upper()
        if cat == "INTERRUPTION_SMS":          # a banner does not pause the app
            return False
        if cat.split("_")[0] in self.LIFECYCLE_FAMILIES:
            return started is None or e.get("epoch_ms", 0) >= started
        return cat.startswith("SYSTEM_RAM") or "LMK" in str(e.get("action", "")).upper()

    def correlate(
        self,
        failures: List[Dict[str, Any]],
        perturbation_events: Optional[List[Dict[str, Any]]] = None,
        time_window_sec: float = 3.5
    ) -> Dict[str, Any]:
        """Correlates failure occurrences with temporally proximate environmental stressors.

        Candidates are the stressors injected in the causality window
        [failure - window, failure + 500 ms] together with the stressors still switched on at
        failure time (replayed from the log, so clears and resets are honoured). Among the
        candidates whose family can cause the failure's class, the engine prefers, in order:
        the more specific family, a stressor still in effect, one inside the window, and the most
        recent injection.

        Lifecycle failures differ in two ways. Leaving the app or changing the configuration can
        damage it and crash it at a later step, so such events stay candidates after the window; and
        one that happened before the failing process started is ruled out.
        """
        # An empty list means "nothing was injected in this session"; only None reads the saved log.
        # (`or` used to load a previous session's file and blame its stressors.)
        events = self._load_events() if perturbation_events is None else perturbation_events
        attributions = []
        window_ms = time_window_sec * 1000
        times = [e.get("epoch_ms") for e in events if e.get("epoch_ms") is not None]
        log_start = min(times) if times else None

        for failure in failures:
            fail_epoch = self._failure_epoch_ms(failure)
            in_window = [
                e for e in events
                if -self.POST_FAILURE_TOLERANCE_MS <= fail_epoch - e.get("epoch_ms", fail_epoch) <= window_ms
            ]
            active = self._active_stressor_events(events, fail_epoch) if events else []
            attribution = self._analyze_causality(failure, in_window, active,
                                                  self._latent_events(failure, events, fail_epoch),
                                                  self._left_before_restart(events, failure.get("process_start_ms")))

            # Last resort, for post-hoc exports whose clock does not line up with the log: the
            # failure is stamped before the session began. After the last event the replay above is
            # complete, so finding nothing active there is the answer, not missing data.
            before_log = log_start is not None and fail_epoch < log_start - window_ms
            if attribution["primary_trigger"] == self.UNCLASSIFIED and before_log:
                attribution = self._analyze_causality(failure, self._find_causal_matches(failure, events), [])
                if attribution["primary_trigger"] != self.UNCLASSIFIED:
                    attribution["attribution_basis"] = "session_fallback"
                    attribution["confidence"] = round(attribution["confidence"] * self.SESSION_FALLBACK_DISCOUNT, 2)
                    attribution["root_cause_explanation"] += (
                        " (the failure is stamped before the logged session: matched by type only, no temporal evidence)")
            attributions.append(attribution)

        return {
            "schema_version": ATTRIBUTION_SCHEMA,
            "analysis_timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "total_failures_analyzed": len(failures),
            "attributed_failures_count": sum(1 for a in attributions if a["confidence"] > 0.5),
            "attributions": attributions
        }

    def _is_injection(self, e: Dict[str, Any]) -> bool:
        act = str(e.get("action", "")).upper()
        if str(e.get("category", "")).upper() in self.NON_CAUSAL_CATEGORIES or e.get("status") == "FAILED":
            return False
        if any(w in act for w in ("RESET", "CLEARED", "TERMINATED", "EXPIRED")):
            return False
        params = e.get("parameters") or {}
        return not any(params.get(k, object()) == v for k, v in self._OFF_PARAMS)

    def _analyze_causality(self, failure: Dict[str, Any], window_events: List[Dict[str, Any]],
                           active_events: Optional[List[Dict[str, Any]]] = None,
                           latent_events: Optional[List[Dict[str, Any]]] = None,
                           left_events: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        active_events = active_events or []
        active_ids = {id(e) for e in active_events}
        window_ids = {id(e) for e in window_events}
        candidates = {id(e): e for e in list(window_events) + list(active_events) + list(latent_events or [])
                      if self._is_injection(e)}
        factors = [f"{e.get('category', '')}:{e.get('action', '')}" for e in window_events if self._is_injection(e)]
        factors += [f for f in (f"{e.get('category', '')}:{e.get('action', '')}" for e in active_events)
                    if f not in factors]

        primary_trigger, confidence, basis = self.UNCLASSIFIED, 0.35, "none"
        trigger_event_id, trigger_params = None, {}
        explanation = "No recorded stressor that can cause this kind of failure was in effect when it occurred."
        cls_info = self.classify_failure(failure)
        if cls_info:
            cls_name, families, base_conf = cls_info
            evidence = self.lifecycle_evidence(failure)
            # The activity or fragment is gone and the stack does not say why: the last event that
            # could have removed it is the best answer, whichever family it belongs to.
            latest_first = bool(evidence) and evidence[0] == "either"

            def rank(e: Dict[str, Any]):
                fam = str(e.get("category", "")).upper().split("_")[0]
                latent = id(e) not in active_ids and id(e) not in window_ids
                if latest_first and fam in self.LIFECYCLE_FAMILIES:
                    return (0, 0, 0, 0, -int(e.get("epoch_ms", 0)))
                return (1 if latent else 0, families.index(fam), 0 if id(e) in active_ids else 1,
                        0 if id(e) in window_ids else 1, -int(e.get("epoch_ms", 0)))

            admissible = [e for e in candidates.values()
                          if str(e.get("category", "")).upper().split("_")[0] in families
                          and (cls_name != "state" or self._can_cause_state_failure(
                              e, failure.get("process_start_ms"), {id(x) for x in left_events or []}))]
            if admissible:
                best = min(admissible, key=rank)
                outside_window = id(best) not in window_ids
                fam_rank = 0 if latest_first else families.index(str(best.get("category", "")).upper().split("_")[0])
                primary_trigger = best.get("action", self.UNCLASSIFIED)
                trigger_event_id, trigger_params = best.get("event_id"), dict(best.get("parameters") or {})
                confidence = base_conf * (self.SECONDARY_FAMILY_DISCOUNT ** fam_rank)
                params = best.get("parameters", {})
                explanation = {
                    "network": f"Network failure directly triggered by {primary_trigger} (params: {params}). App failed to recover gracefully.",
                    "resource": f"App freeze or resource termination attributed to {primary_trigger} under heavy device starvation.",
                    "layout": f"GUI layout defect induced by dynamic {primary_trigger} (params: {params}). Layout constraints broke.",
                    "state": f"Activity lifecycle or data storage state corruption induced by {primary_trigger} under environmental perturbation.",
                }[cls_name]
                basis = "causality_window"
                if outside_window and id(best) not in active_ids:
                    confidence *= self.LATENT_DISCOUNT
                    explanation += " (lifecycle event before the causality window; such damage can surface at a later step)"
                    basis = "latent_lifecycle"
                elif outside_window:
                    confidence *= self.ACTIVE_STRESSOR_DISCOUNT
                    explanation += " (stressor still active at failure time, injected outside the causality window)"
                    basis = "active_stressor"
                confidence = round(confidence, 2)

        return {
            "failure_id": str(failure.get("id", f"FAIL_{int(time.time()*1000)}")),
            "failure_type": failure.get("type"),
            "component_impacted": str(failure.get("component") or "unknown"),
            "primary_trigger": primary_trigger,
            "confidence": confidence,
            "compound_stress_factors": factors,
            "root_cause_explanation": explanation,
            "recommended_mitigation": self._get_recommendation(primary_trigger),
            "attribution_basis": basis,
            "trigger_event_id": trigger_event_id,
            "trigger_parameters": trigger_params,
        }

    def events_in_effect(self, events: List[Dict[str, Any]], at_epoch_ms: int,
                         time_window_sec: float = 3.5) -> List[Dict[str, Any]]:
        """The stressors an action at `at_epoch_ms` met: those still switched on, and one-off events
        (an SMS, a memory trim) of the causality window before it. Oldest first."""
        since = at_epoch_ms - time_window_sec * 1000
        found = {id(e): e for e in self._active_stressor_events(events, at_epoch_ms) if self._is_injection(e)}
        found.update((id(e), e) for e in events if since <= e.get("epoch_ms", 0) <= at_epoch_ms
                     and str(e.get("action", "")).upper() in self.MOMENTARY_ACTIONS and self._is_injection(e))
        return sorted(found.values(), key=lambda e: e.get("epoch_ms", 0))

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
        """Up to three most recent injections whose family can cause the failure's class."""
        cls_info = self.classify_failure(failure)
        families = cls_info[1] if cls_info else ()
        matches = [e for e in reversed(events) if self._is_injection(e)
                   and str(e.get("category", "")).upper().split("_")[0] in families][:3]
        return matches

    def _load_events(self) -> List[Dict[str, Any]]:
        try:
            with open(self.perturbation_log_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []

    def export_report(self, report: Dict[str, Any], output_path: Optional[str] = None) -> None:
        """Writes the report next to the perturbation log it was computed from, unless told otherwise."""
        output_path = output_path or os.path.join(
            os.path.dirname(os.path.abspath(self.perturbation_log_path)), "environment_failure_attribution.json")
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)
        print(f"[+] Failure attribution report saved to: {output_path}")

    @classmethod
    def journey_hints(cls, attributions: List[Dict[str, Any]], step_index: int = 0) -> List[Dict[str, Any]]:
        """C4 perturbation hints for the failures C1 could explain. Unexplained ones give none."""
        return [{"stressor": a["primary_trigger"], "step_index": step_index,
                 "reason": f"[{a['failure_id']}] {a['failure_type']} (conf={a['confidence']:.2f}, "
                           f"{a['attribution_basis']}): {a['root_cause_explanation']}",
                 "basis": "c1_attribution", "params": a.get("trigger_parameters") or {}}
                for a in attributions if a["primary_trigger"] != cls.UNCLASSIFIED]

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
                "params": a.get("trigger_parameters") or {},
            })

        comp = str(top.get("component_impacted") or package_name)
        # C1 sees the failure, not the user's steps. The only step it can offer is the component the
        # caller named; a package name is no button, so then there is nothing to reproduce.
        named = comp != package_name
        seed_doc: Dict[str, Any] = {
            "schema_version": "c4.journey/1",
            "journey_id": jid,
            "session_id": f"c1-session-{int(time.time())}",
            "source": "trace",
            "app_version": "1.0",
            "failing_screen": comp,
            "exception_type": exc_type,
            "reproducible": named,
            "not_reproducible_reason": None if named else "C1 recorded no user action before this failure",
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
