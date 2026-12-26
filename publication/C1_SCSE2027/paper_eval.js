// Sections IV-VI. All numbers come from R (results_digest.js).
module.exports = function (L) {
  const { P, H1, H1u, H2, figure, table, item, it, bd, code, R, add, c, CAMERA, runs, pt, Paragraph, AlignmentType } = L;
  const f1 = R.f1, f0 = R.f0;
  const D = R.dispatch, ov = R.ov;
  const med = (k) => f0(D[k].median_ms);

  // ============================================================ IV. EVALUATION
  add(H1("Evaluation"));
  add(P(["We answer four research questions. ", bd("RQ1"), " (fidelity and cost): do the perturbations take effect on a real Android system, and what do injection and monitoring cost? ", bd("RQ2"), " (synchronisation): does step-armed injection land a perturbation inside the intended test step more reliably than wall-clock scheduling? ", bd("RQ3"), " (exposure): does C1 expose failures that the same random exploration misses on a nominal device? ", bd("RQ4"), " (attribution): how often does the engine name the stressor that caused a failure, compared with simpler policies?"]));
  add(H2("Setup"));
  add(P(["All live experiments ran on an Android 16 (API 36) x86-64 Pixel 9 Pro emulator image with four virtual cores and " + f0(R.ram_total) + " MB of RAM, hosted on a laptop with an AMD Ryzen 7 7445HS CPU and 15 GB of RAM running Windows 11, through stock adb without root. The app corpus is the 18 F-Droid apps installed on the device (e.g. AntennaPod, K-9 Mail, NewPipe, Tasks, Aegis, Amaze File Manager). C1 is implemented in Python (about 5.4 k lines for the engine, stressors, attribution and API) with " + (R.unit ? `${R.unit.tests} automated unit and API tests (${R.unit.tests - R.unit.failures - R.unit.errors - R.unit.skipped} passing, ${R.unit.skipped} skipped because they need a detached device, ${R.unit.failures + R.unit.errors} failing)` : "an automated unit and API test suite") + ". Scripts and raw results for every experiment are part of the replication package, which will be released after review."]));

  // ---------------- RQ1
  add(H2("RQ1: Fidelity and Cost"));
  add(P(["A verification script applies every perturbation on the live emulator and then checks the effect with a separate adb call, instead of trusting what the stressor reports about itself. All " + R.live_total + " checks passed (" + R.live_passed + "/" + R.live_total + "). Table II shows representative read-backs: injected latency raised the measured TCP connect time from " + f0(R.lat_base) + " ms to " + f0(R.lat_stress) + " ms; an 85% CPU target drove device utilisation from " + f1(R.cpu_base) + "% to " + f1(R.cpu_stress) + "%, still " + f1(R.cpu_held) + "% after 65 s, and back to " + f1(R.cpu_after) + "% after clearing; RAM pressure cut available memory from " + f0(R.ram_before) + " MB to " + f0(R.ram_after) + " MB (" + f1(R.ram_used) + "% used); with 50% loss " + R.loss_codes.filter((x) => x === "503").length + " of " + R.loss_codes.length + " proxied requests failed. A step-armed latency hook raised connect time from " + f0(R.step_lat_base) + " to " + f0(R.step_lat_stress) + " ms only after its step fired, and ", code("reset_all"), " restored every setting."]));
  add(table("Live Read-Back of Perturbations and Median Dispatch Time", [
    ["Perturbation", "Independent read-back on device", "Dispatch (ms)"],
    ["Latency +1200 ms", `TCP connect ${f0(R.lat_base)} \u2192 ${f0(R.lat_stress)} ms`, med("latency")],
    ["Bandwidth EDGE", "473.6 kbit/s reported by console", med("bandwidth")],
    ["Loss 50% / DNS fail", `${R.loss_codes.filter((x) => x === "503").length}/${R.loss_codes.length} HTTP 503; 3/3 HTTP 502`, "\u2014"],
    ["CPU 85%", `busy ${f1(R.cpu_base)} \u2192 ${f1(R.cpu_stress)}%, ${f1(R.cpu_held)}% at 65 s`, med("cpu")],
    ["RAM 85%", `MemAvailable ${f0(R.ram_before)} \u2192 ${f0(R.ram_after)} MB`, med("ram")],
    ["Battery 5% / thermal", "level 5, unplugged; thermal status 4", `${med("battery")} / ${med("thermal")}`],
    ["Call, SMS, Doze, bg", "ringing, inbox, deviceidle, resumed", med("sms") + " (SMS)"],
    ["Rotation / theme / font", "user_rotation, night mode, font_scale", `${med("orientation")} / ${med("dark_mode")} / ${med("font_scale")}`],
    ["Locale (RTL) / GPS", "ar-EG device, de-DE per app; fix seen", "\u2014"],
  ], [1450, 2550, 1040], { align: ["l", "l", "c"] }));
  const dv = ov.verdict, idle = ov.idle, on = ov.monitor_on;
  const medians = Object.values(D).map((d) => d.median_ms);
  add(P(["Dispatch time (call to return, " + ov.rounds_per_condition + " repetitions each, including the adb round trip) is " + f0(D.sms.median_ms) + " ms for console commands such as SMS, " + f0(Math.min(D.thermal.median_ms, D.bandwidth.median_ms)) + "\u2013" + f0(Math.max(D.latency.median_ms, D.orientation.median_ms)) + " ms for network, battery, thermal and context settings, and " + f0(D.ram.median_ms) + " ms and " + f0(D.cpu.median_ms) + " ms for RAM and CPU, which start device-side workers. ", it("Most"), " perturbations therefore take effect well within a typical test step. CPU and RAM miss the 100 ms target we set in our requirements; C1 reports their dispatch time per hook, so a test can arm them one step earlier."]));
  add(P(["To measure C1's own overhead we repeated an identical scrolling workload on the Settings app " + ov.rounds_per_condition + " times with the monitor off and " + ov.rounds_per_condition + " times with it on, in alternating order. With the monitor on, the app's 95th-percentile frame time was " + f0(on.p95_frame_ms.mean) + " ms versus " + f0(idle.p95_frame_ms.mean) + " ms (Mann\u2013Whitney ", c("mwu"), " ", it("p"), " = " + dv.mann_whitney_p.p95_frame_ms.toFixed(2) + "), jank " + f1(on.jank_pct.mean) + "% versus " + f1(idle.jank_pct.mean) + "% (", it("p"), " = " + dv.mann_whitney_p.jank_pct.toFixed(2) + "), and device CPU utilisation " + f1(on.device_cpu_busy_pct.mean) + "% versus " + f1(idle.device_cpu_busy_pct.mean) + "% (", it("p"), " = " + dv.mann_whitney_p.device_cpu_busy_pct.toFixed(2) + "). Sampling occupied at most " + f1(dv.monitor_duty_pct_worst_round) + "% of wall time in any round (cap 10%)."]));
  R.rq1_summary = `all ${R.live_total} live read-back checks passed; most perturbations dispatch in ${f0(Math.min(...medians))}\u2013${f0(Math.max(D.latency.median_ms, D.orientation.median_ms))} ms, CPU and RAM in ${f0(D.ram.median_ms)}\u2013${f0(D.cpu.median_ms)} ms`;

  // ---------------- RQ2
  add(H2("RQ2: Step Synchronisation"));
  if (!R.sync || !R.sync.summary["CPU70/STEP_ARMED"]) throw new Error("RQ2 results missing");
  {
    const s = R.sync.summary, cal = R.sync.calibration, fp = R.sync.fisher_p_step_armed_vs_time_offset;
    const g = (k) => s[k];
    R.rq2 = { s, cal, fp };
    add(P(["We scripted a five-step Settings journey (open Settings, Network, Display, Sound, Battery); each step opens a screen with ", code("am start -W"), " and then waits for a log-normal human think time (median 1.2 s, seeded). The perturbation (system dark mode) must land in step 3, tagged ", code("MID_TRANSACTION"), ". We compare C1's step-armed hook with two wall-clock schedulers: ", it("time-offset"), ", fired at the offset where step 3 began in " + cal.runs + " calibration runs on the idle device plus a quarter of its mean duration (" + f1(cal.time_offset_s) + " s), as a fixed-offset chaos script would be tuned; and ", it("random-time"), ", fired uniformly within the calibrated journey (" + f1(cal.journey_s) + " s). Each scheduler ran " + R.sync.runs_per_cell + " times on the idle device and " + R.sync.runs_per_cell + " times while C1 held 70% CPU load, interleaved round-robin. A run is a hit when the injection completes inside step 3."]));
    add(figure("fig2_step_sync.png", ["When each injection completed, as a position within that run's step 3 (0 = start, 1 = end; shaded = hit). Filled markers hit, hollow markers missed; values beyond \u00B14 are drawn at the edge. Hit counts are printed above each scheduler."]));
    const runsOf = (load, sch) => R.sync.runs.filter((r) => r.load === load && r.scheduler === sch);
    const q = (xs, p) => { const v = [...xs].sort((x, y) => x - y); const i = (v.length - 1) * p; const lo = Math.floor(i); return v[lo] + (v[Math.min(lo + 1, v.length - 1)] - v[lo]) * (i - lo); };
    const s3 = (load) => R.sync.runs.filter((r) => r.load === load).map((r) => r.step_starts_s[2]);
    const disp = (load) => runsOf(load, "STEP_ARMED").map((r) => r.trigger_dispatch_ms);
    const jour = (load) => R.sync.runs.filter((r) => r.load === load).map((r) => r.journey_s);
    const armed = g("NOMINAL/STEP_ARMED").hits + g("CPU70/STEP_ARMED").hits, armedN = g("NOMINAL/STEP_ARMED").n + g("CPU70/STEP_ARMED").n;
    const off = g("NOMINAL/TIME_OFFSET").hits + g("CPU70/TIME_OFFSET").hits, rnd = g("NOMINAL/RANDOM_TIME").hits + g("CPU70/RANDOM_TIME").hits;
    R.rq2_tot = { armed, armedN, off, rnd };
    add(P(["Step-armed injection landed in step 3 in all " + armedN + " runs (" + g("NOMINAL/STEP_ARMED").hits + "/" + g("NOMINAL/STEP_ARMED").n + " idle, " + g("CPU70/STEP_ARMED").hits + "/" + g("CPU70/STEP_ARMED").n + " under load). The calibrated time offset hit only " + g("NOMINAL/TIME_OFFSET").hits + "/" + g("NOMINAL/TIME_OFFSET").n + " idle and " + g("CPU70/TIME_OFFSET").hits + "/" + g("CPU70/TIME_OFFSET").n + " under load (Fisher's exact test against step arming, ", it("p"), " = " + fmtP(fp.NOMINAL) + " and " + fmtP(fp.CPU70) + "), no better than random timing (" + g("NOMINAL/RANDOM_TIME").hits + "/" + g("NOMINAL/RANDOM_TIME").n + " and " + g("CPU70/RANDOM_TIME").hits + "/" + g("CPU70/RANDOM_TIME").n + "). The offset misses even on the idle device because step 3 does not begin at a fixed time: its start had an interquartile range of " + f1(q(s3("NOMINAL"), 0.25)) + "\u2013" + f1(q(s3("NOMINAL"), 0.75)) + " s across the idle runs (one run stalled for 88 s inside step 2), while the step itself lasted under two seconds. Under load the whole journey slowed from a median of " + f1(q(jour("NOMINAL"), 0.5)) + " s to " + f1(q(jour("CPU70"), 0.5)) + " s and step 3 began at a median of " + f1(q(s3("CPU70"), 0.5)) + " s, far from the " + f1(cal.step3_start_s) + " s seen during calibration, so the offset fired too early."]));
    add(P(["Synchronisation has a cost. Because ", code("trigger_step"), " waits for the hook, the test paused for a median of " + f0(q(disp("NOMINAL"), 0.5)) + " ms on the idle device and " + f0(q(disp("CPU70"), 0.5)) + " ms under load, with a worst case of " + f1(Math.max(...disp("CPU70")) / 1000) + " s when the loaded system was slow to apply the setting. For perturbations that must be in place before the next user action, this pause is what guarantees the ordering; tests that only need the perturbation to start can fire the hook asynchronously instead."]));
  }

  // ---------------- RQ3
  add(H2("RQ3: Defect Exposure"));
  if (R.dx && !R.dx.partial) require("./paper_rq3.js")(L, R);
  else if (process.env.DRAFT) { add(P(["[DRAFT: RQ3 results pending]"])); R.rq3_abstract = "[RQ3 pending]."; }
  else throw new Error("RQ3 results missing or partial");

  // ---------------- RQ4
  add(H2("RQ4: Attribution Accuracy"));
  const n = R.ab_n;
  add(P(["Real failures with a known environmental cause are rare (see RQ3), so we built a ground-truth benchmark as well. It generates perturbation sessions in the same event format that C1 logs: 3\u20138 stressor episodes over 60\u2013180 s, decoy stressors from other families (some injected just before the failure), monitor and scheduler noise every 2 s, and one failure whose cause is the only stressor of its family still in effect. The failure follows the cause either briefly (0.2\u20133 s, as a dropped socket would) or long after (4\u201360 s, as a memory kill or a timeout under sustained latency would). In some long-lag sessions a second stressor of the same family is switched on after the cause and cleared again before the failure (\u201Cpulse\u201D), and in 20% of sessions no stressor of the failure's family is active (\u201Cnull\u201D, correct answer: unclassified). We compare C1 with three policies: B1 blames the most recent injection; B2 the most recent injection of a family matching the failure class; B3 is C1 without the active-stressor replay (window only). Table III reports " + R.ab_sessions + " sessions from a held-out seed (" + n.short + " short-lag, " + n.long + " long-lag, of which " + n.pulse + " pulse, and " + n.null + " null)."]));
  add(table("Attribution Accuracy (%) on the Ground-Truth Benchmark", [
    ["Policy", "Short lag", "Long lag", "Pulse", "Null", "Overall"],
    ...R.ab_rows.map(([name, m]) => [name, f1(m.accuracy_short_lag_pct), f1(m.accuracy_long_lag_pct), f1(m.accuracy_pulse_sessions_pct), f1(m.null_correct_rejection_pct), f1(m.accuracy_overall_pct)]),
  ], [1700, 640, 640, 640, 640, 780]));
  const v1 = R.ab_v1.methods.C1_full_engine, v2 = R.ab_v2.methods.C1_full_engine, b2 = R.ab_v2.methods.B2_type_matched_last, b3 = R.ab_v2.methods.B3_window_only;
  add(P(["The benchmark was useful before it produced Table III. Our first design (C1 v1) scored only " + f1(v1.accuracy_overall_pct) + "% overall, about the same as the much simpler B2 (" + f1(b2.accuracy_overall_pct) + "%). Its errors pointed to two defects. First, failure messages were lower-cased but then searched for upper-case terms, so a crash reporting an ", code("UnknownHostException"), " was blamed on CPU load (network accuracy " + f1(v1.per_family_accuracy_pct.NET) + "%). Second, inside the window the last matching event won, so a rotation shortly before a lifecycle failure took precedence over a call that was still active (interruption accuracy " + f1(v1.per_family_accuracy_pct.INT) + "%). Section III-E describes the corrected design (v2): case-insensitive classification and one ranked candidate set. Both versions were scored on the development seed and on a held-out seed with the same outcome (v2 overall " + f1(R.ab_v2_dev.methods.C1_full_engine.accuracy_overall_pct) + "% and " + f1(v2.accuracy_overall_pct) + "%)."]));
  add(P(["V2 named the planted cause in every causal session, including all long-lag and pulse sessions, where window-only attribution (B3) and recency (B2) fail: B3 cannot see a cause injected more than 3.5 s before the failure, and B2 does not notice that the pulse was cleared. Its only errors were in null sessions (" + f1(v2.null_correct_rejection_pct) + "% correctly unclassified versus " + f1(b3.null_correct_rejection_pct) + "% for B3): all of them are lifecycle failures that v2 blames on an active rotation or memory stressor, which are admissible causes by design. The 100% figure needs a caveat. The generator builds in the assumption that one stressor of the failure's family is active, and v2's ranking relies on exactly that, so the benchmark checks the temporal reasoning (windows, clears, resets, decoys and noise) rather than whether the class-to-family table is right for real apps."]));

  // ============================================================ V. DISCUSSION / THREATS
  add(H1("Discussion and Threats to Validity"));
  add(P([bd("Internal validity. "), "Emulator timing depends on host load. We interleaved conditions (RQ1, RQ2), alternated arm order per app (RQ3) and re-ran the overhead measurement on a quiet host after a first run that overlapped with other host work had exceeded the monitor's duty cap; that run led to the seeded first interval described in Section III-D. RQ3 compares arms with identical Monkey seeds, but Monkey's events still depend on the screen state, so the two arms do not execute exactly the same event sequence. A first RQ3 attempt used 92% memory pressure; on the 3 GB emulator this froze the device for 14 minutes and then crashed the emulator, so we lowered the episode to 85% and re-ran all apps from scratch."]));
  add(P([bd("External validity. "), "We used one emulator image and 18 open-source apps; physical devices, vendor Android builds and commercial apps may react differently. Packet loss and DNS failure are emulated at the HTTP proxy, so apps that bypass the system proxy are only affected by the console-level latency and bandwidth shaping. Thermal status is set through the thermal service, which signals throttling to apps without heating the CPU."]));
  add(P([bd("Construct validity. "), "RQ3 counts crashes and ANRs only; non-crash degradations (frozen or clipped screens) need a visual oracle, which is the role of another component of our framework. RQ4's ground truth is synthetic, as discussed above."]));

  // ============================================================ VI. CONCLUSION
  add(H1("Conclusion"));
  add(P(["C1 makes the test environment a controllable, logged input. Binding perturbations to named test steps placed them in the intended step far more reliably than wall-clock schedules, the stressors take measurable effect on an unrooted device, and the attribution engine, once corrected with the help of a ground-truth benchmark, explains which active condition a failure belongs to. Future work will run the engine on physical devices, combine it with model-based explorers so that perturbations can be targeted at states the explorer reaches, and replace the hand-written class-to-family table with one learned from labelled crash reports."]));
  if (CAMERA) {
    add(H1u("Acknowledgment"));
    add(P(["The author thanks the supervisors and the other members of the research group at the Sri Lanka Institute of Information Technology for their guidance and for the components the engine integrates with. In line with IEEE policy, the author discloses that an AI assistant (Anthropic Claude) was used to help write evaluation scripts and to draft and edit parts of the text; the author reviewed all content, ran every experiment, and takes responsibility for the paper."]));
  }

  // ------------------------------------------------------------ abstract (written last, from the numbers)
  const s = R.rq2.s;
  R.abstract = "GUI testing tools for Android usually run apps on a stable, well-connected device, so failures that appear only when the network degrades, resources run short, an interruption arrives or the configuration changes are rarely exercised, and when they do appear it is unclear which condition caused them. We present C1, an environmental perturbation engine for unrooted Android devices and emulators. It covers four stressor families (network, system resources, interruptions and device context), binds perturbations to named test steps through declarative profiles instead of wall-clock offsets, monitors app responsiveness under a bounded overhead, and attributes each failure to the stressor most likely responsible by combining a causality window with a replay of which stressors are still in effect. On an Android 16 emulator, " + R.rq1_summary + ". In a five-step journey, step-armed injection landed in the intended step in " + (s["NOMINAL/STEP_ARMED"].hits + s["CPU70/STEP_ARMED"].hits) + " of " + (s["NOMINAL/STEP_ARMED"].n + s["CPU70/STEP_ARMED"].n) + " runs, against " + (s["NOMINAL/TIME_OFFSET"].hits + s["CPU70/TIME_OFFSET"].hits) + " for a calibrated time offset. " + R.rq3_abstract + " On a ground-truth benchmark of " + R.ab_sessions + " sessions the attribution engine identified the planted cause in all causal sessions and rejected " + f1(v2.null_correct_rejection_pct) + "% of null cases, after the benchmark exposed two defects that had limited our first design to " + f1(v1.accuracy_overall_pct) + "%.";
  const words = R.abstract.split(/\s+/).length;
  if (words > 300) throw new Error(`abstract has ${words} words (limit 300)`);
  console.log("abstract words:", words);

  function fmtP(p) {
    if (p >= 0.001) return p.toFixed(3);
    const [m, e] = p.toExponential(1).split("e");
    const sup = { "-": "\u207B", 0: "\u2070", 1: "\u00B9", 2: "\u00B2", 3: "\u00B3", 4: "\u2074", 5: "\u2075", 6: "\u2076", 7: "\u2077", 8: "\u2078", 9: "\u2079" };
    return m + "\u00D710" + e.split("").map((ch) => sup[ch] || "").join("");
  }
};
