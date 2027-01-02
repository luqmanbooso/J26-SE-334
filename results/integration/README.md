# Live runs of the combined pipeline (2 January 2027)

Made with `python -m heart_pipeline` on an Android 11 emulator (`Themis_API_30`, software
rendering), on a laptop with an RTX 3050 (4 GB). Local paths were removed from the files; nothing
else was changed. Open `heart_run.html` in a folder for a readable report.

**C3 judged no screen in any of these runs.** Its base model and adapter were not on this machine.
The C3 lead ran C1, C2 and C3 together on a phone the same day; see "Live C1 to C4 on a phone" in
`vision_oracle/docs/C3_FINAL_EVIDENCE_AND_PP2_RUNBOOK.md`.

| Folder | What ran | Result |
|---|---|---|
| `tagdrop_all_stages` | C1, C2, C4 with execution, one command, finished code | One distinct crash, seen 3 times, once with no fault. C4's test (qwen3:8b, first attempt) made the app crash again. |
| `tagdrop_3g_and_interruptions` | C1, C2, journey only | The same crash, 3 times, once with no fault |
| `tagdrop_journey_walked_again` | C2 walks the saved journey | Both targets found, the crash came back |
| `configuration_changes` | 3 apps, rotation, dark mode and font size at 4 per minute | 4 complete runs (20 taps each) without a failure; `eu.pretix.pretixdroid_2` cut short after 2 taps |
| `configuration_changes_10_per_minute` | the same 3 apps, 12 taps each | 3 complete runs without a failure |
| `generated_test_runs.json` | C4's test of the crash, and a control test | crash again in 10 of 10; control passed 3 of 10 before the wait for Back, 10 of 10 after |

The app is TagDrop 4 from F-Droid. The crash is an `IllegalStateException` when READ BARCODE is tapped.

## What these runs do not show

- No crash **caused by the environment** was found by the pipeline. The three apps in
  `configuration_changes` are known to crash on rotation or dark mode (see C1's Themis experiments),
  but only on particular screens, which these short random walks did not show to have been reached.
- One crash in one app says that the chain works. It says nothing about how many defects HEART finds.

## Runs left out, and why

- Two earlier runs on TagDrop: one met a stale dialog and a dark screen, one stayed on an open menu.
  Both were faults of the pipeline and were fixed.
- An earlier run of `tagdrop_all_stages` with the same outcome (crash seen twice, once with no fault),
  replaced by this one, made with the finished code.
- Two batches of 12 runs with 10 configuration changes per minute: the emulator's system process hung
  (Android's watchdog) and the runs after that met a dead device.
- The sixth run of `configuration_changes` (`de.dennisguse.opentracks`, seed 2) never started: the
  system process had hung again during the fifth. The slower rate makes this rarer, not impossible.
