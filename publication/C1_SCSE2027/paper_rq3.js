// RQ3 text and table, generated from results/defect_exposure_experiment.json.
module.exports = function (L, R) {
  const { P, table, it, bd, code, add } = L;
  const dx = R.dx, S = dx.summary;
  const apps = dx.apps;
  const short = (pkg) => pkg.split(".").slice(-1)[0];

  // Every treatment-only signature with its validation and attribution.
  const found = [];
  for (const [pkg, a] of Object.entries(apps)) {
    for (const v of a.treatment_only_validated) {
      const f = a.treatment.failures.find((x) => x.signature === v.signature) || {};
      found.push({ pkg, ...v, kind: f.kind, exception: f.exception, trigger: f.attributed_trigger, conf: f.confidence });
    }
  }
  const confirmed = found.filter((x) => x.environment_dependent);
  const ctrlOnly = Object.values(apps).reduce((n, a) => n + a.control_signatures.filter((s) => !a.treatment_signatures.includes(s)).length, 0);
  R.rq3 = { S, found, confirmed, ctrlOnly };

  add(P(["For each of the " + S.apps + " apps we ran two arms of " + S.segments_per_arm + " Monkey segments with " + S.events_per_segment + " events each, using identical seeds in both arms and capping every segment at 40 s. In the treatment arm, C1 applied one perturbation episode before each segment and kept it in force while the segment ran: landscape rotation, dark theme, font scale 1.3 with an Arabic (RTL) app locale, backgrounding with a memory trim, real RAM pressure (85%) across a background\u2013resume cycle, offline mode, a slow network (EDGE, +1.5 s, 10% loss), 90% CPU and an incoming call. The control arm ran the same segments on the nominal device. Monkey's own system keys, app switches and keyboard flips were disabled, so the control arm never changed configuration or lifecycle by itself. Failures were read from the device's crash buffer (Java and native crashes of the app) and ANR reports, and identified by exception class plus the first stack frame in the app's code. Each signature seen only under treatment was replayed three times with its episode alone and three times without it; it counts as environment-dependent when it reappeared with the episode and never without."]));

  add(table("Failures Found by Identical Monkey Exploration", [
    ["Measure", "Control", "C1 treatment"],
    ["Apps with \u2265 1 failure", String(S.apps_with_failure_control), String(S.apps_with_failure_treatment)],
    ["Failure events", String(S.failure_events_control), String(S.failure_events_treatment)],
    ["Unique failure signatures", String(S.unique_failure_signatures_control), String(S.unique_failure_signatures_treatment)],
    ["Signatures in this arm only", String(ctrlOnly), String(S.treatment_only_signatures)],
    ["Environment-dependent (replayed)", "\u2014", String(S.environment_dependent_confirmed)],
  ], [2440, 1300, 1300], { align: ["l", "c", "c"] }));

  if (S.treatment_only_signatures === 0) {
    add(P(["Neither arm crashed differently: the treatment arm produced no failure signature that the control arm lacked. These 18 apps are mature releases that handle configuration changes and connectivity loss at the depth Monkey reaches in " + S.segments_per_arm * S.events_per_segment + " events; we report this negative result rather than tune the episodes until something breaks. RQ3 therefore gives no evidence of extra crash exposure on this corpus; the non-crash effects of the same perturbations (latency, frame time, killed processes) are visible in RQ1 and in the monitor's samples."]));
    R.rq3_abstract = "On 18 F-Droid apps, perturbing the same seeded Monkey exploration exposed no crash that the unperturbed run missed, a negative result we report as such.";
    return;
  }

  const desc = (x) => `${short(x.pkg)}: ${x.exception === "ANR" ? "ANR" : x.exception.split(".").slice(-1)[0]} under ${x.episode.toLowerCase().replace(/_/g, " ")} (reproduced ${x.repro_with_episode} with the episode, ${x.repro_without_episode} without)`;
  add(P(["Table III summarises the result. The treatment arm produced " + S.treatment_only_signatures + " failure signature" + (S.treatment_only_signatures === 1 ? "" : "s") + " absent from the control arm" + (ctrlOnly ? ", while " + ctrlOnly + " signature" + (ctrlOnly === 1 ? " appeared" : "s appeared") + " only in the control arm" : "") + ". Replay confirmed " + S.environment_dependent_confirmed + " of them as environment-dependent" + (confirmed.length ? ": " + confirmed.map(desc).join("; ") : "") + "." + (found.length > confirmed.length ? (confirmed.length ? " The other " : " All ") + (found.length - confirmed.length) + " did not reproduce reliably with the episode alone (" + found.filter((x) => !x.environment_dependent).map((x) => `${short(x.pkg)} ${x.repro_with_episode} with, ${x.repro_without_episode} without`).join("; ") + "), so we do not count them." : "")]));
  const kinds = Object.values(apps).flatMap((a) => [...a.control.failures, ...a.treatment.failures]);
  add(P([kinds.filter((f) => f.kind === "ANR").length + " of the " + kinds.length + " failure events in the two arms were ANRs, and " + S.apps_with_failure_control + " apps failed on the nominal device too. The emulator was slow even without stress, so we read the higher count under treatment as load, not as evidence that C1 exposes more defects on these mature releases. (The host ran out of memory after app 14; the last four apps ran after an emulator restart.)"]));
  if (confirmed.length) {
    const ok = confirmed.filter((x) => x.trigger && episodeMatches(x.episode, x.trigger));
    add(P(["For the confirmed failures, C1's attribution named a stressor of the episode that caused them in " + ok.length + " of " + confirmed.length + " cases (" + confirmed.map((x) => `${short(x.pkg)} \u2192 ${x.trigger || "unclassified"}`).join("; ") + "), giving the developer the condition to reproduce without reading the perturbation log."]));
  }
  R.rq3_abstract = "On 18 F-Droid apps, the same seeded Monkey exploration under C1 perturbations exposed " + S.treatment_only_signatures + " failure signature" + (S.treatment_only_signatures === 1 ? "" : "s") + " that the unperturbed run missed, but replay confirmed " + (S.environment_dependent_confirmed || "none") + " as environment-dependent.";

  function episodeMatches(ep, trig) {
    const t = String(trig).toUpperCase();
    const map = {
      ROTATE_LANDSCAPE: ["ORIENTATION"], DARK_MODE: ["DARK_MODE"], "FONT_1.3_RTL": ["FONT_SCALE", "LOCALE"],
      BACKGROUND_TRIM: ["APP_BACKGROUNDED", "LMK", "TRIM", "APP_RESUMED"], RAM_PRESSURE_85: ["LMK", "RAM", "APP_BACKGROUNDED"],
      OFFLINE: ["STATE_TRANSITION"], SLOW_NETWORK: ["LATENCY", "PACKET_LOSS", "BANDWIDTH"], CPU_90: ["CPU"],
      INCOMING_CALL: ["CALL"],
    };
    return (map[ep] || []).some((k) => t.includes(k));
  }
};
