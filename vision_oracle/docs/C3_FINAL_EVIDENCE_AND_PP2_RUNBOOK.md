# Component 3: final evidence and PP2 runbook

Owner: M.L. Booso (IT23452916). Last checked: 2 January 2027.

Every number below was read from the file named next to it. `evidence/` and `results/` are not in git, so the SHA-256 of each file is listed in section 7. Paths are relative to `vision_oracle/`.

## 1. Frozen model

| Item | Value |
|---|---|
| Adapter | `models/c3_v4_vision_3ep_frozen` on `Qwen/Qwen2-VL-2B-Instruct`, 4-bit NF4 |
| Weights SHA-256 | `df9a34c31147c345f4f7397c681a22b09ff821c99186245fe4ba37c6d53af0f7` (recomputed, matches the manifest) |
| Training | EXP-12 arm 3: 3 epochs, learning rate 1e-4, batch size 8, seed 42, 4,289 rows |
| Inference | image limit 262,144 pixels, default threshold 0.70, generation stops after the box |
| Peak GPU memory | 1,766.2 MiB allocated |

Source: `model_freeze_manifest.json` and `inference_contract.json` in the adapter folder. Thresholds were chosen on validation data only.

## 2. Detection on the held-out test set

425 screens: 232 with a defect, 193 clean. v4 was not tuned or selected on them. Source: `evidence/24_frozen_v4_final_test/FINAL_FROZEN_TEST_REPORT.json`.

ROC-AUC: **0.9199** [0.8939, 0.9437], against 0.8135 [0.7701, 0.8510] for the PP1 model (v3).

| Model and threshold | Precision | Recall | F1 | False alarms, 193 clean test screens | False alarms, 1,000 unseen-app screens (EXP-20) |
|---|---:|---:|---:|---:|---:|
| v4 at 0.18713 | 87.6% | 84.9% | 0.8621 | 14.5% | 18.2% |
| v4 at 0.50 | 90.6% | 74.6% | 0.8180 | 9.3% | 7.4% |
| **v4 at 0.70 (default)** | **91.9%** | **68.5%** | **0.7852** | **7.3%** | **3.9%** |
| v3 at 0.30075 (PP1 setting) | 68.2% | 89.7% | 0.7747 | 50.3% | 56.9% |
| v3 at 0.50 | 85.9% | 50.0% | 0.6322 | 9.8% | 10.6% |
| v3 at 0.70 | 98.4% | 26.3% | 0.4150 | 0.5% | 0.6% |

**How to state the improvement.** "56.9% down to 3.9%" compares the two default settings, which use different thresholds, and recall falls from 89.7% to 68.5% between them. At the same 0.70 threshold v3 raised fewer false alarms but found only 26.3% of defects. The "14.6x reduction" line in notebook 10 has the same limitation.

Exact McNemar tests, v4 against v3 on the same 425 screens: best validation thresholds 87 vs 29 screens only one model got right, p = 6e-08; default 0.70 against the PP1 setting 97 vs 63, p = 0.0089.

Defect type correct: 87.9% of 232 (OwlEye 93.9%, Rico 84.7%).

**If only 10% of screens had a defect**, precision at 0.70 would be 66%; at 5%, 48%; at 1.2%, 18% (same file, from test recall and the EXP-20 rate).

## 3. Localization and Android element (EXP-14)

Same report, 232 test defects, scored whether or not the defect was detected first.

| Screens | Method | IoU at least 0.5 | Correct Android `resource-id` |
|---|---|---:|---:|
| OwlEye, no layout (82) | Model box, v3 then v4 | 1.2% then **17.1%** | not possible without a layout |
| Rico, with layout (150) | A: model box only | 34.0% | 0% |
| Rico, with layout (150) | B1: nearest element | 44.0% | 66.3% (69/104) |
| Rico, with layout (150) | **B2: element chosen by defect type (used)** | **46.0%** | **66.3% (69/104)** |

- B2 is better than the model box alone (30 vs 12, p = 0.0079).
- **B2 is not shown to be better than B1** on this test set (7 vs 4, p = 0.55; same `resource-id` score). The gain comes from using the layout, not from the type rules.
- B2 takes 0.59 ms at the median on the CPU and no GPU memory.
- With detection at 0.70 included, B2 reaches the right element on 46.3% of the Rico defects that match a layout element.

The v3 figure of 1.2% (1 of 82) comes from `evidence/15_model_v3/` (EXP-09).

## 4. Comparison with baseline tools (EXP-22 part B)

The comparator is our own pixel diff (`local_vision_oracle/baseline_diff.py`). **It is not Applitools, and no Applitools accuracy figure exists in this project.** Validation screens, C3 at 0.70. Counts recomputed from `exp22_part_b_records.json` on 2 January 2027 and equal to the report.

| Scenario | Pixel diff | C3 | Better |
|---|---:|---:|---|
| Regression, clean baseline exists (150 defects) | 88.0% found | 66.0% found | **Pixel diff** (p = 0.00003) |
| First run, defect already in the baseline (150 defects) | 0% found | 66.0% found | C3, by construction |
| New screen, no baseline (150 defects, 110 clean) | cannot judge | 66.0% found, 1.8% false alarms | C3, by construction |
| Harmless content change, no ignore regions (110 clean) | 100% false alarms | 16.4% false alarms | C3 |
| Harmless content change, exact ignore regions (110 clean) | 0% false alarms | 16.4% false alarms | **Pixel diff** |

Temporal check (EXP-24, `evidence/20_temporal_veto/`): a flagged region that changed by less than 0.5% since the previous frame is not reported. On 150 test pairs this kept every defect when the box was exact, 91.3% with the box shifted by 50 of 1,000 units and 68.7% shifted by 100. Its effect on live false alarms (EXP-21) has not been measured.

## 5. Answering "does this already exist?"

Parts of it do. Say so first.

- **Applitools Eyes** compares with an approved baseline and is the better choice when one exists (section 4).
- **Minuku** (Hu et al., ASE 2025) already judges one mobile screenshot without a baseline using a fine-tuned open vision-language model, and has found real bugs in a deployed app. It gives no coordinates.
- So "no baseline", "fine-tuned vision-language model" and "runs locally" are **not** new on their own.

What C3 adds, as a combination not found in the papers read so far: the defect is resolved to an Android `resource-id`, tied to the stress action that led to it, and handed to C4 to build a regression test.

## 6. Integration after merging `develop` (`4d0aa66`), 2 January 2027

The live runs were made on the merge of `64a86f3`. The only later change on `develop` was C1's walkthrough page.

### Automated tests
CPU only, with the `c4` package importable and no Android device attached. These are the counts for the merge above. After the changes for the phone run, `tests/` has 106 passed, C2 525, C3 291 and C4 252, with no failures. After the freeze check was added, C3 has 310. With a phone attached C1 skips 7 more tests by design (234 passed, 8 skipped).

| Suite | Passed | Skipped |
|---|---:|---:|
| `tests/` (integration, including C2 to C3 to C4) | 104 | 0 |
| `env testing/tests/` (C1) | 241 | 1 |
| `biometry/tests/` (C2) | 525 | 0 |
| `vision_oracle/tests/` and `notebooks/old/pp1/` (C3) | 291 | 3 |
| `component4/tests/` (C4) | 252 | 3 |
| **Total** | **1,413** | **7** |

One C1 timing test (`test_monitor_backs_off_when_sampling_is_slow`) failed once while five suites ran at the same time. It passed in every run since.

Until 2 January, four of these tests passed on the development laptop only because C3's database held old captures with the same action names. C3's tests now use a temporary database and a fake phone, so they capture a screen every time and do not write to `results/`.

The desktop app starts, opens the C3 tab and runs its main loop without errors. Notebook 10 ran from start to end in 55 s.

### Live GPU, RTX 3050 Laptop
`evidence/25_post_merge_live_proof/gpu_proof.json`. Three runs per screen, with an Android emulator running on the same machine.

| Measure | Result |
|---|---|
| Cold load | 33.4 s |
| Clean screen, decision only | 564 ms median |
| Defective screen, decision, type, box and element | 7.0 s median (5.6 to 8.2 s, 9 runs over 3 screens) |
| Peak memory | 1,766 MiB allocated, 1,972 MiB reserved |
| Repeatability | identical scores in all three runs of each screen |

### Live C2 to C3 on an emulator
`evidence/25_post_merge_live_proof/live_session_summary.json`. Android 17 emulator, Google Clock, 20 stressed taps from `run_live_adaptive.py`, each sent over HTTP to C3.

| Measure | Result |
|---|---|
| Triggers captured | 20 of 20 (17 different screens) |
| Fresh hierarchy available | 20 of 20 |
| Capture and hierarchy | 2.96 s median, 3.16 s maximum (C2 waits up to 10 s) |
| Hierarchy read | 2.33 s median |
| Time between screenshot and hierarchy | 2.44 s median |
| Verdicts | 20 clean, highest score 0.144 |

No defect was seen in this app, so this run shows capture, timing and the absence of false alarms. It does not show detection on a real app.

An earlier attempt the same day recorded the launcher instead of the Clock app as the package. C3 was reading a `dumpsys` section that no longer has the focus line on Android 17. It is fixed in `services/capture_service.py` with a regression test, and the run above was made after the fix.

### Defect hand-over, C2 to C3 to C4
`evidence/25_post_merge_live_proof/defect_handover_15686_v3_null.json`. **The phone was replaced:** a stub returned held-out Rico screens with their layouts. The HTTP trigger, queue, GPU model, element matching, temporal check and hand-over were real.

1. Clean frame: clean, 0.035.
2. Same frame again: clean, 0.035.
3. Frame with an inserted null value: `data_binding_null`, 1.00, element `com.eventshigh.nearme.app:id/event_venue`, kept by the temporal check.
4. C3 wrote the verdict to `results/c4_inbox/` and the action trace to `results/c4_traces/`.
5. `python -m c4 journeys --source trace` read the trace: 1 journey, 3 steps, nothing rejected. C4 matched the verdict by session.

### Live C1 to C4 on a phone
`evidence/26_live_closed_loop/run5/summary.json` (SHA-256 `56877642292940153b5153f94ffe28bbed4a1ffe10b3b091b65134c518f81d1b`). OnePlus 3T, Android 9, connected by USB, 2 January 2027. The app is `vision_oracle/demo_app`. **Its bug is planted:** a failed request shows "null" instead of the event details.

C2 made 18 taps in three equal parts. C1 dropped all network requests in the second part only. C3 stored the fault name but its model saw only the screenshot, and the frozen model and the 0.70 threshold were unchanged. The app's own layout gave the true answer for each screen.

| Part | Screens showing "null" | Caught by C3 | Clean screens | False alarms |
|---|---:|---:|---:|---:|
| No fault | 0 | 0 | 6 | 0 |
| C1 network fault | 3 | 3 (0.998 each) | 3 | 0 |
| Fault removed | 0 | 0 | 6 | 0 |

- C3 wrote each defect to C4 with C1's fault name. `python -m c4 journeys` built a 10-step journey from the trace, and its failure message names the fault.
- The element is approximate: the box lands mostly on the "null" value, but C3 named the "Venue" label directly above it.
- Time between screenshot and layout: 3.66 s median, 8.40 s maximum. This phone often refuses to return a layout and has to be asked again, so the demo waits up to 45 s instead of C2's usual 10 s.
- C4's own hint list stayed empty. Its rules look only for words such as "timeout", not for C1's fault names.

**Every run made that day:** `trial` and `run1` stopped before the first tap (phone locked, then USB disconnected). `run2` finished, but C3 and C2 were given the previous screen's layout on some taps, because a failed layout read returned the old file. Judged by its screenshots, C3 caught 4 of 4 "null" screens with no false alarms, but one element was wrong. That bug is fixed in `common/adb.py` with tests. `run3` stopped when the phone refused the layout three times. `run4` and `run5` finished with the same result: 3 of 3 caught, 0 false alarms on 15 clean screens.

This shows the four components working together. It is one planted bug on two page designs, and the three "null" screens are the same page, so it is not an accuracy measurement.

### Frozen screens on a phone (FR3)
`evidence/27_live_freeze/`. Same phone and day. C3 reports `frozen_state` when two things are both true:
1. After its screenshot, C3 asks the app for an answer and gets none for at least 2 s (it stops asking at 3 s).
2. A second screenshot is the same as the first (average pixel difference of at most 0.005).

This is a rule, not the model. The model scored these screens about 0.003, because one picture cannot show a freeze. The finding's 0.96 is a fixed value, not a probability. C4 does not repair a test when C3 reports a freeze.

**The bug is planted:** the demo app's Refresh button blocks the app until the server answers. C1 delayed each request by 10 s in the second part. The app logged how long it was really blocked.

| Run | Taps | Real freezes (about 10 s each) | Caught | Other taps | False alarms |
|---|---:|---:|---:|---:|---:|
| `run1`, first version | 18 | 2 | **0** | 16 | 0 |
| `run2`, current rule | 18 | 2 | 2 | 16 | 0 |
| `run3`, layout skipped while frozen; stopped by a USB disconnect | 13 | 2 | 2 | 11 | 0 |

- **Why `run1` missed both:** it relied on C2's "frozen" signal, but C2 saw the button's press animation and reported "smooth". It also compared with the screen from the previous tap, which differed slightly.
- In `run2`, four of the other 16 taps were Refresh on a working network. Nothing visibly changed, and C3 correctly reported nothing.
- A healthy app answered in 0.03 to 0.10 s. In `run2` a frozen capture took 10.6 s, over C2's 10 s limit, because the layout read waited for the app. C3 now skips the layout while the app is frozen: 4.8 s in `run3`.
- "null" test repeated on the changed details page (`null_run1`): 4 of 4 caught, no false alarms on 14 clean screens.

**Limits:** one planted freeze of one length on one phone. A freeze that ends before C3 asks, or that lasts under 2 s, is not reported. An app that is waiting but still answers, such as an endless loading spinner, is not reported as frozen.

### Not run
- **Test generation with Qwen3.** Ollama is not installed on this machine. The automated test covers that step with a fixed reply in place of the model.
- **A bug that was not planted**, in an app we did not write.

## 7. Limits to state openly

- One training seed (42). No spread between seeds is known.
- No known naturally occurring bug in the test data: Rico defects were inserted, and the OwlEye screens come from its augmented split.
- Test labels have not been checked by a second person.
- One main finding is reported per screen.
- The EXP-20 screens are assumed clean.
- C4 receives the target's label as visible text when C2 has no `resource-id` for it. Labels that are not visible text will need C2's locator.

| Evidence file | SHA-256 |
|---|---|
| `evidence/24_frozen_v4_final_test/FINAL_FROZEN_TEST_REPORT.json` | `9e15f39fe3a6f52bfd1cc1618a38f6c7258ef25b92f18317081adf0270565563` |
| `evidence/24_frozen_v4_final_test/v4_frozen_test_scores.json` | `f5450e65115f46433818bd305c0961b001a6cdef11d97e2a06a2c712e73a2903` |
| `evidence/24_frozen_v4_final_test/v4_frozen_test_exp14.json` | `fb3c06daeeeb1f76d2a1bd099e75e7caa51317f5de5c70e6a427fd302c5ec8c3` |
| `evidence/22_baseline_diff/exp22_part_b_report.json` | `020d5626156c9b481186ebd321dfb3d085d9af66c4005eea6160d02b9a81524a` |
| `evidence/22_baseline_diff/exp22_part_b_records.json` | `7b55bbc0e25591fbb29b2861d80b97bbbc293b654f6c87e5783f35f1671e7418` |
| `evidence/25_post_merge_live_proof/gpu_proof.json` | `43c742b96cd8ac6620441e82f15320e50107a26be789d026574ec3dcd1c2bf69` |
| `evidence/25_post_merge_live_proof/live_session_summary.json` | `ef43285491825f070e76bcb6205782cc572b8a754774329aa55a0e49fa3579da` |
| `evidence/27_live_freeze/run1/summary.json` | `67e3054a87958c56bef6a317e94e1b53d18bd79781e1519458e28600c034b41d` |
| `evidence/27_live_freeze/run2/summary.json` | `a031cbc82d2b7752f07351fa7702b5d4720c73385247e664dcdc0dcdb0e1f93e` |
| `evidence/27_live_freeze/null_run1/summary.json` | `a07f8213b5991b1e41f3745b93727eef3c2b5b6569ebac2b71c4ef0c8989a666` |
| `evidence/25_post_merge_live_proof/defect_handover_15686_v3_null.json` | `c2ba8d0e38dbaf9b22d9ea3a9eb08f3a994bdd133796404df52bc3e7ca115c36` |

## 8. PP2 demo

The GPU holds one model at a time. Close the desktop app, server and notebook before starting another of them. Load the model before presenting: it takes about half a minute.

```powershell
cd D:\university\Resesarch\J26-SE-334
pip install -e component4        # once: makes `python -m c4` available
& "D:\Android\emulator\emulator.exe" -avd Medium_Phone -no-snapshot -gpu swiftshader_indirect
```

Leave that window open. Without `-gpu swiftshader_indirect` the emulator crashed on this laptop.

**A. Desktop app**
```powershell
python heart_desktop_app.py
```
Open `C3 · Vision Oracle`, inspect a saved screenshot from `vision_oracle\demo_inputs`, then the connected device. `Run E2E Pipeline` runs all components. A line starting `[C3 -> C4 HANDOVER]` appears only when a defect is found.

**B. Closed loop in the terminal**
```powershell
# Window 1: C3
python -m uvicorn vision_oracle.server:app --host 127.0.0.1 --port 8003

# Window 2: wait for "ready": true, then run C2
Invoke-RestMethod http://127.0.0.1:8003/health/ready
cd biometry
python run_live_adaptive.py --package com.google.android.deskclock --actions 8 --fast --no-confirm-stay --oracle-url http://127.0.0.1:8003 --out results/pp2_demo
cd ..

# C4 on the newest trace (written only when C3 finds a defect)
$trace = Get-ChildItem vision_oracle\results\c4_traces\*_latest_trace.json | Sort-Object LastWriteTime | Select-Object -Last 1
python -m c4 journeys --telemetry $trace.FullName --source trace --print
```
Eight actions take about three minutes. Clock is expected to be clean, so show C4 with the saved trace from section 6.

**C. All four components on a phone**

Install the demo app once (`vision_oracle/demo_app/README.md`). Unlock the phone, turn on Do Not Disturb and keep it plugged in. Start C3 as in B, then:
```powershell
python vision_oracle/live_demo.py --serial <serial from adb devices> --out vision_oracle/results/live_demo
$trace = Get-ChildItem vision_oracle\results\c4_traces\live-closed-loop-*_latest_trace.json | Sort-Object LastWriteTime | Select-Object -Last 1
python -m c4 journeys --telemetry $trace.FullName --source trace --print
```
It takes three to four minutes; `--taps 2` is shorter. Add `--fault latency` to show the frozen screen instead of "null". Say that the bug is planted. The fault is removed from the phone at the end. If the USB cable is pulled during the fault, run `adb shell settings put global http_proxy :0` after reconnecting, or the phone stays without internet.

**D. Notebook**
```powershell
code vision_oracle\notebooks\10_Live_Frozen_V4_Proof_Test.ipynb
```
Opens in VS Code. Run all cells. It shows the hash check, the test results, live verdicts and element matching.
