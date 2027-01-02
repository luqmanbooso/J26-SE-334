# HEART: integrated research report

Project J26-SE-334, SLIIT. State of branch `feat/full-heart-integration` on 2 January 2027.
This is the long companion to the SCSE 2027 paper in `HEART_SCSE2027/`, which uses the same numbers.

## Summary

HEART tests Android apps the way they are used: on a disturbed device, by a stressed person, with a
check of what the screen looks like, and with every failure turned into a test that can be run again.
Four components do this. They now run as one pipeline.

- **C1, C2 and C4 work together on a live device.** One command found a real crash in a released app,
  worked out that the injected faults were not needed for it, wrote a test for it, and that test made the
  app crash again.
- **C3 has not yet run live in the full chain.** Its weights were not on the integration machine. Its hand-overs
  are covered by automated tests with stand-in verdicts only.
- **The full chain has not yet found a crash caused by the environment.** C1 alone reproduces such crashes
  (15 of 15 runs on three known bugs).
- **We do not claim that HEART finds more defects than other tools.** No experiment here tests that.

## How the components fit together

| Step | Component | What it hands on |
|---|---|---|
| 1. Disturb the device | C1, `env testing/` | `c1.event/1`: every fault, with its time and id |
| 2. Touch the app as a stressed person | C2, `biometry/` | A timeline of touches; stress follows how the app responds |
| 3. Look at the screen after a touch | C3, `vision_oracle/` | A verdict (v2) that names the faults active at that moment |
| 4. Name the cause of a failure | C1, attribution engine v4 | `c1.attribution/1` |
| 5. Write, run and repair a test | C4, `component4/` | `c4.journey/1`, an Appium test, a run report |

`heart_pipeline/` connects the steps and writes one report per run (`heart_run.html` and `heart_run.json`).
The desktop app calls the same code in the last phase of its pipeline.

```powershell
python -m heart_pipeline --package <app id> --serial <device> --execute --heal
```

Every run ends with a part in which no fault is applied. If a crash also happens there, the
report says it does not need the environment, whatever its exception type suggests.

## Results by component

### C1: environment and attribution

| Question | Result |
|---|---|
| Do the faults take effect? | 45 of 45 live checks on the emulator, 44 of 45 on a phone (3 more skipped there) |
| Does a fault land in the intended test step? | Armed by step: 15 of 15 idle, 15 of 15 under CPU load. Tuned clock schedule: 3 of 15 and 2 of 15 |
| Does it reproduce known environment crashes (Themis)? | Three bugs crashed in 15 of 15 runs with C1 and none without. A fourth did not need the event |
| Does it name the cause of those crashes? | 5 of 15 with the engine of that time (v2) |
| And for crashes it was not tuned on? | Round 1: 2 of 4 for both v2 and v3. Round 2, 100 F-Droid apps: v4 5 of 6, v2 2 of 6 (p = 0.25, **not significant**) |

On synthetic sessions the v2 engine scored 96.2%. The real crashes show how little that predicts.

### C2: touch and stress

| Question | Result |
|---|---|
| Does touch spread match published data? | Within 0.025 mm. The coefficient comes from the same study, so this checks the code, not the theory |
| Do gestures change with stress as intended? | 11 of 11 checks |
| Does stress rise when C1 slows the device? | **Not shown.** Stress rose in every session, with and without C1's load: the emulator was already slow |

### C3: visual defects

Current adapter (v4), 425 test screens, scored once. Numbers come from the C3 lead's runbook.

| Measure | Result |
|---|---|
| AUC | 0.920 [0.894, 0.944]; untrained model 0.59 |
| Precision and recall | 91.9% and 68.5% |
| False alarms | 7.3%; 4% on 1,000 screens of unseen apps |
| Precision if only 5% of screens have a defect | 48%, so a single verdict needs confirmation |
| Against a pixel diff, when a clean screen exists | The pixel diff finds more (88% against 66%) |

### C4: tests and repair

| Question | Result |
|---|---|
| Does the test keep every step? | 188 of 188 steps in 21 crash journeys (43 of 188 before the fixes) |
| Do tests run on a newer Android? | 1 of 6; four of the failures were install or launch problems of old apps |
| Are broken locators repaired safely? | 95.6% accuracy, no false repair in 68 scenarios; **structure alone scored 100%** |
| Does repair help on real app updates? | **Not shown.** No locator broke in 11 pairs of releases |

## Results of the whole chain

Evidence and the runs left out: [`results/integration/`](../results/integration/README.md).

| Run | Result |
|---|---|
| TagDrop, all stages, one command | One distinct crash, seen 3 times in 12 taps, once with no fault. The test C4 wrote made it crash again |
| The generated test, 10 executions | Crash again in 10 of 10 |
| A control test that should pass, 10 executions | 3 of 10 before a timing fault in C4 was fixed, 10 of 10 after |
| Saved journey walked again | The crash came back at the recorded step |
| Three apps with known rotation or dark-mode crashes | 7 complete runs, none of those crashes met; one run cut short, one not started |

### Faults that only the live runs showed

Each of these passed the component's own tests and is now fixed.

- A generated test **passed** while the app crashed. It now reads the device log and fails.
- Back was sent while a menu was still opening, and was lost.
- The touch that caused a crash was missing from the trace, because the crash came before the touch was logged as done.
- C1 put memory pressure on the Settings app instead of the app under test.
- Ending a simulated call switched the screen off.
- C1 blamed memory pressure for a crash that happens without it. The run now uses its fault-free part as a control.

## Limits

- The full chain found one crash in one app, on one emulator. This shows that it works, not how well.
- With configuration changes the emulator's system process hung repeatedly. Two batches of 12 runs were
  discarded for this reason. Slowing the changes to 4 per minute made it rarer, not impossible.
- C4's earlier replay "passes" were recorded before a crash could fail a test. They mean that the steps ran.
- C3 and C4 results are copied from their leads' records, which are only partly in this repository. Both
  blocks in `HEART_SCSE2027/reported_results.json` still say `confirmed_by_lead: false`.
- C2's stress scale has not been checked with real users.

## What to do next

1. Run the chain with C3 on a machine that has its weights.
2. Run it on a physical phone, where configuration changes should not hang the system.
3. Repeat the C1 and C2 study with an app that uses the network, with C2's scale set to the device's idle speed.
4. C3 and C4 leads confirm their numbers in `reported_results.json`.

## Where the numbers come from

| Part | Source |
|---|---|
| C1 | `env testing/results/*.json` |
| C2 | `biometry/results/exp-03/`, `exp-05/` |
| C1 with C2 | `env testing/results/joint_c1_c2_experiment.json` |
| C3 | `vision_oracle/docs/C3_FINAL_EVIDENCE_AND_PP2_RUNBOOK.md` |
| C4 | `component4/docs/experiment-log.md` |
| The chain | `results/integration/` |

Older drafts in this folder (`HEART_IEEE_SCSE2027_*`, `main.tex`, `PAPER_DRAFT.md`) contain figures without a
source in the repository. Use `HEART_SCSE2027/` instead; its README explains which figures and why.
