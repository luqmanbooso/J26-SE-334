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
    ["C1 v2 (final)", m2.C1_full_engine],
  ];
  R.ab_n = R.ab_v2.methods.C1_full_engine.n;
  R.ab_sessions = R.ab_v2.sessions;

  // ---------------- RQ2 / RQ3 are added when their result files exist
  try { R.sync = J("step_sync_experiment.json"); } catch (e) { R.sync = null; }
  try { R.dx = J("defect_exposure_experiment.json"); } catch (e) { R.dx = null; }

  R.api_endpoints = 64;
  R.abstract = "";   // filled by paper_eval.js once all numbers are known
  return R;
};
