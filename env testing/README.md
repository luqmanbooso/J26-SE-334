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
4. **Dual Hardware/Virtual Bridge:** Seamlessly drives physical Android devices/emulators via ADB, or falls back to a high-fidelity Virtual Device Simulator when running in decoupled environments.
5. **Strict Overhead & Latency Thresholds:** Guaranteed injection latency < 100 ms and host system overhead < 15% (avoiding emulator destabilization).
6. **Empirical Defect Exposure Gain:** Achieves >30% increase in defect detection rate on curated F-Droid and Themis benchmark apps.

---

## Architecture & Directory Structure

```text
env testing/
├── core/
│   ├── base.py                         # Base perturbation stressor abstraction (BaseStressor)
│   ├── adb_client.py                   # Hardware ADB bridge & virtual device fallback
│   ├── event_logger.py                 # Telemetry logger with latency (<100ms) & overhead (<15%) tracking
│   ├── profile_parser.py               # YAML & JSON schema validator per Proposal Section 5
│   └── scheduler.py                    # Semantic step hooks & adaptive signal escalation scheduler
├── profiles/                           # Standard YAML environmental stress scenario configurations
│   ├── 3g_network_drop.yaml            # 3G high-latency & packet loss scenario
│   ├── high_cpu_stress.yaml            # CPU starvation profile (up to 92%)
│   ├── thermal_throttling_battery_drain.yaml # Critical thermal state & 3% battery drop
│   ├── aggressive_multitasking_backgrounding.yaml # OS interruptions & call bursts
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
├── test_themis_app_chaos.py            # Live-device Themis demo script (run directly; holds no pytest tests)
├── generate_research_charts.py         # Publication chart generator (Figures 1, 2, 3)
├── server.py                           # FastAPI REST server bridging engine to React dashboard
├── start_c1_demo.bat                   # One-click presentation launcher
├── conftest.py                         # Puts C1 first on sys.path (vision_oracle also ships a `core` package)
├── evaluation/                         # SCSE 2027 experiments (RQ2 step sync, RQ3 defect exposure, RQ4 attribution)
├── tests/                              # Automated Pytest suite
│   ├── test_api_server.py              # FastAPI route tests (52)
│   ├── test_stressors.py               # Unit tests for hardware, network, and interruption stressors (16)
│   ├── test_profile_parser.py          # YAML/JSON schema validation and timeline compilation (6)
│   ├── test_scheduler.py               # Unit tests for semantic hooks & adaptive signals (3)
│   ├── test_attribution.py             # Unit tests for failure attribution engine (1)
│   ├── test_live_verification_fixes.py # Regressions for defects found on a live AVD (33)
│   └── test_steps_and_monitor.py       # Named-step arming, app monitor, overhead guard (17)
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
| **Failure Attribution** | Blames stressors injected in the 3.5 s before a failure, else stressors still switched on at failure time (x0.9 confidence); reports `attribution_basis` | `EnvironmentAttributionEngine` |

---

## Empirical Evaluation (SCSE 2027 paper)

All numbers below are measured on a live Android 16 AVD (Pixel 9 Pro image, unrooted) and are read
by `publication/C1_SCSE2027/build_paper.js` straight from the JSON files, so the paper and these files cannot drift.

| RQ | Question | Script | Result file |
|---|---|---|---|
| RQ1 | Do perturbations take effect, and what do they cost? | `verify_live_device.py`, `measure_overhead.py` | `results/live_verification_report.json`, `results/overhead_report.json` |
| RQ2 | Does step-armed injection hit the intended test step better than wall-clock schedules? | `evaluation/step_sync_experiment.py` | `results/step_sync_experiment.json` |
| RQ3 | Does C1 expose failures that identical Monkey exploration misses? (18 F-Droid apps, replay-validated) | `evaluation/defect_exposure_experiment.py` | `results/defect_exposure_experiment.json` |
| RQ4 | How accurate is failure attribution against ground truth and baselines? | `evaluation/attribution_benchmark.py` | `results/attribution_benchmark_<engine>_seed<seed>.json` |

RQ4 found two defects in the first attribution design (case-sensitive message matching; "last matching event
wins" ranking); `results/attribution_benchmark_v1_engine_*` keeps the scores from before the fix and
`*_v2_engine_*` the scores after it (seed 7 = development, seed 2027 = held out).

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
pytest tests/ -v
# 5 API tests skip while a physical device/emulator is attached (they depend on live device state)
```

### 2. Verify Every C1 Feature on a Live Device (~4 min)
```bash
python verify_live_device.py            # optional: serial, e.g. emulator-5554
# 45 checks across FR-C1-01..07 + reset; each reads the device state back with a separate adb call.
# Report: results/live_verification_report.json
```

### 2b. Measure C1's Own Overhead (FR-C1-08, ~8 min)
```bash
python measure_overhead.py 8           # rounds per condition
# Same scroll workload with C1 idle vs. the app monitor running (alternating rounds), plus
# per-stressor injection dispatch time. Report: results/overhead_report.json
```
Measured on a Pixel 9 Pro AVD (8 rounds each): app p95 frame time 114 → 110 ms (p = 0.71), jank 78.6 → 74.8 % (p = 0.13),
device CPU busy 48.4 → 51.9 % (+3.6 points, p = 0.04). Sampling occupied at most 9.7 % of wall time: the monitor never samples
faster than every 2 s and stretches its interval when a sample gets slow, so sampling stays under 10 %. Injection dispatch:
median 57-131 ms for network/battery/thermal/context, 254 ms for RAM, 477 ms for CPU.

### 3. Run Multi-App Empirical Corpus Benchmark (Live AVD)
```bash
python run_corpus_benchmark.py
# Exports results/corpus_benchmark_results.json, test_findings_report.json, and test_findings_report.md
```

### 2. Generate Publication Figures for Research Paper
```bash
python generate_research_charts.py
# Generates high-res 300 DPI figures in results/:
# - results/fig1_latency_and_framerate.png
# - results/fig2_failure_rate_comparison.png
# - results/fig3_jank_frame_drop.png
```

### 3. Run Themis Benchmark Chaos Test Flow
```bash
python test_themis_app_chaos.py
```

### 4. Run Live 7-Stage Perturbation Suite
```bash
python run_live_suite.py
```

### 5. Launch Full Studio (Backend + UI)
Double-click `start_c1_demo.bat` or run:
```bash
python server.py
# (Interactive Swagger docs: http://127.0.0.1:8001/docs)
```
