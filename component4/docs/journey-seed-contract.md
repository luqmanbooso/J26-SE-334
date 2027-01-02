# Journey seed contract

C4 exports a versioned `JourneyDocument` (`schema_version: "c4.journey/1"`) for
C1 and C2. The complete JSON schema is available with
`python -m c4 journeys --schema`.

## Fields

- `journey_id`, `session_id`, `source`, and `app_version` identify the
  production journey.
- `failing_screen`, `exception_type`, `reproducible`,
  `not_reproducible_reason`, `truncated`, and `action_count` describe its
  replayability and failure.
- `steps` preserves each event's index, canonical action, name, screen,
  locator, optional input value, event id, and timestamp.
- `failure` contains the failure name, type, message, and timestamp.
- `seed.targets` contains only `tap`, `input`, and `navigate` steps, in order.
  Each target has its original step index, action, label, locator, and screen.
- `seed.failing_step_index` is the last actionable step before the failure.
- `seed.perturbation_hints` contains optional `{stressor, step_index, reason,
  basis, params}` suggestions. `params` holds the values C1 logged, such as
  `{"latency_ms": 1850}`, and is empty for heuristic hints. C4-generated hints use `heuristic`; imported hints retain
  their supplied basis.

When C4 imports and re-exports a journey document, it preserves the imported
seed targets, failure-step context, and perturbation hints (including their
`basis`, such as `c1_attribution`). A trace can carry C1's hints as
`failure.perturbation_hints`; they replace the heuristic ones, and an empty
list means C1 looked and found no cause. Seeds created from other telemetry
use C4's configured heuristic hint rules.

## Example

```json
{
  "schema_version": "c4.journey/1",
  "journey_id": "session-1:failure-1",
  "session_id": "session-1",
  "source": "sentry",
  "app_version": "1.2.3",
  "failing_screen": "Settings",
  "exception_type": "SocketTimeoutException",
  "reproducible": true,
  "not_reproducible_reason": null,
  "truncated": false,
  "action_count": 1,
  "steps": [],
  "failure": {
    "name": "Crash",
    "type": "SocketTimeoutException",
    "message": "request timed out",
    "timestamp": "2026-01-01T00:01:00Z"
  },
  "seed": {
    "targets": [],
    "failing_step_index": 0,
    "failing_screen": "Settings",
    "exception_type": "SocketTimeoutException",
    "perturbation_hints": [
      {
        "stressor": "network",
        "step_index": 0,
        "reason": "The failure type suggests a network-related timeout or connection failure.",
        "basis": "heuristic",
        "params": {}
      }
    ]
  }
}
```

## Consumers

`heart_pipeline/loop.py` (`walk_journey`) walks a journey on a device:

- C2 performs the `steps` in order and finds each target by its locator in the
  live hierarchy (`AppSession.find`). If it is missing, C2 falls back to its
  normal target choice. Text input is left out and logged.
- C1 arms every hint it can repeat on its step (`orchestrator.arm_journey`) and
  reports the ones it cannot.

A hint is a suggestion, also when C1 measured it: it names a perturbation that
was in effect and can cause such a failure, not a proven cause.
