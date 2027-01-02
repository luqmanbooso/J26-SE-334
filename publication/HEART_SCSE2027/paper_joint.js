// RQ3: live joint C1 + C2 sessions. Text follows the data in joint_c1_c2_experiment.json.
module.exports = function (L) {
  const { P, figure, it, R, add, f0, f1, f2, pct } = L;
  const S = R.joint.sessions;
  const by = (cond) => S.filter((s) => s.condition === cond);
  const N = by("NOMINAL"), T = by("STRESS");
  const vals = (ss, arm, k) => ss.map((s) => s.arms[arm][k]);
  const rng = (xs, f) => { const lo = f(Math.min(...xs)), hi = f(Math.max(...xs)); return lo === hi ? lo : lo + "\u2013" + hi; };
  const dev = (ss, k) => ss.map((s) => s.device_during[k]);
  const nAct = R.joint.design.actions_per_arm;
  if (N.length !== 3 || T.length !== 3) throw new Error("joint study incomplete: the text below describes three sessions per condition");

  add(P(["We ran C2\u2019s own live harness on the Dialer dialpad with C1 either idle or holding a compound stressor (90% CPU from low-priority workers plus 85% RAM pressure). Each session ran C2\u2019s three arms for " + nAct + " taps each, with the same seed: stress pinned at 0 (noise only), pinned at 0.45 (static), and the adaptive Markov chain. Before every arm the Dialer was restarted on the dialpad, and keys that could leave it (Call, the bottom row above it, navigation tabs) were excluded. We ran three sessions per condition in an order that alternates which comes first, " + S.length + " sessions (" + (S.length * 3 * nAct) + " taps) in total."]));
  add(figure("fig2_joint.png", ["Live joint sessions, one marker per session. Left: mean stress of each C2 arm. Right: the Dialer\u2019s mean UI delay measured by C2\u2019s frame probe. C1\u2019s stressor loaded the device fully but changed the app\u2019s UI delay little, and the adaptive arm rose to the same level with or without it."]));
  const uiN = vals(N, "noise-only", "mean_ui_delay_ms"), uiT = vals(T, "noise-only", "mean_ui_delay_ms");
  const sN = vals(N, "full-adaptive", "mean_stress"), sT = vals(T, "full-adaptive", "mean_stress");
  const mN = vals(N, "full-adaptive", "miss_rate"), mT = vals(T, "full-adaptive", "miss_rate");
  const stN = vals(N, "full-adaptive", "stalls"), stT = vals(T, "full-adaptive", "stalls");
  const eNo = vals(S, "noise-only", "mean_error_px"), eAd = vals(S, "full-adaptive", "mean_error_px");
  R.joint_abstract = "in live sessions C2\u2019s adaptive stress rose on a slow emulator but C1\u2019s CPU and RAM stress did not slow the app enough to raise it further;";
  add(P(["C1\u2019s stressor took effect on the device: CPU use rose from " + rng(dev(N, "cpu_busy_pct_of_400"), f0) + "% to " + rng(dev(T, "cpu_busy_pct_of_400"), f0) + "% of 400% (the first nominal session started while the emulator was still busy) and available memory fell from " + rng(dev(N, "mem_available_mb"), f0) + " to " + rng(dev(T, "mem_available_mb"), f0) + " MB. It barely reached the app, however: with identical touches in the noise-only arm, the Dialer\u2019s mean UI delay was " + rng(uiN, f0) + " ms nominal and " + rng(uiT, f0) + " ms under stress. The adaptive arm escalated in every session, to a mean stress of " + rng(sN, f2) + " nominal and " + rng(sT, f2) + " under stress, with " + rng(mN, pct) + " and " + rng(mT, pct) + " missed taps and a mean touch error of " + rng(eAd, f0) + " px against " + rng(eNo, f0) + " px for noise only; stalls were rare in both conditions (" + stT.join(", ") + " under stress and " + stN.join(", ") + " nominal, of " + nAct + " taps)."]));
  add(P(["So C2\u2019s loop does react to the app, but here it reacted to the emulator rather than to C1. On this emulator the Dialer\u2019s mean UI delay was already about " + f0(uiN.reduce((a, b) => a + b, 0) / uiN.length) + " ms, which C2\u2019s scale (16.7 ms smooth, 250 ms intolerable) reads as moderate provocation, so the chain escalated even on the idle device. C1\u2019s CPU workers run at the lowest scheduling priority by design, so the foreground app kept its share of the CPU, and the dialpad uses no network. C2\u2019s pre-registered criterion asks whether adaptive behaviour differs from noise only ", it("under degradation"), "; since C1 did not degrade this app, the coupling claim is neither confirmed nor refuted by this study. Two changes follow: C2\u2019s scale should be calibrated against each device\u2019s idle frame time, and the joint study should use a network-bound app with C1\u2019s network stressors, which do reach the app (RQ1)."]));
};
