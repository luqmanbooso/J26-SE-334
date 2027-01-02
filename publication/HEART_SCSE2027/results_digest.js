// Turns result files into the numbers the paper quotes. Nothing here is typed by hand except labels.
//   C1: env testing/results/*.json          (measured in this repository)
//   C2: biometry/results/exp-0{3,5}/summary.json
//   C1+C2: env testing/results/joint_c1_c2_experiment.json (live joint sessions)
//   All four: results/integration/ (one live run of the whole chain)
//   C3, C4: reported_results.json (transcribed from the leads' notebook and log; see its _note)
const fs = require("fs");
const path = require("path");

module.exports = function (J, REPO) {
  const R = {};
  const read = (...p) => JSON.parse(fs.readFileSync(path.join(REPO, ...p), "utf8"));
  R.f1 = (x) => (Math.round(x * 10) / 10).toFixed(1);
  R.f2 = (x) => (Math.round(x * 100) / 100).toFixed(2);
  R.f0 = (x) => String(Math.round(x));
  R.pct = (x) => R.f0(100 * x) + "%";

  // ---------------- C1: live fidelity checks
  const live = J("live_verification_report.json");
  R.live_passed = live.passed; R.live_total = live.total;
  const ev = (feature) => (live.checks.find((c) => c.feature.startsWith(feature)) || {}).evidence || "";
  const num = (s, re) => { const m = s.match(re); return m ? parseFloat(m[1]) : NaN; };
  R.lat_base = num(ev("latency +1200"), /baseline=([\d.]+)/); R.lat_stress = num(ev("latency +1200"), /stressed=([\d.]+)/);
  R.cpu_base = num(ev("CPU 85%"), /baseline=([\d.]+)/); R.cpu_stress = num(ev("CPU 85%"), /stressed=([\d.]+)/);
  R.cpu_after = num(ev("CPU cleared"), /busy=([\d.]+)/);
  R.ram_before = num(ev("RAM 85%"), /MemAvailable (\d+)->/); R.ram_after = num(ev("RAM 85%"), /->(\d+) MB/);
  R.ram_total = num(ev("RAM 85%"), /of (\d+) MB/);
  R.loss_codes = (ev("packet loss 50%").match(/'(\d{3})'/g) || []).map((s) => s.slice(1, 4));

  // ---------------- C1 on a physical phone (same check suite)
  const ph = J("live_verification_report_physical_23129RAA4G.json"), phOv = J("overhead_report_physical_23129RAA4G.json");
  const phD = Object.values(phOv.injection_dispatch);
  const phMiss = ph.checks.filter((x) => x.ok === false);
  if (phMiss.length !== 1 || !phMiss[0].feature.startsWith("CPU 40%")) throw new Error("phone results changed: revise the phone text");
  R.phone = { passed: ph.passed, total: ph.total, skipped: ph.skipped, cpu40: parseFloat(phMiss[0].evidence.match(/busy=([\d.]+)/)[1]),
    over100: phD.filter((d) => d.max_ms > 100).length, actions: phD.length, worst_ms: Math.max(...phD.map((d) => d.max_ms)),
    duty: phOv.verdict.monitor_duty_pct_worst_round, p95_p: phOv.verdict.mann_whitney_p.p95_frame_ms };

  // ---------------- C1: step synchronisation and attribution
  R.sync = J("step_sync_experiment.json");
  const ab = (tag, seed) => J(`attribution_benchmark_${tag}_seed${seed}.json`);
  R.ab_v1 = ab("v1_engine", 2027).methods; R.ab_v2 = ab("v2_engine", 2027).methods;
  R.ab_sessions = ab("v2_engine", 2027).sessions;
  R.loss_503 = R.loss_codes.filter((x) => x === "503").length; R.loss_n = R.loss_codes.length;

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

  // ---------------- C2: realism checks against published touch data, behaviour checks
  R.c2_exp03 = read("biometry", "results", "exp-03", "summary.json");
  R.c2_exp05 = read("biometry", "results", "exp-05", "summary.json");
  const ch = R.c2_exp05.checks;
  R.c2_checks_pass = Object.values(ch).filter(Boolean).length; R.c2_checks_total = Object.keys(ch).length;

  // ---------------- C1 + C2 joint sessions (optional until the run finishes)
  try { R.joint = J("joint_c1_c2_experiment.json"); } catch (e) { R.joint = null; }

  // ---------------- all components in one run (results/integration, written by heart_pipeline)
  const dir = path.join(REPO, "results", "integration");
  const all = read("results", "integration", "tagdrop_all_stages", "heart_run.json"), af = all.failures[0];
  const gt = read("results", "integration", "generated_test_runs.json");
  const count = (rows, k) => rows.filter((r) => (r.kind || r.status) === k).length;
  const cfg = fs.readdirSync(path.join(dir, "configuration_changes")).map((d) => read("results", "integration", "configuration_changes", d, "heart_run.json"));
  if (all.failures.length !== 1 || !af.times_without_fault || af.attribution.attribution_basis !== "none" || af.c4.reproduced !== true || all.c3.screens !== 0)
    throw new Error("the integrated run changed: revise its text");
  R.chain = { taps: all.c2.taps, seen: af.times, without: af.times_without_fault,
    test: [count(gt.generated_test.runs, "app_crash"), gt.generated_test.runs.length],
    before: [count(gt.control.before_back_waited, "passed"), gt.control.before_back_waited.length],
    after: [count(gt.control.after, "passed"), gt.control.after.length],
    cfgRuns: cfg.length, cfgCut: cfg.filter((r) => r.cut_short).length, cfgTaps: cfg.reduce((n, r) => n + r.c2.taps, 0),
    cfgFailures: cfg.flatMap((r) => r.failures.map((f) => ({ pkg: r.package, ...f }))), cfgApps: new Set(cfg.map((r) => r.package)).size };

  // ---------------- C3 / C4 (transcribed)
  const rep = JSON.parse(fs.readFileSync(path.join(__dirname, "reported_results.json"), "utf8"));
  R.c3 = rep.C3; R.c4 = rep.C4;
  return R;
};
