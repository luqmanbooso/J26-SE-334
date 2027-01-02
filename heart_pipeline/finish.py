"""Everything after the last touch: explain the failures, write C4's tests, report the run."""
import json
import re
import time
import urllib.request
from pathlib import Path

from c4.c3_interface.inbox_client import InboxC3Client
from c4.config import TargetAppConfig
from c4.pipeline import Pipeline
from c4.synthesis.qwen_client import OllamaQwenClient
from core.failure_reader import read_app_failures

from heart_pipeline import handover
from heart_pipeline.report import write_html

RUN_SCHEMA = "heart.run/1"


def ollama_with(model, url="http://127.0.0.1:11434", timeout_s=2.0):
    """C4's model client, or (None, why not). A run without a model still exports its journeys."""
    try:
        with urllib.request.urlopen(f"{url.rstrip('/')}/api/tags", timeout=timeout_s) as response:
            names = [m.get("name") for m in json.loads(response.read().decode("utf-8")).get("models", [])]
    except (OSError, ValueError):
        return None, f"Ollama is not running at {url}"
    if model not in names:
        return None, f"Ollama has no model {model} (ollama pull {model})"
    return OllamaQwenClient(base_url=url, model=model), None


def target_config(adb, package, appium_url="http://127.0.0.1:4723"):
    """Where C4 runs its tests: the app and the device of this run."""
    activity = None
    if not adb.is_simulated:
        answer = adb.run_shell(
            f"cmd package resolve-activity --brief -c android.intent.category.LAUNCHER {package}")
        found = re.search(rf"^{re.escape(package)}/(\S+)$", answer or "", re.M)
        activity = found.group(1) if found else None
    launch = [] if activity else [["shell", "monkey", "-p", package, "-c", "android.intent.category.LAUNCHER", "1"]]
    return TargetAppConfig(package=package, activity=activity, setup_commands=launch,
                           udid=None if adb.is_simulated else adb.device_id, appium_url=appium_url)


def _why(execution):
    if execution is None:
        return None
    return (execution.failure.message if execution.failure else None) or execution.error_message


def _reproduced(execution):
    """Whether C4's test made the app crash again. None: it was not run, or did not get that far."""
    if execution is None:
        return None
    if execution.failure and execution.failure.kind.value == "app_crash":
        return True
    return False if execution.status.value == "passed" else None


def _portable(value, out_dir):
    """Paths inside the run's folder, as seen from it: the folder can be moved or shared."""
    if isinstance(value, dict):
        return {k: _portable(v, out_dir) for k, v in value.items()}
    if isinstance(value, str) and value:
        try:
            return Path(value).resolve().relative_to(out_dir.resolve()).as_posix()
        except (ValueError, OSError):
            return value
    return value


def _write_tests(failures, out_dir, llm, no_llm_reason, target, execute, healer, log):
    """One C4 pipeline run per failure. A failure of C4 is recorded and costs only that test."""
    for number, failure in enumerate(failures, start=1):
        folder = out_dir / "c4" / f"f{number}"
        inbox = failure.get("inbox")
        client = InboxC3Client(Path(inbox), failure["verdict_id"]) if inbox else None
        pipeline = Pipeline(llm, target, c3_client=client, use_c3=client is not None, healer=healer)
        try:
            if llm is None:
                from c4.journeys.export import load_hint_rules, write_journeys
                from c4.sessionization.config import TRACE_CONFIG
                from c4.sessionization.service import SessionizationService
                journeys = SessionizationService(TRACE_CONFIG).process(
                    pipeline.ingestion.parse_file(failure["trace_file"], "trace"))
                write_journeys(journeys, folder, load_hint_rules())
                files = sorted(str(p) for p in folder.glob("*.json") if p.name != "journeys_index.json")
                failure["c4"] = {"status": "journey_only", "reason": no_llm_reason,
                                 "journey_file": files[0] if files else None}
            else:
                log(f"[C4] Writing the test for failure {number}: {failure['type']}")
                record = pipeline.run(failure["trace_file"], folder, source="trace", dry_run=not execute)[0]
                script = next(iter(sorted(folder.glob("*/synthesized_test.py"))), None)
                failure["c4"] = {
                    "status": record.status, "journey_file": record.journey_file,
                    "script_file": str(script) if script else None,
                    "reason": record.synthesis.reason if record.synthesis else None,
                    "steps": len(record.synthesis.steps) if record.synthesis else 0,
                    "c3_status": record.synthesis.c3_status if record.synthesis else None,
                    "execution": record.execution.status.value if record.execution else None,
                    "execution_error": _why(record.execution),
                    "reproduced": _reproduced(record.execution),
                    "healing": record.healing.final_status if record.healing else None}
        except Exception as error:
            failure["c4"] = {"status": "error", "reason": f"{type(error).__name__}: {error}"}
        log(f"[C4] Failure {number}: {failure['c4']['status']}"
            + (f" ({failure['c4']['reason']})" if failure["c4"].get("reason") else ""))


def finish(*, orchestrator, timeline, package, out_dir, verdicts=(), started_epoch_ms=None, live=True,
           model="qwen3:8b", ollama_url="http://127.0.0.1:11434", llm=None, execute=False, healer=None,
           cut_short=None, log=print):
    """Write a run's folder and return its summary (also `heart_run.json` and `heart_run.html`).
    Paths in it are relative to the folder.

    `verdicts` is one (action number, `verdict_v2`) pair per screen that C3 was asked about.
    `cut_short` says why the run ended early, so that it is not taken for a clean one."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    events = [e for e in list(orchestrator.logger.events)
              if started_epoch_ms is None or e["epoch_ms"] >= started_epoch_ms]
    records = timeline.records

    logged = read_app_failures(orchestrator.adb, package, started_epoch_ms) if live else []
    found = handover.from_device_log(logged, timeline, package)
    found += handover.from_touches(timeline, found, package)
    for action, verdict in verdicts:
        touch = records[action - 1]
        failure = handover.from_verdict(verdict, action, touch.completed_epoch_ms, touch.target_element_id)
        if failure:
            delivered = (verdict.get("metadata") or {}).get("c4_handover") or {}
            path = delivered.get("inbox_verdict_path")
            found.append({**failure, "inbox": str(Path(path).parent) if path else None})
    failures = handover.distinct(found)
    attribution = handover.explain(failures, events)
    log(f"[C1] {len(failures)} distinct failure(s), {attribution['attributed_failures_count']} explained by a perturbation.")

    for number, failure in enumerate(failures, start=1):
        path = out_dir / f"f{number}_trace.json"
        path.write_text(json.dumps(handover.trace_for(failure, number, timeline, package), indent=2), encoding="utf-8")
        failure["trace_file"] = str(path)
    if failures:
        why = None
        if llm is None:
            llm, why = ollama_with(model, ollama_url)
        _write_tests(failures, out_dir, llm, why, target_config(orchestrator.adb, package), execute, healer, log)

    timeline.write_json(str(out_dir / "timeline.json"))
    (out_dir / "c1_events.json").write_text(json.dumps(events, indent=2), encoding="utf-8")
    (out_dir / "attribution.json").write_text(json.dumps(attribution, indent=2), encoding="utf-8")
    decisions = [v.get("decision", "error") for _, v in verdicts]
    taps = [r for r in records if r.gesture == "tap"]
    summary = {
        "schema_version": RUN_SCHEMA,
        "run_id": timeline.run_id,
        "finished": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "package": package,
        "live": live,
        "cut_short": cut_short,
        "c1": {"events": len(events), "profiles": [e["parameters"].get("profile_name") for e in events
                                                   if e["action"] == "PROFILE_APPLIED"]},
        "c2": {"persona": timeline.persona_id, "strength": timeline.conditions.get("strength"),
               "actions": len(records), "taps": len(taps), "misses": sum(not r.sent_hit for r in taps),
               "peak_stress": round(max((r.stress_s for r in records), default=0.0), 3)},
        "c3": {"screens": len(decisions), **{d: decisions.count(d) for d in sorted(set(decisions))}},
        "failures": [{k: _portable(v, out_dir) if k in ("trace_file", "c4") else v
                      for k, v in f.items() if k not in ("for_c1", "key")} for f in failures],
    }
    (out_dir / "heart_run.json").write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    write_html(summary, records, events, out_dir / "heart_run.html")
    log(f"[HEART] Run written to {out_dir}")
    return summary
