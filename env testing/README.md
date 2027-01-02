# Context-Aware Environmental Perturbation Engine Studio
**Research Project:** J26-SE-334 — Human Behavior-Aware Robustness Testing Framework for Mobile Applications (HEART)  
**Domain:** Software Systems & Technologies (SST)

---

## Overview

Modern mobile apps operate in highly unpredictable physical environments subject to fluctuating networks, background resource contention, and OS interruptions. Traditional mobile testing suites execute inside sanitized, static environments, failing to capture environment-induced edge cases and non-crash functional degradations.

The **Context-Aware Environmental Perturbation Engine** systematically orchestrates and injects synchronized environmental stressors into the test loop based on runtime state and semantic test steps, outputting structured perturbation event logs correlated to application failures.

### Key Research Novelty & Proposal Targets
1. **Semantic Test-Step Synchronization:** Rather than static context fuzzing, perturbations are injected at semantically critical moments within live test flows (e.g., WiFi $\leftrightarrow$ Mobile Data handover mid-transaction, battery drop during checkout).
2. **Adaptive Performance Feedback Loop:** Dynamically observes runtime performance signals (FPS drops, frame lag, network RTT surges) and adaptively escalates stress conditions.
3. **Environment-to-Failure Attribution Engine:** Correlates high-precision timestamped perturbation event logs with crash, ANR, and non-crash GUI defects to output root-cause attribution reports.
4. **Dual Hardware/Virtual Bridge:** Seamlessly drives physical Android devices/emulators via ADB, or falls back to a simulation mode that logs the commands without measuring anything (for offline tests).
5. **Overhead & Latency Targets:** injection latency < 100 ms and host overhead < 15%. The latency target is met by some stressors only; see the measured values in section 2b.
6. **Defect Exposure (open question):** the proposal's target is a >30% increase in detected defects. No result supports it. RQ3 ran on all 18 apps: stressed runs showed more ANRs on a slow emulator, but replay confirmed none as environment-dependent. In a separate replay of four documented Themis crashes, C1 triggered three in 5 of 5 runs (0 of 5 without it), but attribution (engine v2) named the right event in only 5 of those 15 crashes. On unseen crashes, v3 and v2 were both right on 2 of 4 (Themis), and v4 (the current engine) was right on 5 of 6 against 2 of 6 for v2 (F-Droid archive; exact McNemar p = 0.25), so an improvement is suggested but not established. v3 and v4 gave the same answers there.

---

## Architecture & Directory Structure

```text
env testing/
├── core/
│   ├── base.py                         # Base perturbation stressor abstraction (BaseStressor)
│   ├── adb_client.py                   # Hardware ADB bridge & virtual device fallback
│   ├── contracts.py                    # Versioned payload models (NFR-08); writes contracts/*.schema.json
│   ├── failure_reader.py               # Real crashes / native crashes / ANRs from logcat, on the host clock
│   ├── apk_parser.py                   # Package, version, SDK and launcher from the binary manifest
│   ├── event_logger.py                 # Telemetry logger with latency (<100ms) & overhead (<15%) tracking
│   ├── profile_parser.py               # YAML & JSON schema validator per Proposal Section 5
│   └── scheduler.py                    # Semantic step hooks & adaptive signal escalation scheduler
├── contracts/                          # Published JSON Schemas: c1.event/1, c1.attribution/1
├── profiles/                           # Standard YAML environmental stress scenario configurations
│   ├── 3g_network_drop.yaml            # 3G high-latency & packet loss scenario
│   ├── high_cpu_stress.yaml            # CPU starvation profile (up to 92%)
│   ├── thermal_throttling_battery_drain.yaml # Critical thermal state & 3% battery drop
│   ├── aggressive_multitasking_backgrounding.yaml # Calls, SMS and leaving the app
│   ├── configuration_changes.yaml      # Rotation, dark theme and font size, no load
│   └── compound_multi_factor_chaos.yaml # Compound multi-vector chaos scenario
├── stressors/
│   ├── system_stressor.py              # CPU load held at 10-98%, real RAM allocation + trim signal, disk I/O, battery & thermal
│   ├── device_stressor.py              # Backward-compatible alias for system_stressor
│   ├── network_stressor.py             # Bandwidth throttle, latency (Netem), packet loss, DNS fail & handovers
│   ├── interruption_stressor.py        # GSM calls, SMS push banners, app backgrounding, Doze & Standby
│   └── context_stressor.py             # Orientation, dark theme, locale (device/app), font scale, brightness, GPS
├── orchestrator.py                     # Central coordinator uniting all stressors, scheduling & attribution
├── attribution_engine.py               # Environment-induced failure attribution & correlation engine
├── run_live_suite.py                   # 7-stage live execution test suite
├── verify_live_device.py               # 45 live-device checks with independent adb readback
├── measure_overhead.py                 # FR-C1-08: C1's own overhead on a live device
├── experiment_perturbation_impact.py   # Empirical evaluation benchmark across 5 stress regimes
├── test_themis_app_chaos.py            # Step-synchronised demo script (run directly; holds no pytest tests)
├── generate_research_charts.py         # Publication chart generator (Figures 1, 2, 3)
├── server.py                           # FastAPI REST server bridging engine to React dashboard
├── start_c1_demo.bat                   # One-click presentation launcher
├── conftest.py                         # Puts C1 first on sys.path (vision_oracle also ships a `core` package)
├── evaluation/                         # SCSE 2027 experiments (RQ2 step sync, RQ3 defect exposure, RQ4 attribution)
├── tests/                              # Automated Pytest suite
│   ├── test_api_server.py              # FastAPI route tests
│   ├── test_stressors.py               # Unit tests for hardware, network, and interruption stressors
│   ├── test_profile_parser.py          # YAML/JSON schema validation and timeline compilation
│   ├── test_scheduler.py               # Unit tests for semantic hooks & adaptive signals
│   ├── test_attribution.py             # Unit tests for failure attribution engine
│   ├── test_live_verification_fixes.py # Regressions for defects found on a live AVD
│   ├── test_measurement_integrity.py   # Regressions from the 27 Dec 2026 audit
│   └── test_steps_and_monitor.py       # Named-step arming, app monitor, overhead guard
├── perturbation_event_log.json         # Timestamped perturbation audit log
├── results/
│   ├── experiment_results.json         # Empirical benchmark evaluation metrics
│   ├── fig1_latency_and_framerate.png  # Figure 1: Dual-axis latency vs framerate
│   ├── fig2_failure_rate_comparison.png# Figure 2: Defect exposure rate comparison
│   └── fig3_jank_frame_drop.png        # Figure 3: Non-crash GUI jank frame drop
└── requirements.txt                    # Component dependencies
```

---

## Features & Capabilities

| Module | Perturbation Capabilities | Mechanism / Commands |
|---|---|---|
| **Hardware Starvation** | Whole-device CPU held at 10% - 98% until cleared, RAM really allocated to a target % of MemTotal (200 MB floor), background disk I/O, battery level & thermal status | nice-19 sentinel workers (`/data/local/tmp/heart_cpu_worker.sh`), `dd if=/dev/urandom` holders + `am send-trim-memory`, `dd conv=fsync`, `dumpsys battery`, `cmd thermalservice` |
| **Network Chaos** | 2G/EDGE/LTE bandwidth throttling, latency (0 - 10,000 ms), packet loss and DNS failure (HTTP 503 / 502 via chaos proxy), WiFi $\leftrightarrow$ Cellular handovers | `network speed`, `network delay`, `LocalChaosProxy` + `adb reverse`, `cmd connectivity airplane-mode`, `svc wifi/data` |
| **Interruptions** | Ringing/accepting/declining incoming calls, SMS heads-up notifications, App backgrounding & resume, Doze mode & App Standby | `gsm call/cancel`, `sms send`, `input keyevent 3/5/6`, `dumpsys deviceidle force-idle` |
| **Context Fuzzing** | Portrait/Landscape/Reverse rotation, system dark mode, locale / RTL (device-wide Android 16+, per-app Android 13+), font scaling, brightness, GPS location shifts (recorded while an app requests location) | `settings put user_rotation`, `cmd uimode night`, `cmd locale set-device-locale` / `set-app-locales`, `settings put font_scale`, `geo fix` |
| **Dynamic Scheduler** | Arms a profile's step-tagged actions (`step: MID_TRANSACTION`) so they fire only when the test reaches that step (`trigger_step`); `IMMEDIATE` actions run at once; escalates stress on FPS drop | `arm_profile` / `trigger_step`, `POST /api/scheduler/arm` + `/api/scheduler/trigger_step` |
| **App Response Monitor** | Background sampling of the app under test every ≥2 s: frames, jank %, p50/p95 frame time per window (counter/histogram deltas, no resets), process alive, new ANR/fatal logcat lines; each sample lands in the perturbation timeline and failures feed attribution | `start_app_monitor`, `POST /api/telemetry/monitor/start`, `GET /api/telemetry/monitor`, `POST /api/attribution/from_monitor` |
| **Failure Attribution** | Blames stressors injected in the 3.5 s before a failure, else stressors still switched on at failure time (reduced confidence); for state failures, leaving, resuming or rotating the app stays a suspect for longer (v3), including a resume logged just before a reclaimed app's process starts (v4; fixed on a known crash, not yet confirmed on an unseen one). Known gap: crash types missing from the family table, such as `SecurityException`, are left unclassified; a type-only match for failures stamped before the session never counts as attributed; reports `attribution_basis` | `EnvironmentAttributionEngine` |

---

## Empirical Evaluation (SCSE 2027 paper)

All numbers below are measured on a live Android 16 AVD (Pixel 9 Pro image, unrooted) and are read
by `publication/C1_SCSE2027/build_paper.js` straight from the JSON files, so the paper and these files cannot drift.

| RQ | Question | Script | Result file |
|---|---|---|---|
| RQ1 | Do perturbations take effect, and what do they cost? | `verify_live_device.py`, `measure_overhead.py` | `results/live_verification_report.json`, `results/overhead_report.json` |
| RQ2 | Does step-armed injection hit the intended test step better than wall-clock schedules? | `evaluation/step_sync_experiment.py` | `results/step_sync_experiment.json` |
| RQ3 | Does C1 expose failures that identical Monkey exploration misses? (18 F-Droid apps planned, replay-validated; all 18 done) | `evaluation/defect_exposure_experiment.py` | `results/defect_exposure_experiment.json` |
| RQ4 | How accurate is failure attribution against ground truth and baselines? | `evaluation/attribution_benchmark.py` | `results/attribution_benchmark_<engine>_seed<seed>.json` |

RQ4 found two defects in the first attribution design (case-sensitive message matching; "last matching event
wins" ranking); `results/attribution_benchmark_v1_engine_*` keeps the scores from before the fix and
`*_v2_engine_*` the scores after it (seed 7 = development, seed 2027 = held out). `*_v3_engine_*` and `*_v4_engine_*` score the later revisions; v4 is the current engine.

v3 was tested on crashes it was not developed on: `evaluation/unseen_crash_experiment.py` explores 48 old Themis
releases and establishes each crash's cause by replay, and `evaluation/score_unseen.py` scores v2 and v3 on the same
records (`results/unseen_crash_scores.json`). Round 1 is complete; round 2 was stopped after 42 of 48 releases because
the host ran low on memory, and it found no new crash.

v4 was tested the same way on 100 old releases drawn at random from the F-Droid archive (`evaluation/fetch_fdroid_apps.py`,
`results/unseen_fdroid_apps.json`): run both scripts with `--fdroid` (`results/unseen_crash_scores_fdroid.json`). It found
9 distinct crashes, 6 with an established cause. None of the 6 was caused by leaving the app, so the v4 rule was not exercised.

> **Note on the older regime table.** `experiment_perturbation_impact.py` without a device runs a *simulated
> model* (`evaluation_mode: SIMULATED_MODEL`); its numbers are illustrations, not measurements, and are not used
> in the paper. `run_corpus_benchmark.py` is the live 5-regime sweep (`results/corpus_benchmark_results.json`);
> its latency metric saturates at gfxinfo's 4950 ms overflow bucket and its nominal baseline is already above the
> "UI degradation" threshold on the emulator, so the paper does not rely on it either.

---

## Execution & Quality Assurance

### 1. Run Automated Unit Test Suite
```bash
cd "env testing"
pytest tests/ -v        # writes nothing into the repository
# 5 API tests skip while a physical device/emulator is attached (they depend on live device state)
```

### 2. Verify Every C1 Feature on a Live Device (~4 min)
```bash
python verify_live_device.py            # optional: serial, e.g. emulator-5554
# 45 checks across FR-C1-01..07 + reset; each reads the device state back with a separate adb call.
# Report: results/live_verification_report.json
```
Latest run: 45/45 on 27 December 2026 (`results/live_verification_report_2026-12-27.json`). The papers read the 26 December
run (also 45/45) from `results/live_verification_report.json`; a new run overwrites that file.

### 2b. Measure C1's Own Overhead (FR-C1-08, ~8 min)
```bash
python measure_overhead.py 8           # rounds per condition
# Same scroll workload with C1 idle vs. the app monitor running (alternating rounds), plus
# per-stressor injection dispatch time. Report: results/overhead_report.json
```
Measured on a Pixel 9 Pro AVD, 8 rounds per condition:

| Run | Worst sampling duty (limit 10%) | App p95 frame time, idle → monitored | FR-C1-08 |
|---|---:|---:|---|
| 23 Dec 2026 (git history) | 9.7% (start-up sample not counted) | 114 → 110 ms (p = 0.71) | met |
| 26 Dec 2026 | 16.6% (start-up sample not counted) | 207 → 127 ms (p = 0.48) | **not met** |
| 27 Dec 2026, before the pacing fix (`overhead_report_2026-12-27_before_pacing_fix.json`) | 12.0% (start-up sample not counted) | 192 → 176 ms (p = 0.67) | **not met** |
| 27 Dec 2026, current code (`overhead_report.json`) | 8.0% (start-up sample counted) | 110 → 103 ms (p = 0.15) | met |

The monitor used to pace itself on the previous sample's cost, so a slower next sample broke the cap. It now budgets the
next sample at 1.5 x the slowest recent one and keeps the running total, start-up included, under 10%. The last run also
had a less loaded host (device CPU 47% busy when idle, against 72% in the run before it).

Median injection dispatch in the current run: SMS 1 ms, dark mode 34 ms, thermal 48 ms, latency 59 ms, font scale 65 ms, bandwidth 66 ms, battery 80 ms, RAM 138 ms, orientation 259 ms, CPU 446 ms.
Across all runs the medians range from 1 to 589 ms; RAM, orientation and CPU have never met the 100 ms target.

### 3. Run Multi-App Empirical Corpus Benchmark (Live AVD)
```bash
python run_corpus_benchmark.py
# Exports results/corpus_benchmark_results.json, test_findings_report.json, and test_findings_report.md
```

### 4. Generate Publication Figures for Research Paper
```bash
python generate_research_charts.py
# Generates high-res 300 DPI figures in results/:
# - results/fig1_latency_and_framerate.png
# - results/fig2_failure_rate_comparison.png
# - results/fig3_jank_frame_drop.png
```

### 5. Run the Step-Synchronised Demo
```bash
python test_themis_app_chaos.py
```

### 6. Run Live 7-Stage Perturbation Suite
```bash
python run_live_suite.py
```

### 7. Launch Full Studio (Backend + UI)
Double-click `start_c1_demo.bat` or run:
```bash
python server.py
# (Interactive Swagger docs: http://127.0.0.1:8001/docs)
```

---

## Contracts & Data Files (NFR-08)

- Every logged event carries `schema_version: "c1.event/1"` and every attribution report `"c1.attribution/1"`. The JSON
  Schemas in `contracts/` are generated from `core/contracts.py` (`python -m core.contracts`); a test fails if they drift.
- `attribution_basis` values: `causality_window`, `active_stressor`, `session_fallback` (failure stamped before the
  session: matched by type only, confidence halved) and `none`.
- `HEART_C1_DATA_DIR` moves the server's event log and attribution report out of this folder.
- `seed` in a profile makes packet loss and interruption schedules repeatable.
- Stress scenarios (`GET /api/scenarios`, `POST /api/scenarios/{id}/run`) are hypotheses. A run reports
  `FAILURE_OBSERVED`, `NO_FAILURE_OBSERVED`, `APP_NOT_INSTALLED` or `SIMULATED`, from the device's own log.
