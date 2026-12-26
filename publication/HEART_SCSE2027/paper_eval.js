// Section IV (evaluation), V (discussion and threats), VI (conclusion). Numbers come from R.
module.exports = function (L) {
  const { P, H1, H1u, H2, figure, table, it, code, R, CAMERA, add, c } = L;
  const { f0, f1, f2, pct } = R;
  const DRAFT = process.env.DRAFT === "1";

  add(H1("Evaluation"));
  add(P(["We ask five questions, one per component and one about two components acting together. ", it("RQ1"), " (C1): do the stressors take effect on an unrooted device, and does step arming place them in the intended step? ", it("RQ2"), " (C2): does the input model reproduce published touch data and the intended stress effects? ", it("RQ3"), " (C1 + C2): when C1 degrades the device, does C2\u2019s adaptive stress respond? ", it("RQ4"), " (C3): how well does the local oracle detect visual defects, and what does fine-tuning add? ", it("RQ5"), " (C4): are generated tests complete, and are locators repaired without false repairs?"]));
  add(P(["C1, C2 and the joint study ran on a Pixel 9 Pro emulator (Android 16, 4 cores, 3 GB RAM) on a laptop with a Ryzen CPU and an RTX 3050 GPU. C3 was trained and evaluated on the same model of laptop GPU (4 GB). C4\u2019s experiments used an Android 15 emulator and a laptop with a 2 GB GPU, on which the language model ran mostly on the CPU. Each component lead ran their own experiments; C3 and C4 numbers are taken from the leads\u2019 evaluation records."]));

  // ------------------------------------------------------------ RQ1
  add(H2("RQ1: C1 Stressors and Step Arming"));
  const s = R.sync.summary, cal = R.sync.calibration, fp = R.sync.fisher_p_step_armed_vs_time_offset;
  const fmtP = (p) => { if (p >= 0.001) return p.toFixed(3); const e = Math.floor(Math.log10(p)); const m = p / Math.pow(10, e);
    const sup = String(e).replace("-", "\u207B").replace(/\d/g, (d) => "\u2070\u00B9\u00B2\u00B3\u2074\u2075\u2076\u2077\u2078\u2079"[d]);
    return (Math.round(m * 10) / 10) + "\u00D710" + sup; };
  add(P(["A live check suite of " + R.live_total + " measurements passed " + R.live_passed + ". Examples: 1200 ms of injected latency raised the TCP connect time to a test host from " + f0(R.lat_base) + " to " + f0(R.lat_stress) + " ms; under 50% packet loss the proxy answered " + R.loss_503 + " of " + R.loss_n + " requests with HTTP 503; an 85% CPU target raised device load from " + f1(R.cpu_base) + "% to " + f1(R.cpu_stress) + "%, and clearing it returned load to " + f1(R.cpu_after) + "%; RAM pressure cut available memory from " + f0(R.ram_before) + " to " + f0(R.ram_after) + " MB of " + f0(R.ram_total) + " MB."]));
  add(P(["For step arming we scripted a five-step Settings journey with log-normal think times and required a dark-mode switch to land in step 3. A step-armed hook was compared with a fixed-offset schedule tuned on " + cal.runs + " calibration runs (" + f1(cal.time_offset_s) + " s) and with a random time within the journey, 15 runs each, on an idle device and under 70% CPU load. The step-armed hook landed in step 3 in " + s["NOMINAL/STEP_ARMED"].hits + "/15 and " + s["CPU70/STEP_ARMED"].hits + "/15 runs; the fixed offset in " + s["NOMINAL/TIME_OFFSET"].hits + "/15 and " + s["CPU70/TIME_OFFSET"].hits + "/15 (Fisher\u2019s exact test, ", it("p"), " = " + fmtP(fp.NOMINAL) + " and " + fmtP(fp.CPU70) + "); random times in " + s["NOMINAL/RANDOM_TIME"].hits + "/15 and " + s["CPU70/RANDOM_TIME"].hits + "/15. Wall-clock schedules miss because the step drifts: under load step 3 began at a median of " + f1(s["CPU70/STEP_ARMED"].median_step3_start_s) + " s instead of " + f1(s["NOMINAL/STEP_ARMED"].median_step3_start_s) + " s. The price is a pause in the test while the hook runs (median " + f0(s["NOMINAL/STEP_ARMED"].median_trigger_dispatch_ms) + " ms idle, " + f0(s["CPU70/STEP_ARMED"].median_trigger_dispatch_ms) + " ms under load)."]));
  const v2 = R.ab_v2, v1 = R.ab_v1;
  add(P(["Attribution was evaluated on " + R.ab_sessions.toLocaleString("en-US") + " synthetic sessions with a planted cause, decoys and noise (seed held out from development). C1 named the planted cause in " + f1(v2.C1_full_engine.accuracy_overall_pct) + "% of failures, against " + f1(v2.B1_last_event.accuracy_overall_pct) + "% for blaming the last event, " + f1(v2.B2_type_matched_last.accuracy_overall_pct) + "% for the last event of a matching type and " + f1(v2.B3_window_only.accuracy_overall_pct) + "% for a window-only ablation. Its first design scored " + f1(v1.C1_full_engine.accuracy_overall_pct) + "%; the benchmark exposed a case-sensitive class match and a ranking that preferred any in-window event over a more specific one, both of which we fixed."]));

  // ------------------------------------------------------------ RQ2
  add(H2("RQ2: C2 Input Realism"));
  const A = R.c2_exp03.A_spread_vs_width, B = R.c2_exp03.B_ellipse_orientation, C = R.c2_exp03.C_delay_shape;
  const g = R.c2_exp05.gesture, tm = R.c2_exp05.timing;
  add(P(["Touch spread was compared with the values Bi et al. report for 2.4, 4.8 and 7.2 mm targets ", c("ffitts"), ": the engine\u2019s sampled spreads (" + A.engine_sampled_mm.map((x) => x.toFixed(2)).join(", ") + " mm) are within " + A.max_abs_error_mm.toFixed(3) + " mm of the published ones (" + A.published_mm.map((x) => x.toFixed(2)).join(", ") + " mm), and a square-root law fits the published trend (", it("R"), { t: "2", sup: true }, " = " + f2(A.scaling_law_fits.sqrt.r2) + ") where a linear law does not (" + f2(A.scaling_law_fits.linear.r2) + "). The spread coefficient was itself taken from that study, so this checks that the implementation reproduces the model, not that the model generalises. The orientation of the scatter ellipse followed the approach angle within " + B.max_deviation_deg.toFixed(2) + "\u00B0 over eight angles. As stress rose from 0 to 1, the median inter-action delay fell from " + f2(C[0].median_s) + " to " + f2(C[C.length - 1].median_s) + " s while its skew rose from " + f2(C[0].skew) + " to " + f2(C[C.length - 1].skew) + ". All " + R.c2_checks_total + " behavioural checks of a 4000-sample-per-level study passed: from low to high stress, swipe deviation grew from " + f0(g.median_deviation_px["0.05"]) + " to " + f0(g.median_deviation_px["0.9"]) + " px, hesitations from " + pct(tm.hesitation_rate["0.05"]) + " to " + pct(tm.hesitation_rate["0.9"]) + " and rage taps from " + pct(tm.rage_rate["0.05"]) + " to " + pct(tm.rage_rate["0.9"]) + ", and setting \u03B1 = 0 removed every stress response, confirming that one coupling term carries it."]));

  // ------------------------------------------------------------ RQ3
  add(H2("RQ3: C1 and C2 Together"));
  if (R.joint && R.joint.sessions.length >= 4) {
    require("./paper_joint.js")({ ...L, f0, f1, f2, pct });
  } else if (DRAFT) {
    add(P(["[RQ3 joint results pending]"]));
  } else {
    throw new Error("joint C1+C2 results missing or incomplete");
  }

  // ------------------------------------------------------------ RQ4
  add(H2("RQ4: C3 Visual Defect Detection"));
  const m = R.c3.models, mc = R.c3.mcnemar_p, ef = R.c3.efficiency_v3, tc = R.c3.type_correct_v3;
  add(P(["C3 was trained on " + R.c3.training_examples.toLocaleString("en-US") + " examples; its decision threshold was chosen on " + R.c3.val_screens + " validation screens and the " + R.c3.test_screens + " test screens (" + R.c3.test_by_source.Rico + " Rico, " + R.c3.test_by_source.OwlEye + " OwlEye; Rico splits are grouped by app and OwlEye screens were checked for near-duplicates across splits) were scored once. Table II compares the shipped adapter with the untrained base model, an earlier adapter and a fusion variant that also reads the view hierarchy as text."]));
  const row = (name, x) => [name, f2(x.auc) + " [" + f2(x.ci[0]) + ", " + f2(x.ci[1]) + "]", f2(x.f1), f2(x.precision), f2(x.recall), pct(x.false_alarm)];
  add(table("C3 defect detection on 425 test screens", [
    ["Model", "AUC [95% CI]", "F1", "Prec.", "Recall", "False alarm"],
    row("Base, untrained", m.base_screenshot_only),
    row("Earlier adapter", m.v1_shipped),
    row("Fusion variant", m.v3_fusion),
    row("C3 (vision)", m.v3_vision),
  ], [1150, 1450, 430, 470, 510, 640], { align: ["l", "c", "c", "c", "c", "c"] }));
  add(P(["Fine-tuning made the difference: the base model flagged only " + pct(m.base_screenshot_only.recall) + " of defective screens, while C3 reached an AUC of " + f2(m.v3_vision.auc) + " (McNemar ", c("mcnemar"), " ", it("p"), " < 0.001 against the base and ", it("p"), " = " + mc.v3_vs_v1.toFixed(3) + " against the earlier adapter). Its operating point favours recall (" + f2(m.v3_vision.recall) + ") at the cost of a " + pct(m.v3_vision.false_alarm) + " false-alarm rate on clean screens; a threshold of 0.40 gives " + f2(R.c3.v3_vision_thr_0_40.precision) + " precision, " + f2(R.c3.v3_vision_thr_0_40.recall) + " recall and " + pct(R.c3.v3_vision_thr_0_40.false_alarm) + " false alarms. Adding the hierarchy as text did not help (AUC " + f2(m.v3_fusion.auc) + "). Training and test AUC were similar (" + f2(R.c3.leakage.train_auc_200) + " vs " + f2(m.v3_vision.auc) + ") and no image was shared between splits. The type was named correctly for " + tc.data_binding_null + " null-binding, " + tc.component_overlap + " overlap and " + tc.missing_component + " missing-component defects but only " + tc.text_truncation + " truncations, and boxes were loose (IoU \u2265 0.5 for " + pct(R.c3.localisation_v3.iou_ge_0_5) + "), although their vertical centre was usually close (median error " + R.c3.localisation_v3.median_vertical_centre_error_per_1000.Rico + "/1000 on Rico). The defect decision took a median of " + ef.decision_median_s.toFixed(2) + " s and type plus box " + f1(ef.type_box_median_s) + " s, with " + ef.peak_gpu_gb.toFixed(2) + " GB peak GPU memory."]));

  // ------------------------------------------------------------ RQ5
  add(H2("RQ5: C4 Test Synthesis and Healing"));
  const sb = R.c4.synthesis_before, sa = R.c4.synthesis_after, hs = R.c4.healing_sbert, rp = R.c4.release_pairs;
  add(P(["Synthesis used the " + R.c4.dataset.split(":")[1].trim() + " of AndroR2 ", c("andror2"), ". The first prompt produced a script for all 21 journeys but kept only " + sb.steps_kept + " steps (" + sb.steps_kept_pct + "%): in 13 journeys the model returned a single step. With the coverage check, a one-step-per-event prompt and generation in parts, all " + sa.steps_kept + " steps were kept and all 21 scripts were complete on the first attempt (median " + sa.median_s + " s per journey). Replaying six of them on an Android 15 emulator passed " + R.c4.replay.passed + "; four failures were install or launch problems of apps built for Android 6\u20138, so replay mainly measured the emulator\u2019s compatibility."]));
  const hrow = (name, x) => [name, f1(x.accuracy) + "%", f1(x.false_repair) + "%", f1(x.missed) + "%"];
  add(table("C4 locator healing, 68 in-scope scenarios (Sentence-BERT)", [
    ["Method", "Accuracy", "False repair", "Missed heal"],
    hrow("Structure only", hs.B1_structure_only),
    hrow("Semantic only", hs.B2_semantic_only),
    hrow("C4, telemetry only", hs.B4_proposed_telemetry_only),
    hrow("C4 (proposed)", hs.B3_proposed),
  ], [1900, 850, 950, 950], { align: ["l", "c", "c", "c"] }));
  add(P(["Healing was evaluated on " + R.c4.healing_scenarios.total + " controlled mutations of four real device screens (Table III). C4 made no false repair and refused all " + R.c4.removed_elements_refused.split("/")[1] + " cases in which the element had been removed, whereas ranking by meaning alone made " + f1(hs.B2_semantic_only.false_repair) + "% false repairs. Structural rules alone scored " + f1(hs.B1_structure_only.accuracy) + "%, matching or beating the full method, because " + "60 of the 68 scenarios are text changes that structure resolves; the set does not show what the semantic layer adds. On a real replay failure C4 correctly refused, because the screen was a system dialog. Finally, across " + rp.pairs + " pairs of real releases of " + rp.apps + " apps, no locator broke between releases, so healing of a real release change remains to be demonstrated."]));

  // ============================================================ V. DISCUSSION AND THREATS
  add(H1("Discussion and Threats to Validity"));
  add(P([it("What the components gain from each other. "), "RQ1 and RQ3 show that the environment and the user model can be driven together and measured on one device, and the shared event log let C2\u2019s analysis place each of its arms against C1\u2019s actions without extra instrumentation. The verdict contract lets C4 refuse a repair when C3 reports that the expected element is missing, which is exactly the case where an automatic repair would hide a defect. We have tested the C3 to C4 hand-over with contract tests and the C1/C2 pair live; a single campaign in which C3 judges screens captured during C1/C2 sessions and C4 generates tests from them is the next step."]));
  add(P([it("Internal validity. "), "Emulator timing depends on host load; we interleaved conditions and replicated the joint sessions in ABBA order. C2\u2019s spread coefficient comes from the study it is compared with, and its stress thresholds were set for 60 Hz devices. C3 and C4 results come from the leads\u2019 records, which are not all in the shared repository. ", it("External validity. "), "C1, C2 and the joint study used one emulator image, and RQ3 one app; physical devices may react differently. C3 was evaluated on public datasets, not on screens captured under HEART, and C4 on a public bug dataset and four screens. ", it("Construct validity. "), "C2\u2019s realism is checked against published summary statistics, not against people using the apps; C3\u2019s boxes are loose, so its localisation should be read as a pointer to a region."]));

  // ============================================================ VI. CONCLUSION
  add(H1("Conclusion"));
  add(P(["HEART joins four pieces that robustness testing of mobile apps usually treats separately: the conditions the device is in, the way a stressed person touches it, an oracle that looks at the screen, and the conversion of real failures into tests that survive UI change. Each component was compared with simpler baselines and beat them on most measures; C1 and C2 ran together on a live device, though that study could not yet confirm their coupling; and the negative results are reported as such. Future work will run all four components in one campaign on physical devices, calibrate C2\u2019s stress thresholds with user data, and evaluate healing on longer tests across more releases."]));

  if (CAMERA) {
    add(H1u("Acknowledgment"));
    add(P(["We thank our supervisors for their guidance. An AI assistant (Anthropic Claude) was used to help write evaluation scripts and to draft and edit parts of the text; the authors reviewed all content, ran every experiment and take responsibility for the paper."], { noIndent: true }));
  }

  // ------------------------------------------------------------ abstract (assembled from the same numbers)
  R.abstract = [
    "Automated GUI testing of Android apps usually runs on a quiet device with exact taps and treats only crashes as failures, so failures that need a degraded environment, a hurried user or a visual check are missed, and crash reports from the field are turned into tests by hand. We present HEART, a framework of four components that share one device, one event log and two data contracts.",
    "C1 applies network, system, interruption and context stressors at named test steps and attributes failures to them; C2 generates human-like touches whose scatter and timing follow a stress state driven by the app\u2019s measured responsiveness; C3 detects visual defects with a fine-tuned 2-billion-parameter vision-language model that runs offline on a 4 GB laptop GPU; and C4 turns crash journeys into Appium tests and repairs broken locators only when the match is unambiguous.",
    "In our evaluation, step-armed perturbations landed in the intended step in " + s["NOMINAL/STEP_ARMED"].hits + "/15 and " + s["CPU70/STEP_ARMED"].hits + "/15 runs against " + s["NOMINAL/TIME_OFFSET"].hits + "/15 and " + s["CPU70/TIME_OFFSET"].hits + "/15 for a tuned wall-clock schedule; C2 reproduced published touch spreads within " + A.max_abs_error_mm.toFixed(3) + " mm; " + (R.joint_abstract || "[joint result]") + " C3 reached an AUC of " + f2(m.v3_vision.auc) + " on " + R.c3.test_screens + " held-out screens against " + f2(m.base_screenshot_only.auc) + " for the untrained model; and C4 kept all " + sa.steps_kept.split("/")[1] + " steps of 21 crash journeys and made no false locator repair in " + R.c4.healing_scenarios.in_scope + " scenarios. We also report negative results, including a fusion variant of C3 that underperformed and the absence of real locator breaks across release pairs.",
  ].join(" ");
  const words = R.abstract.split(/\s+/).length;
  if (words > 300) throw new Error("abstract has " + words + " words (limit 300)");
  console.log("abstract words:", words);
};
