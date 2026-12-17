# HEART Environmental Mobile Testing — Findings & Root-Cause Attribution Report

**Generated:** 2026-12-13T14:59:16Z  
**Target Package:** `codes.swistak.batterymonitor`  
**Target Device:** Pixel_9_Pro (`emulator-5554`) — Virtual AVD

## 1. Executive Summary & Pipeline Latency Benchmarks

- **Total Perturbation Events Injected:** 1280
- **Mean Per-Stressor Injection Latency:** 114.55 ms
- **Mean Full-Cycle Latency (incl. resets):** 690.14 ms
- **Pipeline Latency Compliance (<100ms):** WARN
- **Host Overhead:** CPU 1.59% / Mem 0.14% (PASS)
- **Total Fatal Failures Analyzed:** 0
- **High-Confidence Attributions:** 0

## Visual Findings Dashboard & Empirical Charts

![HEART Empirical Findings Dashboard](results/heart_findings_chart_report.png)

## 2. Live Corpus Evaluation Summary

Evaluated **20** packages (`LIVE_DEVICE` | Uptime: `100.0%`).

| Regime | Mean Latency (ms) | Mean FPS | Jank Drop (%) | UI Degrad (%) | Crash/ANR (%) | Mann-Whitney p | Paired-t p |
|---|---:|---:|---:|---:|---:|---:|---:|
| `1_BASELINE_NOMINAL` | 573.62 | 18.38 | 75.25% | 88.33% | 0.0% | 1.0 | 1.0 |
| `2_NETWORK_DEGRADATION` | 839.65 | 22.94 | 66.91% | 85.0% | 0.0% | 0.8765 | 0.1829 |
| `3_HARDWARE_STARVATION` | 459.92 | 19.53 | 73.24% | 81.67% | 0.0% | 0.08747 | 0.1921 |
| `4_INTERRUPTION_BURST` | 1180.29 | 17.1 | 79.93% | 96.67% | 0.0% | 5.096e-08 | 0.01756 |
| `5_COMPOUND_MULTI_FACTOR` | 744.92 | 17.9 | 75.91% | 91.67% | 0.0% | 0.1938 | 0.2696 |

## 3. Root-Cause Failure Attribution Matrix

No runtime crashes or ANRs were observed during this sweep.
