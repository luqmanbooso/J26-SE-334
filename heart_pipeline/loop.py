"""One run without the desktop app: a fault, some taps, a look at each screen, then the next fault."""
import time

from bridge.oracle_client import observation


class _Oracle:
    """C3 for this run. A screen it could not judge is recorded as an error, never as clean."""

    def __init__(self, service, orchestrator, package, serial, run_id, log):
        self.service, self.orchestrator, self.package = service, orchestrator, package
        self.serial, self.run_id, self.log = serial, run_id, log
        self.verdicts = []

    def look(self, session, record):
        if self.service is None:
            return
        try:
            verdict = self.service.evaluate_device(
                serial=self.serial, action_id=f"act_{self.run_id}_action{session.actions}",
                session_id=self.run_id, target_element_id=record.target_element_id,
                app_package=self.package, stress_level=record.stress_s,
                action_started_epoch_ms=record.started_epoch_ms,
                action_completed_epoch_ms=record.completed_epoch_ms, observation=observation(record),
                perturbation_event_ids=self.orchestrator.event_ids_in_effect(record.started_epoch_ms),
            )["verdict_v2"]
        except Exception as error:
            self.log(f"[C3] No verdict for action {session.actions}: {error}")
            verdict = {"decision": "error", "errors": [str(error)]}
        self.verdicts.append((session.actions, verdict))


def _say(log, session, record):
    took = "not measured" if record.response_ms is None else f"{record.response_ms:.0f} ms"
    log(f"[C2] {session.actions}. '{record.target_element_id}' "
        f"{'hit' if record.sent_hit else 'MISS'}, stress {record.stress_s:.2f}, app: {record.signal} ({took})"
        + "".join(f" [{fault['kind'].upper()}]" for fault in record.faults))


def explore(session, orchestrator, profiles, oracle, log=print, taps_per_fault=3, settle_s=0.0):
    """Hold each profile for a few taps on whatever page is in front. None is the healthy phone."""
    try:
        for profile in profiles:
            if profile is None:
                orchestrator.reset_all()
            else:
                orchestrator.apply_profile(profile)
            log(f"[C1] {profile['name'] if profile else 'No fault'}")
            time.sleep(settle_s)
            for _ in range(taps_per_fault):
                target = session.next_target()
                if target is None:
                    log("[C2] This page has no button to tap.")
                    break
                record = session.tap(target)
                _say(log, session, record)
                oracle.look(session, record)
            session.scroll()
    finally:
        orchestrator.reset_all()        # however the run ended, no fault may stay on the phone


def walk_journey(session, orchestrator, journey, package, oracle, log=print):
    """Walk a c4.journey/1 document again: C1 repeats its faults on their steps, C2 taps its targets.

    Returns how many taps found their target. Where a page does not show the recorded button, C2
    taps the page's next one instead, as C4's contract asks."""
    found = tapped = 0
    try:
        armed = orchestrator.arm_journey(journey, package)
        log(f"[C1] Armed from the journey: {[a['hint'] for a in armed['armed']]}, ignored: {armed['ignored']}")
        for step in journey["steps"]:
            orchestrator.trigger_step(f"STEP_{step['index']}")
            if step["action"] == "scroll":
                session.scroll()
                continue
            if step["action"] == "back":
                session.back()
                continue
            if step["action"] not in ("tap", "navigate"):
                log(f"[C2] Step {step['index']} ({step['action']}) is not a touch: left out.")
                continue
            target = session.find(step["locator"])
            found += target is not None
            target = target or session.next_target()
            if target is None:
                break
            tapped += 1
            record = session.tap(target)
            _say(log, session, record)
            oracle.look(session, record)
    finally:
        orchestrator.reset_all()
    return {"targets_found": found, "taps": tapped}
