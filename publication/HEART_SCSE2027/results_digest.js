// Turns result files into the numbers the paper quotes. Nothing here is typed by hand except labels.
//   C1: env testing/results/*.json          (measured in this repository)
//   C2: biometry/results/exp-0{3,5}/summary.json
//   C1+C2: env testing/results/joint_c1_c2_experiment.json (live joint sessions)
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

  // ---------------- C1: step synchronisation and attribution
  R.sync = J("step_sync_experiment.json");
  const ab = (tag, seed) => J(`attribution_benchmark_${tag}_seed${seed}.json`);
  R.ab_v1 = ab("v1_engine", 2027).methods; R.ab_v2 = ab("v2_engine", 2027).methods;
  R.ab_sessions = ab("v2_engine", 2027).sessions;
  R.loss_503 = R.loss_codes.filter((x) => x === "503").length; R.loss_n = R.loss_codes.length;

  // ---------------- C2: realism checks against published touch data, behaviour checks
  R.c2_exp03 = read("biometry", "results", "exp-03", "summary.json");
  R.c2_exp05 = read("biometry", "results", "exp-05", "summary.json");
  const ch = R.c2_exp05.checks;
  R.c2_checks_pass = Object.values(ch).filter(Boolean).length; R.c2_checks_total = Object.keys(ch).length;

  // ---------------- C1 + C2 joint sessions (optional until the run finishes)
  try { R.joint = J("joint_c1_c2_experiment.json"); } catch (e) { R.joint = null; }

  // ---------------- C3 / C4 (transcribed)
  const rep = JSON.parse(fs.readFileSync(path.join(__dirname, "reported_results.json"), "utf8"));
  R.c3 = rep.C3; R.c4 = rep.C4;
  return R;
};
