# Component 4: Telemetry-Driven Self-Healing Test Synthesis

Component 4 (C4) turns production crash telemetry into replayable Appium
regression tests, runs them on an Android device or emulator, and repairs
tests whose locators no longer match after a UI change. A repair is accepted
only when the replacement element is a confident, unique match. Otherwise C4
refuses and leaves the script unchanged. Everything runs locally: the LLM is
Qwen3 served by Ollama and semantic matching uses Sentence-BERT.

## Where C4 fits in HEART

```mermaid
flowchart LR
  subgraph PRE["Before release: exploration"]
    C2["C2: human-like, stress-aware input"]
    C1["C1: network, CPU and battery stress"]
    APP["App on device or emulator"]
    C2 --> APP
    C1 --> APP
  end
  subgraph POST["After release: production"]
    USERS["Real users hit crashes"]
    TEL["Sentry / Firebase Crashlytics"]
    USERS --> TEL
  end
  TRACES["Step traces from datasets (evaluation)"]
  APP --> C3["C3: judges each screen for visual and non-crash defects"]
  C3 -->|"verdicts"| C4["C4: telemetry-driven test synthesis and self-healing"]
  TEL --> C4
  TRACES --> C4
  C4 --> JC["Journey creation"]
  JC --> SYN["Synthesis, execution and safe healing"]
  SYN -->|"failure screen + UI hierarchy; the verdict can block a repair"| C3
  C4 -. "journey seed exported by C4 for C1 / C2" .-> C1C2["C1 / C2"]
  APP -. "planned: failure logs, not implemented" .-> C4
```

C1 and C2 create the conditions and input that expose failures, C3 judges what
is on screen, and C4 turns real failures into regression tests and keeps them
working as the UI changes. C4 uses production telemetry and C3 verdicts; the
explicit `--no-c3` mode is reserved for offline tests and ablation runs. C4
exports a journey seed for C1 and C2 (the dotted arrow), which
`python -m heart_pipeline --journey` walks again on a device.

## How C4 works

```mermaid
flowchart TD
  A["Sentry / Crashlytics JSON or JSONL, or step traces"] --> B["Ingestion: normalise events, drop duplicates, redact PII and tokens, quarantine malformed records"]
  B --> C["Sessionization: one failure journey per crash"]
  C --> C4["Journey creation: build and export a versioned journey seed"]
  C4 --> D["Synthesis: local Qwen3 via Ollama writes the steps, in parts for long journeys. Each response must parse, trace to the journey, cover every event and compile, or it is retried (up to 3 times)"]
  V["C3 verdict (optional evidence)"] --> D
  D --> E["Execution: run on device through Appium, save run artifacts"]
  E -->|"pass"| F["Done; the screens are saved as a baseline for later healing"]
  E -->|"the app crashed, or another failure"| K["Recorded, no healing"]
  E -->|"fail: locator not found"| CF["C3 reads the failure screen (pipeline)"]
  CF --> W{"Missing component or frozen screen?"}
  W -->|"yes"| X["Refuse, script unchanged"]
  W -->|"no, or no verdict"| G["Healing: compare with the baseline screen, narrow candidates, rank with Sentence-BERT"]
  G --> H{"Confident, unique match?"}
  H -->|"no"| I["Refuse, script unchanged"]
  H -->|"yes"| J["Rewrite the locator and re-run; verified only if it passes; store a new version"]
  C4 -. "journey seed exported for C1 / C2" .-> SEED["C1 / C2"]
```

## Synthesis checks

Model output is never accepted as written. Each response must parse into the
step schema, trace back to the journey (grounding), cover every replayable
journey event in order, and generate a script that compiles. A response that
fails is retried with the reason (up to three attempts), and a journey that
never passes is reported as `failed`, not as a shorter test.

Journeys longer than eight events are generated in ordered parts (`chunk_size`,
default 8; `--chunk-size 0` in the evaluation sends the whole journey at once).
Each part is checked and retried on its own, then the steps are merged and
re-indexed. This keeps each request short on slow hardware and lets journeys
exceed the 30-step response limit. The attempts in a result carry a `part`
label such as `part 2 of 3`.

## What a generated test checks

The test performs the steps and then reads the device log for a crash or ANR of
the app since it began. It fails with `app_crash` while the bug is there and
passes once it is fixed. A click that crashes the app returns normally, so
without this check the test would pass with the bug. A button that is missing
because the app has crashed is also `app_crash`, and is not healed. Defects that
are only visible need C3: the test itself does not look at the screen.

## Quick start

All commands run from the `component4/` folder.

```powershell
python -m c4 preflight --config target_app.json
python -m c4 run --telemetry events.json --config target_app.json --runs-dir runs --dry-run --no-c3
python -m c4 run --telemetry events.json --config target_app.json --runs-dir runs --heal --no-c3
```

## Journey creation

Journey creation is an explicit offline stage between ingestion/sessionization
and synthesis. It needs no LLM, device, or C3:

```powershell
python -m c4 journeys --telemetry events.json --source sentry `
  --out journeys --print
python -m c4 journeys --schema
```

The command writes one deterministic `JourneyDocument` per failure plus
`journeys_index.json`. C1 and C2 consume them through `heart_pipeline`. See
[the contract](docs/journey-seed-contract.md).

To synthesize from exported journeys instead of telemetry, pass exactly one
input to `run`:

```powershell
python -m c4 run --journeys journeys --config target_app.json `
  --runs-dir runs --dry-run --no-c3
```

1. `preflight` checks ADB, the device, Appium and the app package.
2. `--dry-run` generates the script without executing it. Read `synthesized_test.py` first.
3. The last command runs the test and, on a locator failure, tries to heal it.
   The example uses `--no-c3` for an offline smoke run; omit it for the normal
   C3-integrated workflow.

## Installation

From the repository root, make the repository importable (C4 uses the shared
ADB layer in `common/adb.py`), then install Component 4:

```powershell
$env:PYTHONPATH = (Get-Location).Path
pip install -e "component4[semantic]"
cd component4
```

On Linux or macOS use `export PYTHONPATH="$PWD"`. If `PYTHONPATH` is not set,
C4 looks for `common/adb.py` at this checkout's repository root, so running from
`component4` also works. For tests only,
`pip install -e "component4[dev]"` is enough. The `semantic` extra installs
Sentence-BERT support.

Live runs need:

- an Android emulator or device (check with `adb devices`);
- the Appium server with the UiAutomator2 driver (`appium driver install uiautomator2`);
- Ollama running with `qwen3:8b` (`ollama pull qwen3:8b`);
- the C3 service, unless `--no-c3` is used.

Offline test runs can use `--no-c3`, `--embedder lexical` and an injected fake
LLM. Set `HF_HUB_OFFLINE=1` after the Sentence-BERT model has been downloaded
once, so nothing leaves the machine.

## Commands

All commands can also be invoked as `c4 ...` after installation.

### Preflight

```powershell
python -m c4 preflight --config target_app.json
```

### Run

Run Sentry telemetry with execution and healing:

```powershell
python -m c4 run `
  --telemetry events.json --source sentry `
  --config target_app.json `
  --runs-dir runs `
  --heal --embedder sbert `
  --repo-dir test-repository
```

Crashlytics input uses the same command with its own adapter:

```powershell
python -m c4 run --telemetry crash.json --source crashlytics `
  --config target_app.json --runs-dir runs
```

Useful options: `--dry-run`, `--no-c3` (disable the C3 stage for offline
runs), `--c3-strict`, `--limit`, `--model`, `--ollama-url`, `--heal-threshold`,
`--max-heal-rounds`, `--capture-baseline`, `--baseline-dir`. `--source`
defaults to `sentry`; `crashlytics` and the neutral step format `trace` (see
[`docs/ingestion-field-assumptions.md`](docs/ingestion-field-assumptions.md)) are also accepted.

### Offline healing (no device, no LLM)

```powershell
python -m c4 heal --script runs\journey\synthesized_test.py `
  --step 0 --new-hierarchy runs\journey\page_source.xml `
  --embedder lexical --out decision.json
```

Add `--baseline-hierarchy FILE` to compare against an earlier hierarchy. The
command prints JSON unless `--out` is given. It exits `0` for a healed
decision, `1` for a safe refusal and `2` for bad input. Use `--embedder sbert`
for the real semantic model.

### Baseline snapshots

`--capture-baseline` saves the hierarchy before every step into the run folder.
A baseline is stored (under `<runs>/baselines/<test id>`) only from a run that
passed, because that run describes the previous release; a failing run captures
the changed screen and would hide every change. When a later run of the same
script fails with a locator error, healing loads that baseline and rule R6
removes the elements that did not change. A baseline is used only for the script
it was captured from, so step indexes cannot drift. The desktop panel captures
and reuses baselines automatically, and the healing result states whether one
was used. Baseline comparison can also be run offline with
`c4 heal --baseline-hierarchy` and through the evaluation harness.

### Evaluation

Create deterministic Settings telemetry:

```powershell
python -m evaluation.make_settings_journeys --labels labels.json --out evaluation\input
```

Synthesis and replay evaluation:

```powershell
python -m evaluation.run_synthesis_eval `
  --telemetry-dir evaluation\input `
  --config target_app.json `
  --runs-dir evaluation\runs `
  --model qwen3:8b --ollama-url http://127.0.0.1:11434
```

Use `--no-execute` for synthesis only, `--no-c3` only for a no-C3 ablation,
`--repeats N` for stability and `--limit N` to cap journeys.

Offline healing evaluation (deterministically mutated hierarchy fixtures or
real device hierarchies supplied through `--hierarchies`, with ground truth,
baselines and a threshold sweep):

```powershell
python -m evaluation.run_healing_eval --embedder lexical --out evaluation\results\healing
python -m evaluation.run_healing_eval --hierarchies evaluation\data\hierarchies `
  --embedder sbert --seed 42 --out evaluation\results\healing_sbert
```

The checked-in `evaluation/samples/` files are fabricated smoke-test fixtures;
real device dumps belong in the gitignored `evaluation/data/` directory. The
lexical embedder is for smoke tests and CI only. Report results from the
Sentence-BERT run, with `--targets-per-screen 40`: the default of 3 builds too few
scenarios (8 on the four real screens) to tell the methods apart. Outputs include
scenarios, per-method results, summaries,
threshold sweep, run metadata, and counts/reasons for skipped precondition or
non-breaking mutations.

The healing evaluation compares:

- B0 exact-locator-only, which never attempts to heal. Its result rows report
  whether the unchanged locator has zero, one, or multiple matches in the new
  hierarchy; this offline lookup is not an Appium execution;
- B1 structure-only, using ancestor-path similarity and sibling position;
- B2 semantic-only;
- B3 proposed healing with the old hierarchy as a baseline; and
- B4 proposed healing in telemetry-only mode.

Each retained scenario is verified against the new hierarchy so its recorded
locator is genuinely broken. Scenarios that fail a mutation precondition or
remain non-breaking are reported as skipped rather than included in metrics.

Metric denominators are explicit in `summary.json` and `threshold_sweep.csv`:
healing accuracy and missed-heal rate use in-scope scenarios; safe-refusal and
unsafe-refusal-case rates use out-of-scope scenarios. False-repair rate is the
number of false-repair classifications divided by all scenarios, preserving the
reported scenario-level rate; the separate unsafe-refusal-case rate captures
false repairs specifically among scenarios expected to be refused. The
threshold sweep reports `post_heal_execution_status=not_run`, since it evaluates
hierarchy decisions only and does not execute repaired tests.

## C3 interface

C4 integrates with C3 (the Localized Multimodal Vision-Semantic Oracle) through
a defined verdict contract. C3 supplies visual and semantic evidence for the
failing screen, and C4 uses it in test synthesis and failure diagnosis.

**Verdict contract**

- A verdict contains `has_gui_defect`, `defect_type`, confidence, regions and
  evidence, and is validated against the contract schema on receipt.
- Regions are absolute screenshot pixels given as `x, y, width, height`, inside
  the screenshot dimensions.
- The seven defect types are `component_overlap`, `text_truncation`,
  `missing_component`, `unrendered_asset`, `functional_incongruence`,
  `frozen_state` and `other_defect`. Unknown values are mapped to
  `other_defect`.
- C4 uses a verdict in three places: as evidence in the synthesis prompt
  (only a real verdict, never a placeholder), in the failure record, and as a
  safety check on healing. It does not modify layouts or application code.
- **Healing veto.** When the failure screen is judged by C3 to have a
  `missing_component` or `frozen_state` defect with confidence of at least 0.8
  (`--c3-veto-confidence`), the element is gone because of a defect, so healing
  is refused with status `refused_visual_defect` and the test is left unchanged.
  Other defect types, low confidence, an inconclusive verdict, and a verdict
  that was not actually obtained do not block a repair in normal mode. With
  `--c3-strict`, healing is skipped and the record is marked as an error unless
  valid failure-screen evidence was obtained. The veto applies in the pipeline
  and CLI, where C3 inspects the failure screen; the desktop panel attaches C3
  evidence at generation time only.

**Evidence exchange**

- After a failed run, C4 sends the saved `page_source.xml` and `screenshot.png`
  to C3, stores the response as `c3_verdict.json`, and passes it to healing.
- C4 reads the UI hierarchy from the Appium session and never runs
  `uiautomator dump`.
- Every pipeline record carries a `c3_status`: `not_requested`, `used`,
  `unavailable`, `invalid` or `no_evidence`. With `--c3-strict`, a missing
  failure artifact or a response that is unavailable, invalid, or contains no
  evidence marks the record as an error and prevents healing.

**Dependencies on C3**

- The C3 service is running and reachable during live runs.
- C3 returns regions in the physical display size, with any crop offset
  applied.
- C3 does not run `uiautomator dump` on the device while a C4 Appium session is
  active, because the two sessions block each other.
- `--no-c3` disables the C3 stage for offline development and ablation runs.

## Configuration

- `configs/target_app.example.json`: package, activity or APK, device id,
  Appium URL, ADB path, reset behaviour and setup commands. Copy it to
  `target_app.json` and edit it. The local copy is not committed.
- `configs/prompts/synthesis_v3.txt`: the versioned synthesis prompt. It
  restricts actions and locator fields, requires JSON output, asks for one step
  per journey event in order, and uses compact steps (`action`, `target`, and
  `value` for inputs) so the model writes fewer tokens. Each step is linked to
  its event by the coverage check, not by the model. `synthesis_v1.txt` let the
  model return a single step for a multi-step journey, and `synthesis_v2.txt`
  asked for full steps; both are kept for reference.
- CLI flags control the model, C3, healing, capture and output locations.

## Run-folder layout

With `--runs-dir runs`, each journey is stored in `runs/<journey-id>/`:

```text
runs/
  <journey-id>/
    synthesized_test.py        generated script
    execution_result.json      execution result and attempts
    attempt-*.stdout.log       captured stdout
    attempt-*.stderr.log       captured stderr
    failure.json               failing step and exception, when a run fails
    page_source.xml            UI hierarchy at the failure
    screenshot.png             screenshot at the failure
    c3_verdict.json            C3 verdict for the failure
    baseline/step_<n>.xml      per-step snapshots with --capture-baseline
    healed_test_v<N>.py        accepted healed script versions
    healing_report.json        healing decisions, re-runs and final outcome
  <journey-id>-heal<N>/        execution of the healed script (re-run)
  pipeline_report.json         all pipeline records
```

Versioned scripts are also stored under the `--repo-dir` folder with a
`versions.json` index. Indexes are deterministic JSON; no timestamps are used.

## Healing scope

C4 heals **locator drift** in tests that C4 generated: a step fails because its
target element can no longer be found.

| Healed | Refused by design |
|---|---|
| Resource id renamed | Element or feature removed |
| Visible text or description changed | Two equally likely matches |
| Element moved to another container | Change of widget family |
| Id removed, text kept | Flow, assertion or timing changes |
| Button to image button or EditText to AutoCompleteTextView (same family) | WebView or canvas screens, iOS |
| Several broken locators in one test (bounded rounds) | LLM-invented locators (caught in synthesis) |

A candidate must reach the similarity threshold (default 0.5), clear the
ambiguity margin, and produce a locator that matches exactly one element
(resource id, then accessibility id, then text). A refusal never modifies the
original script, and every accepted repair is stored as a new version. Details:
[`docs/healing-scope.md`](docs/healing-scope.md).

What is demonstrated, and what is not. On four real device screens (68 in-scope
scenarios) text, description and id changes were healed correctly, and removed
elements were refused in 8 of 8 cases. The other rows of the table rest on the
design and on unit tests with fixtures, not on real screens: moving an element or
changing its class within a family does not break an id or text locator, so there
was nothing to heal, and no valid real-screen scenario could be built for "id
removed, text kept", a change of widget family, or lookalike elements. A
positional XPath locator (`(//Class)[n]`) is healed only when the older screen is
available. See the healing experiments in
[`docs/experiment-log.md`](docs/experiment-log.md).

### Evaluation on AndroR2

[AndroR2](https://github.com/SageSELab/AndroR2) holds manually reproduced bug
reports. Each has a metadata file and a UiAutomator script. Convert them into
the neutral trace format and evaluate synthesis on the result:

```powershell
git clone --depth 1 https://github.com/SageSELab/AndroR2.git evaluation/data/andror2
python -m evaluation.andror2_import --dataset evaluation/data/andror2 `
  --out evaluation/data/andror2_traces
python -m evaluation.run_synthesis_eval --telemetry-dir evaluation/data/andror2_traces `
  --source trace --config configs/target_app.json --runs-dir evaluation/runs/andror2 `
  --no-execute --no-c3 --llm-timeout 300 --num-predict 2048
```

To replay each journey on its own app, add `--apk-root evaluation/data/andror2`
(with the `apks` folder present) and drop `--no-execute`. Each trace records its
package and APK, so every journey is installed and run on the right app; a
journey whose APK is missing is generated but not executed. Other options:
`--chunk-size` (events per model request; 0 sends the whole journey),
`--llm-timeout` and `--num-predict` (per-request limits), `--max-actions`.

The importer reads the Python-style metadata, takes the steps from the script
bodies, and writes `traces.jsonl` plus `conversion_report.json`. By default only
`crash` reports are kept (`--failure-types crash output gui` keeps others;
`--only-complete` keeps only scripts in which every UI action converted).

What converts: taps and text inputs on `UiSelector` targets (text, resource id,
description, or a `className`/`clickable` plus `instance` form written as an
XPath), swipes as scrolls, and back presses. What does not: coordinate taps,
home and recent-apps presses, app relaunches, and selectors that use `index`
or other filters. These are listed per script in the report and in the trace's
`conversion.dropped`, so the share of each script that C4 actually sees is
known. Selectors that also carry an `instance` or `index` are marked
`approximate_locator`.

The scripts have no timestamps. Steps get ordinal timestamps one second apart
and are flagged `synthetic_time`. Journeys from traces keep repeated identical
steps, and the evaluation keeps up to 30 actions per trace (`--max-actions`).

Replaying a converted trace does not prove the original bug was reproduced: the
failure is taken from the metadata, not observed, and dropped actions can leave
a script short of its trigger. Report replay success, not reproduction.

The desktop app's Journeys card also accepts the `trace` source, keeps up to 30
actions per trace journey, and shows which part and attempt is being generated.

To heal across real releases, `python -m evaluation.release_healing survey` installs
and launches every APK on the emulator to find the ones it can run, and
`python -m evaluation.release_healing run` generates a test from a journey recorded
on one release, runs it there to capture a baseline, runs the same script on another
release of the same app, and heals what breaks against the older screen. The app is
installed by a setup command, so both releases run the identical script. Steps that
tap the Android system (permission dialogs) are dropped and counted, and the driver
sets `debug.wm.disable_deprecated_target_sdk_dialog` so Android 15 does not cover
older apps with its compatibility dialog. A target config can set `wait_activity`
(Appium's `appWaitActivity`) for apps whose launch screen redirects.
The run writes `compatibility_summary.json` with APK survey exclusions and their
reasons, separate from `summary.json`'s runtime infrastructure and healing outcomes.
Only releases marked compatible are selected for healing pairs; excluded releases
are not counted as healing failures.

Measured results, with the commands and environment, are in
[`docs/experiment-log.md`](docs/experiment-log.md). On the 21 AndroR2 crash
traces (188 converted steps), generation with prompt v3 and chunking kept all 188
steps in 21 of 21 journeys, against 43 steps in 8 journeys before the coverage
check and prompt change. Replay on six apps passed one: one app could not be
installed on Android 15 (target SDK 23), three reported that their launch activity
never started (later traced, on another app, to Appium's wait for the launch
activity, so not proven incompatible and not retested), and one was a missing
locator behind a system dialog. Healing across two real releases of the same app
was tried on 11 pairs and found no locator that broke between releases (see the
experiment log).

## Limitations

- Execution needs a real emulator or device, Appium with UiAutomator2, ADB and
  an app configuration that launches the target.
- Synthesis needs a reachable Ollama service unless a test double is injected.
- Sentence-BERT needs the `semantic` extra and a model cache; lexical mode is
  the offline alternative and is weaker.
- Telemetry adapters depend on the provider export shapes in
  [`docs/ingestion-field-assumptions.md`](docs/ingestion-field-assumptions.md).
- Replay success is not proof that the original production crash was
  reproduced; telemetry alone does not contain the application bug.
- Evaluation telemetry that comes from datasets or hand-written files is
  synthesized, not genuine production data. AndroR2 gives reproduction scripts,
  not production telemetry, and has no timestamps, so converted traces use
  ordinal ones.
- Some script actions have no C4 action (coordinate taps, drags, home and
  recent-apps presses, selectors that use `index`). They are reported as
  dropped, so a converted journey can be shorter than the original script.
- Generation on CPU-only hardware is slow (about 13 s per step with a local 8B
  model), and replay of dataset apps needs an emulator at the Android version
  each report names; only an Android 15 image was available for the results
  recorded so far.
- A baseline exists only after a passing run of the same script on the earlier
  release; without one, rule R6 is skipped.
- Healing on a real change between two releases of an app has not been
  demonstrated: 11 release pairs were run and no locator broke. The healing
  evaluation uses mutated real screens.
- On those screens, structure alone matched or beat the combined structure and
  Sentence-BERT method, so the contribution of the semantic layer is not shown.
- There is no shared results store or REST bus in the repository; C4 writes
  files.
- Live operation of the C3 link requires the C3 service to be running and to
  meet the interface requirements above.

## Tests

From `component4/` in a clean environment:

```powershell
python -m pytest -q -rs
```

The live Ollama and Sentence-BERT tests are opt-in through environment flags
(`C4_LIVE_LLM=1`, `C4_LIVE_SBERT=1`). The live C3 test also needs C3's extra
packages and is skipped without them.

Record experiments as described in [`docs/experiment-log.md`](docs/experiment-log.md).