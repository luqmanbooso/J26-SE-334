# Defense notes

These answers describe behavior implemented in Component 4 and covered by its
source, tests, and documentation.

## Panel questions and answers

### What does Component 4 do?

It loads Sentry or Crashlytics telemetry (or step traces from datasets), redacts
personal data and tokens, normalizes events, groups them into journeys,
synthesizes an Appium script, optionally executes it, and can attempt a bounded
locator repair after a locator-not-found failure.

### Why are both Sentry and Crashlytics supported?

They have separate adapters but produce the same provider-neutral
`NormalizedEvent` model. The `run` command selects the adapter with
`--source`; the default is Sentry.

### How is a generated test constrained?

The versioned synthesis prompt allows only tap, input, navigate, scroll, and
back actions; restricts locator keys; requires JSON; and tells the model not to
invent text, credentials, or destructive actions.

### What causes healing to run?

The pipeline only invokes the healer when execution reports
`LOCATOR_NOT_FOUND` and healing is enabled. The service then requires page
source evidence and stops on pass, refusal, a non-locator failure, missing
page source, or the configured maximum number of rounds.

### Can healing silently change a test?

No. Accepted repairs are written to `healed_test_v<N>.py` and optionally the
versioned repository. A refusal does not modify the original script.

### How is a candidate selected safely?

The engine narrows by action compatibility and structural rules, ranks the
remaining candidates semantically, and applies confidence and ambiguity policy
before producing a healed script. Baseline comparison can remove unchanged
nodes.

### How is C3 used?

C3 is part of the synthesis and failure-artifact hand-off. It supplies visual
and contextual evidence, and the integration records whether the result was
used, unavailable, invalid, or had no evidence. In strict mode, unavailable or
invalid C3 responses make the record an error; otherwise the fallback is
recorded rather than hidden. `--no-c3` is reserved for explicit offline or
ablation runs.

C3 evidence is used in three places: in the synthesis prompt (a real verdict
only), in the failure record, and as a safety check on healing. If C3 reports a
missing component or a frozen screen on the failure screen with confidence of
at least 0.8, healing is refused (`refused_visual_defect`), because the element
is gone due to a defect and a new locator would hide it. Only a verdict for the
failure screen can do this; the verdict from generation time cannot.

### Does a human verify each repair?

No. Repairs are decided and verified automatically, in layers, and a person can
review them afterwards:

1. Only an element-not-found failure is eligible; other failures are reported,
   not healed, so real defects are not hidden.
2. Seven fixed rules remove candidates that cannot be the target (disabled,
   invisible, other app, plain container, wrong widget type for the action, no
   label, unchanged since the baseline).
3. A decision policy accepts a repair only if the best score reaches the
   threshold (0.5), there is no close runner-up (margin 0.05) and the new
   locator matches exactly one element. The threshold is one gate of three.
4. The repaired script is re-run on the device, and only a pass counts as
   verified. A repair that has not been re-run is reported as suggested only.

If any gate fails, the test is left unchanged and the result is a refusal; that
is where a person would step in. Every accepted repair is a new version with
the old and new locator and the confidence, so it can be reviewed later. A
passing re-run shows that the replay works, not that the application behavior
is correct, because generated tests have no business assertions.

### What exactly is the scope of self-healing?

One thing: a single `find_element` locator, in a test that C4 generated, that
failed because the element was not found. It is replaced by a locator for the
most similar element on the screen captured at the failure, only when the
checks above pass, and the repaired script is re-run. Out of scope: timeouts,
crashes, infrastructure, script and element-state failures, changes to test
intent, tests C4 did not generate, fixing the application, and platforms other
than Android with Appium. The scope is narrow on purpose: this is the one
failure with a fix that can be checked automatically. Other failure kinds are
already classified separately, so another repair type could be added later with
its own safety rule. Details: [`healing-scope.md`](healing-scope.md).

### What does a locator change mean?

A locator is how a test finds an element: its text, resource id, accessibility
description, or an XPath. A locator change is an app update that changes one of
those while the element is still there for the user, so the test fails with
"element not found". Example from the demo: the button text changed from
"Network and internet" to "Network & internet", and the healer replaced only
that locator. A positional XPath such as `(//Class)[n]` can be healed only when
the earlier screen is available.

### Why a local model, and why a model at all?

Production telemetry can contain sensitive data, so the model runs locally
(Ollama, nothing leaves the machine); temperature 0, a fixed seed and JSON-only
output make the result reproducible, and no external service is needed. The
model has one narrow job: turning a journey rebuilt from messy telemetry into
ordered steps. It does not write code: a deterministic generator builds the
script from the steps. Its output is checked by rules: it must parse, trace back
to the journey, cover every replayable event in order and compile, otherwise it
is retried and finally reported as failed. Each step is linked to its source
event by the coverage check, not by the model.

### How is output verified deterministically?

Telemetry records that cannot be parsed are quarantined, personal data is
masked, the model reply is validated against a step schema, grounded to the
journey and checked for full coverage, the script must compile, failures are
classified by fixed markers, a repair must pass fixed thresholds and a
uniqueness check, and the repair is verified by re-running the test. None of
these checks depends on a person.

### Does a successful replay prove the original crash was reproduced?

No. The evaluation documentation explicitly reports replay success because
telemetry without a real app bug cannot measure failure reproduction.

### What live infrastructure is required?

An Android emulator or device, Appium with UiAutomator2, ADB, a valid target
configuration, and Ollama `qwen3:8b` are required for the corresponding live
workflow. Offline tests can use lexical healing and injected fakes.

### Which evaluation metrics are produced?

The evaluation writes CSV, JSON, and Markdown outputs containing generation
success, first-attempt success, mean attempts, grounded-step rate, script
validity, execution success, failure-kind distribution, replay success,
stability across repeated runs, and LLM latency percentiles.

### What does replay success mean?

Replay success means that a synthesized script completed its execution
without a locator failure. It is reported separately from reproducing the
original production crash.

### What did the evaluation on real data show?

On 21 AndroR2 crash reports (188 converted steps), generation kept every step
in every journey after the coverage check, the compact prompt and generation in
parts; before them it kept 43 of 188 steps because nothing checked coverage.
On four real device screens, healing repaired text, description and id changes
and refused removed elements (8 of 8); on that set structure alone matched or
beat the combined method, so the semantic layer's contribution is not shown by
it. Healing across two real releases of the same app was tried on 11 pairs and
no locator broke. Replay success is separate from reproducing the original
bug. Exact numbers and commands are in [`experiment-log.md`](experiment-log.md).

### How are experiments recorded?

The experiment log records the environment, exact commands, results, and
problems for each run. This keeps measured results tied to the command and
configuration that produced them.
