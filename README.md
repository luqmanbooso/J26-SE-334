# HEART: Human Behavior-Aware Robustness Testing Framework for Mobile Applications

[![Python 3.10+](https://img.shields.io/badge/python-3.10+-3776AB.svg?style=flat&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.100+-009688.svg?style=flat&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com)
[![CustomTkinter](https://img.shields.io/badge/GUI-CustomTkinter-blue.svg?style=flat)](https://github.com/TomSchimansky/CustomTkinter)
[![Android ADB](https://img.shields.io/badge/Android-ADB%20%7C%20QEMU-3DDC84.svg?style=flat&logo=android&logoColor=white)](https://developer.android.com/tools/adb)
[![HuggingFace LoRA](https://img.shields.io/badge/VLM-Qwen2--VL--2B--Instruct-FFD21E.svg?style=flat&logo=huggingface&logoColor=black)](https://huggingface.co/)
[![CI/CD Pipeline](https://img.shields.io/badge/CI%2FCD-GitHub%20Actions-2088FF.svg?style=flat&logo=githubactions&logoColor=white)](.github/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

> **Research Project ID**: `J26-SE-334`  
> **Institution**: Faculty of Computing, Sri Lanka Institute of Information Technology (SLIIT)  
> **Domain**: Software Systems & Technologies (SST) / Mobile Software Engineering  
> **Academic Year**: 2026  

---

## 📌 Executive Summary

**HEART** (**H**uman B**e**havior-**A**ware **R**obustness **T**esting) is an enterprise-grade automated testing and fault-injection platform designed to stress-test Android mobile applications under authentic real-world conditions. 

Traditional mobile test suites only detect fatal binary crashes (`SIGSEGV`, uncaught exceptions) in ideal lab environments. In the real world, mobile applications suffer non-crash UI/UX failures: layout truncations, overlapping buttons, unresponsive taps under high CPU/memory load, and network flakiness.

**HEART unifies four complementary research pillars into a single test harness:**
1. **Context-Aware Environmental Perturbation**: Dynamic hardware and network chaos injection via ADB and Linux kernel stressors.
2. **Stress-Aware Interaction & Motor Degradation**: Fitts's Law-driven motor tremor, erratic touch scatter, and rapid swipe velocity mimicking stressed end-users.
3. **Localized Multimodal Vision-Semantic Oracle**: Air-gapped, edge-quantized Vision-Language Model (`Qwen2-VL-2B`) with domain LoRA adapters detecting non-crash GUI defects without access to source code.
4. **Self-Healing Telemetry & Regression Synthesizer**: Automated Appium test script synthesis from crash telemetry and Sentence-BERT semantic locator repair.

---

## 🏛️ The Four Research Pillars & Team

| Component | Research Focus | Lead Researcher | Student ID |
|---|---|---|---|
| **C1** | **Context-Aware Environmental Perturbation Engine** | G. L. S. Chanlaka | `IT23151260` |
| **C2** | **Stress-Aware Interaction & Motor Degradation Engine** | L. T. Jayawardhana | `IT23156760` |
| **C3** | **Localized Multimodal Vision-Semantic Oracle** | M. L. Booso | `IT23452916` |
| **C4** | **Self-Healing Telemetry & Regression Synthesizer** | H. N. Madubashini | `IT23192300` |

---

## 🔬 System Architecture

```
                                  +---------------------------------------+
                                  |       HEART Studio Desktop App        |
                                  |         (heart_desktop_app.py)        |
                                  +---------------------------------------+
                                        |                           |
                  +---------------------+                           +---------------------+
                  |                                                                       |
                  v                                                                       v
   +------------------------------+                                        +------------------------------+
   |   C1: Environmental Engine   |                                        |    C2: Interaction Engine    |
   | - Network Latency & Flakiness|                                        | - Biometric Motor Tremor     |
   | - CPU Throttling / RAM Load  |                                        | - Fitts's Law Spatial Error  |
   | - Battery / Thermal / Calls  |                                        | - Rapid Swipe & Dead Clicks  |
   | - FastAPI Server (Port 8001) |                                        | - Real-Time Touch Heatmaps   |
   +------------------------------+                                        +------------------------------+
                  |                                                                       |
                  +--------------------------------+--------------------------------------+
                                                   |
                                                   v
                                 +-----------------------------------+
                                 |  Target Android Device / Emulator |
                                 |  - High-Speed Console TCP (5554)  |
                                 |  - Persistent ADB Shell Daemon    |
                                 +-----------------------------------+
                                                   |
                  +--------------------------------+--------------------------------------+
                  |                                                                       |
                  v                                                                       v
   +------------------------------+                                        +------------------------------+
   |   C3: Vision-Semantic Oracle |                                        |     C4: Self-Healing Test    |
   | - Qwen2-VL-2B-Instruct + LoRA|                                        | - Telemetry-to-Test Pipeline |
   | - Non-Crash Defect Detection |                                        | - Sentry/Crashlytics Parser  |
   | - Layout Overlaps & Clipping |                                        | - Sentence-BERT Locator Heal |
   | - FastAPI Server (Port 8003) |                                        | - Appium Python Synthesizer  |
   +------------------------------+                                        +------------------------------+
```

---

## ⚙️ Component Deep-Dive

### 1. Component 1: Context-Aware Environmental Perturbation Engine (`C1`)
- **Device & Network Stressors** (no root needed; every item verified on a Pixel 9 Pro AVD, Android 16):
  - **Network Chaos**: emulator-console latency (`network delay`, 0 – 10,000 ms; +1200 ms measured as +1200 ms TCP connect time) and bandwidth (`network speed`: EDGE, UMTS, HSDPA, LTE), airplane / Wi-Fi-only / mobile-only modes and Wi-Fi→mobile handover. Packet loss and DNS failure go through C1's local chaos proxy (`adb reverse` + `http_proxy`): lost requests get HTTP 503 and DNS failures 502, so they affect proxy-aware HTTP(S) traffic, not raw sockets. On USB phones the proxy also applies latency and bandwidth.
  - **CPU & Memory Pressure**: whole-device CPU held at the target (10 – 98%) by nice-19 workers sized to the core count, until cleared; memory really allocated on the device (incompressible 64 MiB holders) until `MemAvailable` reaches the target, never below a 200 MB floor, plus `am send-trim-memory`.
  - **System Events & Interruptions**: incoming calls, SMS, app backgrounding, Doze, battery level and unplugged state, thermal status (`Normal` … `Critical`), background disk I/O.
  - **Context**: orientation, dark theme, font scale, brightness, GPS fix, and locale (device-wide on Android 16+, per-app on Android 13+).
- **High-Speed Screen Mirror & Interactive Fullscreen Engine**:
  - Direct TCP connection to emulator console socket (`127.0.0.1:5554`) delivering sub-100ms screencaps with zero subprocess spawning overhead.
  - Dedicated worker thread streaming at 25 FPS without UI freeze.
  - Resizable pop-out window with `F11` borderless True Fullscreen mode, on-screen Android navigation buttons (`PWR`, `VOL+`, `VOL-`, `BACK`, `HOME`, `RECENTS`), and real-time touch coordinate translation.
- **REST Microservice**: FastAPI server on `http://127.0.0.1:8001` with automated double-slash normalization middleware and live Swagger documentation.

### 2. Component 2: Stress-Aware Interaction Engine (`C2`)
- **Biomechanical Touch Modeling**: Implements modified Fitts's Law spatial dispersion models to emulate degraded user motor control under cognitive and physical stress.
- **Dynamic Interaction Anomalies**: Simulates micro-tremors, touch jitter, overshoot/undershoot spatial errors, rapid swipe velocity (>1000 px/s), and high-frequency dead clicks.
- **Visual Feedback**: Real-time radial ripples, displacement vectors, and contact point heatmaps overlaid directly onto the live mirror.

### 3. Component 3: Localized Multimodal Vision-Semantic Oracle (`C3`)
- **Quantized Vision-Language Model**: `Qwen2-VL-2B-Instruct` in 4-bit with a LoRA adapter trained on mobile GUI defects (`vision_oracle/models/c3_v4_vision_3ep_frozen`). Peak GPU memory 1.77 GB on an RTX 3050.
- **Non-Crash Defect Detection**: judges one screenshot without a stored baseline and reports component overlap, text truncation, missing components or unbound (`null`) data, with a region and, when a layout is available, the Android `resource-id`.
- **Local REST Service**: FastAPI on port 8003 (`/health/live`, `/health/ready`, `/api/oracle/trigger`, `/api/oracle/evaluate_device`). Screens never leave the machine.
- **Evidence and demo steps**: [`vision_oracle/docs/C3_FINAL_EVIDENCE_AND_PP2_RUNBOOK.md`](vision_oracle/docs/C3_FINAL_EVIDENCE_AND_PP2_RUNBOOK.md)

### 4. Component 4: Self-Healing Telemetry & Regression Synthesizer (`C4`)
- **Crash Telemetry Ingestion**: Ingests real-world crash logs (Sentry, Firebase Crashlytics) and reproduces failures deterministically as executable Appium Python scripts.
- **Semantic Locator Self-Healing**: Leverages Sentence-BERT embeddings to repair broken UI selectors when UI elements move, mutate, or are refactored across application versions.
- **Closed-Loop Verification**: Validates healed locators against live Android UI hierarchy dumps (`uiautomator dump`) before committing test updates.

---

## 📂 Repository Directory Layout

```
J26-SE-334/
├── heart_desktop_app.py        # Master unified desktop application (all 4 components)
├── heart_desktop.py            # Unified application launcher script
├── start_c1_demo_recording.bat # Automated 1-click launcher for AVD + Backend + Studio
├── run_heart_desktop_exe.bat   # Windows executable standalone runner
│
├── heart_pipeline/             # All four components as one run (python -m heart_pipeline)
│
├── env testing/                # Component 1 Backend Engine
│   ├── server.py               # FastAPI REST microservice (Port 8001)
│   ├── orchestrator.py         # Multi-factor perturbation orchestrator
│   ├── attribution_engine.py   # Causal failure attribution engine
│   ├── stressors/              # Modular hardware and network stressors
│   │   ├── network_stressor.py
│   │   ├── cpu_stressor.py
│   │   ├── battery_stressor.py
│   │   ├── thermal_stressor.py
│   │   └── interruption_stressor.py
│   ├── profiles/               # Standardized YAML compound perturbation profiles
│   │   ├── compound_multi_factor_chaos.yaml
│   │   ├── 3g_network_drop.yaml
│   │   ├── high_thermal_throttling.yaml
│   │   └── heavy_cpu_starvation.yaml
│   └── results/                # Evaluation reports, JSON event logs, and charts
│
├── biometry/                   # Component 2 Biometric Simulation
│   ├── biometric_simulator.py  # Fitts's law and Gaussian touch tremor engine
│   └── run_simulated_exp02.py  # Biometric stress experiment executor
│
├── vision_oracle/              # Component 3 Vision-Semantic Oracle
│   ├── server.py               # FastAPI VLM service (Port 8003)
│   └── inspector.py            # Multimodal defect localization logic
│
├── component4/                 # Component 4 Self-Healing Engine
│   ├── healing_pipeline.py     # End-to-end telemetry to test pipeline
│   ├── locator_healer.py       # Sentence-BERT semantic locator synthesizer
│   └── rerun_service.py        # Automated test verification runner
│
├── platform-tools/             # Embedded Android ADB and Fastboot binaries
├── postman/                    # Exported Postman API Collections & Environments
├── models/                     # Vision-Language Model weights & LoRA adapters
│   └── c3_lora_final/          # Committed LoRA adapter weights (adapter_model.safetensors)
├── .github/workflows/          # CI/CD Automated testing and syntax audit pipelines
│   └── ci.yml
└── tests/                      # Automated test suite (unit, integration, regression)
```

---

## 🚀 Quickstart & Execution Guide

### 1. Prerequisites
- **Operating System**: Windows 10/11, Ubuntu 22.04 LTS, or macOS 13+
- **Python**: `3.10` or higher (`3.11` / `3.13` supported)
- **Android SDK & Emulator**: Android Studio installed with an active AVD (e.g., `Pixel_9_Pro` running API 34+ with GPU acceleration enabled)
- **Hardware**: Dedicated GPU recommended (NVIDIA RTX 3050+ with 4GB+ VRAM for VLM inference)

### 2. Environment Setup

```powershell
# Clone the repository
git clone https://github.com/luqmanbooso/J26-SE-334.git
cd J26-SE-334

# Create and activate Python virtual environment
python -m venv venv
.\venv\Scripts\activate   # On Linux/macOS: source venv/bin/activate

# Install core dependencies
pip install --upgrade pip
pip install -r "env testing/requirements.txt" -r biometry/requirements.txt -r vision_oracle/requirements.txt
pip install -e component4 customtkinter pillow pyyaml psutil pytest pandas matplotlib httpx
```

---

### 3. Launching the Interactive Desktop Studio

Launch the unified HEART Diagnostics Studio (representing C1, C2, C3, and C4 with live hardware telemetry, high-speed AVD mirroring, and fullscreen controls):
```powershell
python heart_desktop_app.py
# Or via entrypoint launcher:
python heart_desktop.py
# Or via 1-click batch launcher (boots AVD, starts FastAPI backend, and opens Studio):
.\start_c1_demo_recording.bat
```

---

### 4. Running the Backend Services

#### C1 Perturbation Engine (Port 8001)
```powershell
cd "env testing"
python server.py
```
- **Service URL**: `http://127.0.0.1:8001`
- **Interactive Swagger Docs**: `http://127.0.0.1:8001/docs`
- **Health / Status Check**: `http://127.0.0.1:8001/api/status`

#### C3 Vision Oracle (Port 8003)
Download base `Qwen2-VL-2B-Instruct` model if running for the first time:
```powershell
python scripts/download_base_model.py
python -m vision_oracle.server
```
- **Service URL**: `http://127.0.0.1:8003`
- **Health Check**: `http://127.0.0.1:8003/health/live`

---

### 5. Run all four components

`heart_pipeline` is the whole framework as one command. The desktop app's **Run E2E Pipeline** ends with the same hand-over and writes the same report.

```powershell
pip install -e component4                                   # once
python -m heart_pipeline --package com.example.app          # phone or emulator attached, app installed
python -m heart_pipeline --package com.example.app --execute --heal   # also run C4's tests (needs Appium)
python -m heart_pipeline --package com.example.app --journey results/runs/<run>/c4/f1/<name>.json  # walk a failure again
python -m heart_pipeline --package com.example.app --practice         # no phone: computes, sends nothing
```

1. **C1** holds one profile after the other (`--profiles`, file names in `env testing/profiles`), then the healthy phone.
2. **C2** taps under each of them as the chosen persona.
3. **C3** judges the screen after every tap, and stores which of C1's events were in effect. Without the model (`scripts/download_base_model.py` and the LoRA adapter) screens are reported as not judged, never as clean. `--no-c3` skips it.
4. **C1** reads the app's crashes and ANRs from the device log and names the perturbation that can have caused each failure, or none. A failure that also happened on the healthy phone is never blamed on a perturbation.
5. **C4** turns every distinct failure into a journey and a test with the local `qwen3:8b` (Ollama). Without it only the journey is written.

Each run has a folder in `results/runs/` with `heart_run.html` (start here), `heart_run.json`, the event log, the traces and C4's output.

---

## 📡 REST API Reference (Component 1)

The C1 microservice exposes clean REST endpoints for remote test automation, CI/CD pipelines, and Postman execution.

### 1. System Status
- **Method**: `GET`
- **Endpoint**: `/api/status` (or `//api/status` via normalization middleware)
- **Response** (live device; `device.state` is read from the device, in simulation it is the simulator's state):
```json
{
  "status": "READY",
  "device": {
    "device_id": "emulator-5554",
    "is_simulated": false,
    "target_model": "Google sdk_gphone64_x86_64 (Android 16)",
    "state": {"source": "device", "battery_level": 100, "battery_temp": 250, "battery_unplugged": false,
              "network_mode": "online", "dark_mode": false, "orientation": 0, "locale": "en-US", "font_scale": 1.0}
  },
  "is_simulated": false,
  "target_model": "Google sdk_gphone64_x86_64 (Android 16)",
  "storage_backend": "sqlite",
  "active_events_count": 0
}
```

### 2. Apply a Compound Profile
- **Method**: `POST`
- **Endpoint**: `/api/perturbation/apply`
- **Request Body** (any profile field; omitted fields take the defaults in `StressConfigPayload`):
```json
{
  "name": "Checkout under 3G",
  "cpuStress": 85,
  "ramStress": 75,
  "latency": 1200,
  "packetLoss": 5,
  "dnsFailure": false,
  "thermalState": "Warn",
  "networkProfile": "2G / EDGE",
  "interruptionType": "Incoming Call",
  "locale": "ar-EG"
}
```
- **Response**: `{"status": "APPLIED", "profile_name": "...", "chaos_score": 53, "telemetry": {...}}`. Profile fields the engine cannot inject (e.g. `interruptionFreq`) are listed in the `PROFILE_APPLIED` event's `unapplied_fields`.

Single stressors have their own routes under `/api/stressor/` (`hardware/cpu`, `hardware/ram`, `network/latency`, `interruption/call`, `context/locale`, ...); see `/docs`.

### 3. Reset Perturbations
- **Method**: `POST`
- **Endpoint**: `/api/perturbation/reset`
- **Response**:
```json
{
  "status": "RESET_NOMINAL",
  "message": "All device hardware, network, and interruption stressors reverted to nominal baseline."
}
```

### 4. Causal Failure Attribution
- **Method**: `POST`
- **Endpoint**: `/api/perturbation/attribution` (and `/api/attribution/export_c4_seed` for C4 handover seeds)
- **Request Body**: failure time as `epoch_ms`, `failure_timestamp` (epoch seconds) or `timestamp` (ISO / `YYYY-MM-DD HH:MM:SS`, local time):
```json
{
  "failures": [
    {"id": "F1", "type": "TIMEOUT", "description": "SocketTimeoutException", "failure_timestamp": 1729851604.5}
  ]
}
```
- **Response**: one attribution per failure with `primary_trigger`, `confidence`, `compound_stress_factors` and `attribution_basis`:
  - `causality_window`: a matching stressor was injected in the 3.5 s before the failure.
  - `active_stressor`: a matching stressor injected earlier was still switched on (confidence × 0.9).
  - `latent_lifecycle`: an earlier rotation or return to the app that can fit the exception, longer ago than the window.
  - `session_fallback`: no temporal evidence; the most relevant stressor in the session (post-hoc exports with unaligned clocks).
- Each attribution also has the `trigger_event_id` and `trigger_parameters` of the event it names.
- `GET /api/perturbation/in_effect?at_epoch_ms=...` gives the ids of the events in effect at a time (default now). C2 attaches them to what it sends C3 (`run_live_adaptive.py --c1-url`).

### 5. Named Test Steps (for the C2/C4 test runner)
- `POST /api/scheduler/arm` with `{"profile": {...}}`: timeline entries tagged `step: IMMEDIATE` run now; every other step waits.
- `POST /api/scheduler/trigger_step` with `{"step": "MID_TRANSACTION", "context": {...}}`: fires that step's armed actions
  (`source: armed_profile`); unarmed steps fall back to the built-in demo presets (`source: builtin_preset`).
- `POST /api/journeys/arm` with `{"journey": <c4.journey/1>, "package_name": "..."}` arms the journey's hints as steps
  `STEP_<index>`; the answer lists what was armed and what C1 cannot repeat.
- `GET /api/scheduler/armed` lists armed steps. `POST /api/perturbation/reset` disarms them.

### 6. App Response Monitor
- `POST /api/telemetry/monitor/start` with `{"package": "com.example.app", "interval_sec": 2}` (minimum 2 s; the interval
  stretches automatically so sampling never takes more than 10 % of wall time).
- `GET /api/telemetry/monitor?limit=60`: latest window and history (frames, `jank_pct`, `ui_delay_ms` = p95 frame time,
  `app_alive`, `anr_flag`, `error_count`). Each sample is also an `APP_TELEMETRY` event in the perturbation timeline.
- `POST /api/telemetry/monitor/stop`; `POST /api/attribution/from_monitor` attributes the dead-process / ANR / fatal-error
  windows the monitor saw to the stressors that caused them.

---

## 🧪 Testing & CI/CD Pipeline

The project enforces quality and test validation through GitHub Actions:
- **Linting & Syntax**: `flake8` audit and `py_compile` across all Python entry points.
- **Unit & Integration Tests**: the suites of all four components (`env testing/tests`, `biometry/tests`, `vision_oracle/tests`, `component4/tests`) and the tests across them in `tests/`, of which `tests/test_heart_pipeline.py` covers every hand-over of the whole chain.
- **RQ1 Empirical Verification**: Validates statistical significance of non-crash defect discovery under compound environmental chaos.

Run tests locally:
```powershell
pytest                              # everything, from the repository root
pytest tests/test_heart_pipeline.py # only the chain C1 -> C2 -> C3 -> C1 -> C4
```

---

## 📦 Postman Collections

Pre-configured Postman collections are included in `postman/` and `env testing/`:
1. Import `postman/collections/HEART - Environmental Perturbation Engine REST API/` (or `env testing/HEART_API_Collection.postman_collection.json`).
2. Set `baseUrl` variable to `http://127.0.0.1:8001` (or `http://127.0.0.1:8000` when running `verify_api_live.py`).
3. Execute the collection:
   - `GET /api/status`
   - `POST /api/perturbation/apply`
   - `POST /api/perturbation/attribution`
   - `POST /api/perturbation/reset`

---

## 📄 License & Academic Attribution

Copyright © 2026 **HEART Framework Team**. All rights reserved.  
Developed under the **SLIIT Faculty of Computing** for Research Project **J26-SE-334**.
