// Turns env testing/results/*.json into the numbers the paper quotes. Nothing here is typed by hand
// except labels; if a result file changes, rebuilding the paper changes the text.
module.exports = function (J) {
  const R = {};
  const f1 = (x) => (Math.round(x * 10) / 10).toFixed(1);
  const f0 = (x) => String(Math.round(x));
  R.f1 = f1; R.f0 = f0;

  // ---------------- RQ1: live fidelity checks
  const live = J("live_verification_report.json");
  R.live = live;
  R.live_passed = live.passed; R.live_total = live.total;
  const byReq = {};
  live.checks.forEach((c) => { byReq[c.req] = byReq[c.req] || [0, 0]; byReq[c.req][1] += 1; byReq[c.req][0] += c.ok ? 1 : 0; });
  R.live_by_req = byReq;
  const ev = (feature) => (live.checks.find((c) => c.feature.startsWith(feature)) || {}).evidence || "";
  const num = (s, re) => { const m = s.match(re); return m ? parseFloat(m[1]) : NaN; };
  R.lat_base = num(ev("latency +1200"), /baseline=([\d.]+)/); R.lat_stress = num(ev("latency +1200"), /stressed=([\d.]+)/);
  R.cpu_base = num(ev("CPU 85%"), /baseline=([\d.]+)/); R.cpu_stress = num(ev("CPU 85%"), /stressed=([\d.]+)/);
  R.cpu_held = num(ev("CPU load still held"), /busy=([\d.]+)/); R.cpu_after = num(ev("CPU cleared"), /busy=([\d.]+)/);
  R.ram_before = num(ev("RAM 85%"), /MemAvailable (\d+)->/); R.ram_after = num(ev("RAM 85%"), /->(\d+) MB/);
  R.ram_used = num(ev("RAM 85%"), /used ([\d.]+)%/); R.ram_total = num(ev("RAM 85%"), /of (\d+) MB/);
  R.loss_codes = (ev("packet loss 50%").match(/'(\d{3})'/g) || []).map((s) => s.slice(1, 4));
  R.step_lat_base = num(ev("trigger_step(MID_TRANSACTION)"), /baseline=([\d.]+)/);
  R.step_lat_stress = num(ev("trigger_step(MID_TRANSACTION)"), /stressed=([\d.]+)/);

  // ---------------- C1 on a physical phone (same check suite)
  const ph = J("live_verification_report_physical_23129RAA4G.json"), phOv = J("overhead_report_physical_23129RAA4G.json");
  const phD = Object.values(phOv.injection_dispatch);
  const phMiss = ph.checks.filter((x) => x.ok === false);
  if (phMiss.length !== 1 || !phMiss[0].feature.startsWith("CPU 40%")) throw new Error("phone results changed: revise the phone text");
  R.phone = { passed: ph.passed, total: ph.total, skipped: ph.skipped, cpu40: parseFloat(phMiss[0].evidence.match(/busy=([\d.]+)/)[1]),
    over100: phD.filter((d) => d.max_ms > 100).length, actions: phD.length, worst_ms: Math.max(...phD.map((d) => d.max_ms)),
    duty: phOv.verdict.monitor_duty_pct_worst_round, p95_p: phOv.verdict.mann_whitney_p.p95_frame_ms };

  // ---------------- RQ1: overhead & dispatch
  const ov = J("overhead_report.json");
  R.ov = ov;
  R.dispatch = ov.injection_dispatch;
  // unit tests: junit XML written by `pytest tests --junitxml=results/c1_unit_tests.xml`
  try {
    const xml = require("fs").readFileSync(require("path").join(__dirname, "..", "..", "env testing", "results", "c1_unit_tests.xml"), "utf8");
    const a = (k) => parseInt((xml.match(new RegExp(`<testsuite[^>]*\\s${k}="(\\d+)"`)) || [0, "0"])[1], 10);
    R.unit = { tests: a("tests"), failures: a("failures"), errors: a("errors"), skipped: a("skipped") };
  } catch (e) { R.unit = null; }

  // ---------------- RQ4: attribution benchmark (held-out seed 2027; dev seed 7 for the record)
  const ab = (tag, seed) => J(`attribution_benchmark_${tag}_seed${seed}.json`);
  R.ab_v1 = ab("v1_engine", 2027); R.ab_v2 = ab("v2_engine", 2027);
  R.ab_v1_dev = ab("v1_engine", 7); R.ab_v2_dev = ab("v2_engine", 7);
  const m2 = R.ab_v2.methods, m1 = R.ab_v1.methods;
  R.ab_rows = [
    ["B1 last event", m2.B1_last_event],
    ["B2 type-matched last", m2.B2_type_matched_last],
    ["B3 window only (ablation)", m2.B3_window_only],
    ["C1 v1 (first design)", m1.C1_full_engine],
    ["C1 v2 (corrected)", m2.C1_full_engine],
  ];
  R.ab_n = R.ab_v2.methods.C1_full_engine.n;
  R.ab_sessions = R.ab_v2.sessions;

  // ---------------- RQ2 / RQ3 are added when their result files exist
  try { R.sync = J("step_sync_experiment.json"); } catch (e) { R.sync = null; }
  try { R.dx = J("defect_exposure_experiment.json"); } catch (e) { R.dx = null; }

  // ---------------- Themis: documented environment-triggered crashes, replayed with and without C1
  const th = J("themis_replay_experiment.json"), tb = Object.entries(th.bugs).map(([id, b]) => ({ id, ...b }));
  const full = tb.filter((b) => b.hits_with_c1 === b.runs_per_arm && b.hits_without === 0), rest = tb.filter((b) => !full.includes(b));
  if (tb.length !== 4 || full.length !== 3 || rest[0].id !== "AmazeFileManager#1837" || rest[0].hits_with_c1 !== 0 || !rest[0].hits_without
      || full.some((b) => b.id.startsWith("AnkiDroid") === (b.attributed_correctly === 0))) throw new Error("Themis results changed: revise the Themis text");
  R.themis = { bugs: tb, full, amaze: rest[0], runs: th.runs_per_arm, excluded: Object.keys(th.excluded).length,
    runsFull: full.reduce((n, b) => n + b.hits_with_c1, 0), attributed: full.reduce((n, b) => n + b.attributed_correctly, 0),
    decoy: full.reduce((n, b) => n + b.runs.filter((r) => r.hit && r.trigger === "DARK_MODE_TOGGLED").length, 0),
    p: Math.max(...full.map((b) => b.fisher_p_one_sided)), voids: tb.reduce((n, b) => n + b.void_runs, 0) };

  // ---------------- crashes the engine was not developed on (v2 and v3 scored on identical records)
  const us = J("unseen_crash_scores.json"), u1 = J("unseen_crash_experiment.json"), u2 = J("unseen_crash_experiment_round2.json");
  const evMiss = us.rows.filter((r) => r.causes.length);
  if (us.distinct_crashes !== 8 || us.scored !== 4 || evMiss.length !== 1 || evMiss[0].v3_ok || evMiss[0].v2_ok || u2.crashes.length !== 0
      || us.rows.some((r) => r.v2 !== r.v3)) throw new Error("unseen-crash results changed: revise the unseen-crash text");
  R.unseen = { apps: us.apps_tested, sessions: u1.sessions_per_app, round2: Object.keys(u2.apps).length, crashes: us.distinct_crashes,
    scored: us.scored, v2: us.methods.v2.all.correct, v3: us.methods.v3.all.correct, ci: us.methods.v3.all.ci95_pct,
    syn: J("attribution_benchmark_v3_engine_seed2027.json").methods.C1_full_engine.accuracy_overall_pct };

  // ---------------- second unseen set: old F-Droid releases (v2, v3 and v4 scored on identical records)
  const fs6 = J("unseen_crash_scores_fdroid.json"), fm = fs6.methods, fe = fs6.rows.filter((r) => r.causes.length);
  if (fs6.apps_tested !== 100 || fs6.distinct_crashes !== 9 || fs6.scored !== 6 || fe.length !== 3 || fm.v4.all.correct !== 5 || fm.v2.all.correct !== 2
      || fs6.rows.some((r) => r.v3 !== r.v4 || (r.v2_ok && !r.v4_ok) || r.causes.includes("leave"))) throw new Error("F-Droid unseen-crash results changed: revise the text");
  R.fdroid = { apps: fs6.apps_tested, sessions: J("unseen_crash_experiment_fdroid.json").sessions_per_app, crashes: fs6.distinct_crashes, scored: fs6.scored,
    v4: fm.v4.all.correct, v2: fm.v2.all.correct, last: fm.last_event.all.correct, ci: fm.v4.all.ci95_pct, ev: fe.length, ev4: fm.v4.caused_by_event.correct,
    p: 2 * Math.pow(0.5, fm.v4.all.correct - fm.v2.all.correct) };   // exact McNemar: every discordant crash favours v4

  R.api_endpoints = 64;
  R.abstract = "";   // filled by paper_eval.js once all numbers are known
  return R;
};
