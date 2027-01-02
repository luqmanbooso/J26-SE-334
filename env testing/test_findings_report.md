# HEART Environmental Mobile Testing — Findings & Root-Cause Attribution Report

**Generated:** 2027-01-01T05:53:44Z  
**Target Package:** `codes.swistak.batterymonitor`  
**Target Device:** Google sdk_gphone64_x86_64 (Android 16) (`emulator-5554`) — Virtual AVD

## 1. Executive Summary & Pipeline Latency Benchmarks

- **Total Perturbation Events Injected:** 1280
- **Mean Per-Stressor Injection Latency:** 249.74 ms
- **Mean Full-Cycle Latency (incl. resets):** 274.13 ms
- **Pipeline Latency Compliance (<100ms):** WARN
- **Host Overhead:** CPU 0.8% / Mem 0.17% (PASS)
- **Total Fatal Failures Analyzed:** 1
- **High-Confidence Attributions:** 0

## Visual Findings Dashboard & Empirical Charts

![HEART Empirical Findings Dashboard](results/heart_findings_chart_report.png)

## 2. Live Corpus Evaluation Summary

Evaluated **20** packages (`LIVE_DEVICE` | Uptime: `100.0%`).

| Regime | Mean Latency (ms) | Mean FPS | Jank Drop (%) | UI Degrad (%) | Crash/ANR (%) | Mann-Whitney p | Paired-t p |
|---|---:|---:|---:|---:|---:|---:|---:|
| `1_BASELINE_NOMINAL` | 1435.57 | 10.16 | 96.36% | 100.0% | 1.67% | 1.0 | 1.0 |
| `2_NETWORK_DEGRADATION` | 1073.07 | 10.0 | 90.26% | 100.0% | 0.0% | 0.2061 | 0.08904 |
| `3_HARDWARE_STARVATION` | 1205.45 | 10.25 | 87.61% | 100.0% | 0.0% | 0.4414 | 0.249 |
| `4_INTERRUPTION_BURST` | 1922.5 | 10.0 | 95.47% | 100.0% | 0.0% | 0.004057 | 0.01212 |
| `5_COMPOUND_MULTI_FACTOR` | 1393.12 | 10.04 | 95.64% | 96.67% | 0.0% | 0.7383 | 0.9523 |

## 3. Root-Cause Failure Attribution Matrix

| Failure ID | Type | Primary Environmental Trigger | Confidence |
|---|---|---|---:|
| `FAIL_1798782544232` | `ANR` | `UNCLASSIFIED_ENVIRONMENTAL_VARIATION` | 35% |
