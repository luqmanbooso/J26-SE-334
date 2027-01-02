// Manuscript text. Numbers in the evaluation come from R (results_digest.js), never typed by hand.
module.exports = function (L) {
  const { P, H1, H1u, H2, figure, table, item, it, bd, code, runs, R, CAMERA, pt, Paragraph, AlignmentType } = L;

  // ------------------------------------------------------------ references (IEEE, numbered by first citation)
  const REFS = {
    monkey: "Android Developers, \u201CUI/Application Exerciser Monkey.\u201D [Online]. Available: https://developer.android.com/studio/test/other-testing-tools/monkey",
    sapienz: "K. Mao, M. Harman, and Y. Jia, \u201CSapienz: Multi-objective automated testing for Android applications,\u201D in Proc. 25th Int. Symp. Software Testing and Analysis (ISSTA), 2016, pp. 94\u2013105.",
    ape: "T. Gu et al., \u201CPractical GUI testing of Android applications via model abstraction and refinement,\u201D in Proc. 41st Int. Conf. Software Engineering (ICSE), 2019, pp. 269\u2013280.",
    droidbot: "Y. Li, Z. Yang, Y. Guo, and X. Chen, \u201CDroidBot: A lightweight UI-guided test input generator for Android,\u201D in Proc. 39th Int. Conf. Software Engineering Companion (ICSE-C), 2017, pp. 23\u201326.",
    choudhary: "S. R. Choudhary, A. Gorla, and A. Orso, \u201CAutomated test input generation for Android: Are we there yet?\u201D in Proc. 30th IEEE/ACM Int. Conf. Automated Software Engineering (ASE), 2015, pp. 429\u2013440.",
    themis: "T. Su, J. Wang, and Z. Su, \u201CBenchmarking automated GUI testing for Android against real-world bugs,\u201D in Proc. 29th ACM Joint European Software Engineering Conf. and Symp. Foundations of Software Engineering (ESEC/FSE), 2021, pp. 119\u2013130.",
    fan: "L. Fan et al., \u201CLarge-scale analysis of framework-specific exceptions in Android apps,\u201D in Proc. 40th Int. Conf. Software Engineering (ICSE), 2018, pp. 408\u2013419.",
    kre: "Z. Shan, T. Azim, and I. Neamtiu, \u201CFinding resume and restart errors in Android applications,\u201D in Proc. ACM SIGPLAN Int. Conf. Object-Oriented Programming, Systems, Languages, and Applications (OOPSLA), 2016, pp. 864\u2013880.",
    dld: "O. Riganelli, D. Micucci, and L. Mariani, \u201CData loss detector: Automatically revealing data loss bugs in Android apps,\u201D in Proc. 29th ACM SIGSOFT Int. Symp. Software Testing and Analysis (ISSTA), 2020, pp. 141\u2013152.",
    thor: "C. Q. Adamsen, G. Mezzetti, and A. M\u00F8ller, \u201CSystematic execution of Android test suites in adverse conditions,\u201D in Proc. Int. Symp. Software Testing and Analysis (ISSTA), 2015, pp. 83\u201393.",
    crashscope: "K. Moran et al., \u201CAutomatically discovering, reporting and reproducing Android application crashes,\u201D in Proc. IEEE Int. Conf. Software Testing, Verification and Validation (ICST), 2016, pp. 33\u201344.",
    chaos: "A. Basiri et al., \u201CChaos engineering,\u201D IEEE Software, vol. 33, no. 3, pp. 35\u201341, 2016.",
    netem: "S. Hemminger, \u201CNetwork emulation with NetEm,\u201D in Proc. Linux Conf. Australia (LCA), 2005.",
    fi: "M.-C. Hsueh, T. K. Tsai, and R. K. Iyer, \u201CFault injection techniques and tools,\u201D Computer, vol. 30, no. 4, pp. 75\u201382, 1997.",
    perf: "Y. Liu, C. Xu, and S.-C. Cheung, \u201CCharacterizing and detecting performance bugs for smartphone applications,\u201D in Proc. 36th Int. Conf. Software Engineering (ICSE), 2014, pp. 1013\u20131024.",
    fl: "W. E. Wong, R. Gao, Y. Li, R. Abreu, and F. Wotawa, \u201CA survey on software fault localization,\u201D IEEE Trans. Software Engineering, vol. 42, no. 8, pp. 707\u2013740, 2016.",
    linares: "M. Linares-V\u00E1squez, K. Moran, and D. Poshyvanyk, \u201CContinuous, evolutionary and large-scale: A new perspective for automated mobile app testing,\u201D in Proc. IEEE Int. Conf. Software Maintenance and Evolution (ICSME), 2017, pp. 399\u2013410.",
    emu: "Android Developers, \u201CSend emulator console commands.\u201D [Online]. Available: https://developer.android.com/studio/run/emulator-console",
    mwu: "H. B. Mann and D. R. Whitney, \u201COn a test of whether one of two random variables is stochastically larger than the other,\u201D Ann. Math. Statist., vol. 18, no. 1, pp. 50\u201360, 1947.",
  };
  const order = [];
  const c = (...keys) => "[" + keys.map((k) => {
    if (!REFS[k]) throw new Error("unknown ref " + k);
    if (!order.includes(k)) order.push(k);
    return order.indexOf(k) + 1;
  }).join("], [") + "]";

  const title = "Step-Synchronised Environmental Perturbation with Failure Attribution for Robustness Testing of Android Apps";

  // ------------------------------------------------------------ front matter (single column)
  const front = [
    new Paragraph({ children: runs(title, { size: pt(24) }), alignment: AlignmentType.CENTER, spacing: { after: 240 } }),
  ];
  if (CAMERA) {
    front.push(
      new Paragraph({ children: runs("G. L. S. Chanlaka", { size: pt(11) }), alignment: AlignmentType.CENTER }),
      new Paragraph({ children: runs("Department of Software Engineering, Faculty of Computing", { size: pt(10), i: true }), alignment: AlignmentType.CENTER }),
      new Paragraph({ children: runs("Sri Lanka Institute of Information Technology, Malabe, Sri Lanka", { size: pt(10), i: true }), alignment: AlignmentType.CENTER }),
      new Paragraph({ children: runs("[author e-mail]", { size: pt(10) }), alignment: AlignmentType.CENTER, spacing: { after: 240 } }),
    );
  }

  // ------------------------------------------------------------ body (two columns)
  const body = [];
  const add = (...xs) => xs.forEach((x) => (Array.isArray(x) ? body.push(...x) : body.push(x)));

  add(new Paragraph({
    children: [...runs("Keywords", { size: pt(9), b: true, i: true }),
      ...runs("\u2014Android testing, environmental perturbation, chaos engineering, failure attribution, test scheduling", { size: pt(9), b: true, i: true })],
    alignment: AlignmentType.JUSTIFIED, spacing: { after: 120 },
  }));

  // ============================================================ I. INTRODUCTION
  add(H1("Introduction"));
  add(P(["Consider a user who taps \u201CPay\u201D on a train: the phone hands over from Wi-Fi to a weak cellular link, a call arrives two seconds later, and the payment screen is recreated when the call ends. Whether the app survives depends on conditions that a test lab almost never reproduces. Automated GUI testing tools such as Monkey ", c("monkey"), ", Sapienz ", c("sapienz"), ", DroidBot ", c("droidbot"), " and Ape ", c("ape"), " explore an app's screens, but they, and the benchmarks used to compare them ", c("choudhary", "themis"), ", run on a quiet emulator with a fast, stable network. Failures that need a particular environment, such as state lost when an activity is recreated after a configuration change or a process kill ", c("fan", "kre", "dld"), ", or a hang on a slow link, are therefore reached by chance, if at all."]));
  add(P(["Adverse conditions have been injected into Android testing before. Thor ", c("thor"), " inserts neutral event sequences such as pause\u2013resume and rotation into existing tests; KREfinder ", c("kre"), " and the Data Loss Detector ", c("dld"), " target restart and data-loss errors; CrashScope ", c("crashscope"), " varies contextual features while it explores. Outside mobile testing, chaos engineering ", c("chaos"), " and network emulators ", c("netem"), " perturb services and links. We see three gaps. (G1) Perturbations are placed by the clock or at random, not by what the test is doing, so a tester cannot ask for \u201Cdrop the network while the payment is being submitted\u201D. (G2) Each tool covers one kind of condition, lifecycle ", it("or"), " network, and several need root access or an instrumented app. (G3) When an app fails under perturbation, no tool reports which of the conditions in force caused it."]));
  add(P(["This paper presents C1, the environmental perturbation component of a larger robustness-testing framework for Android, and makes four contributions:"]));
  add(item("1)", ["a perturbation engine with four stressor families (network, system resources, interruptions, device context) that works on unrooted devices and emulators, where each perturbation is checked on a live device through an independent read-back;"]));
  add(item("2)", [it("step-synchronised scheduling"), ": declarative profiles attach perturbations to named test steps, and the test fires them by calling ", code("trigger_step"), " when it reaches that step;"]));
  add(item("3)", ["an attribution engine that names the stressor most likely behind a failure by combining a causality window with a replay of the stressors still in effect, together with a ground-truth benchmark that uncovered two defects in our first design;"]));
  add(item("4)", ["an evaluation on a live Android 16 emulator and 18 open-source apps that measures fidelity and cost, synchronisation accuracy, defect exposure and attribution accuracy."]));
  add(P(["Section II covers related work and Section III describes C1. Section IV reports the evaluation, Section V the threats to validity, and Section VI concludes."], { before: 40 }));

  // ============================================================ II. RELATED WORK
  add(H1("Related Work"));
  add(H2("Automated GUI Testing of Android Apps"));
  add(P(["Random (Monkey ", c("monkey"), "), model-based (DroidBot ", c("droidbot"), ", Ape ", c("ape"), ") and search-based (Sapienz ", c("sapienz"), ") generators maximise coverage or crashes. Empirical studies ", c("choudhary", "themis"), " show that many real bugs stay out of their reach, and Linares-V\u00E1squez et al. ", c("linares"), " list the execution environment, including device state and network, among the open problems. C1 does not generate inputs; it changes the environment underneath whichever test or explorer drives the GUI, so it can be combined with any of these tools."]));
  add(H2("Testing under Adverse Conditions"));
  add(P(["Thor ", c("thor"), " is the closest work: it injects neutral events into existing Espresso tests and showed that suites which pass under normal conditions can fail once those events are added. KREfinder ", c("kre"), " and the Data Loss Detector ", c("dld"), " focus on activity restart, and Fan et al. ", c("fan"), " show that framework-specific exceptions (lifecycle, concurrency, resources) dominate Android crashes. Liu et al. ", c("perf"), " characterise performance bugs that appear only under load. Each of these approaches targets one fault class and inserts events at fixed points. C1 adds network, resource and interruption stressors, lets the tester choose the step, and explains the failures it provokes."]));
  add(H2("Chaos Engineering, Fault Injection and Network Emulation"));
  add(P(["Fault injection ", c("fi"), " and chaos engineering ", c("chaos"), " perturb running systems on purpose to find weaknesses, mostly in back-end services. NetEm ", c("netem"), " and the Android emulator console ", c("emu"), " shape latency and bandwidth. C1 puts such mechanisms behind one profile format and one timestamped event log, which is what later lets it relate perturbations to failures."]));
  add(H2("Failure Attribution"));
  add(P(["Fault localisation ", c("fl"), " ranks program elements by their association with failing executions. C1 attributes a failure to an ", it("environmental"), " cause instead, using the temporal relation between the perturbation log and the failure, and the class of the failure."]));

  // ============================================================ III. APPROACH
  add(H1("The C1 Perturbation Engine"));
  add(P(["Fig. 1 shows the architecture. A test runner, either a scripted test or a GUI explorer, drives the app. The orchestrator holds the four stressor families and a scheduler, and can be used as a Python library or through a REST API (", String(R.api_endpoints), " endpoints), so any runner can arm a profile or fire a step. Every perturbation, revert and monitor sample is written to a timestamped event log, which the attribution engine reads."]));
  const fig1 = () => add(figure("fig1_architecture.png", "Architecture of C1. The runner fires named steps; armed perturbations are applied through adb, the emulator console or a local proxy; the monitor and the event log feed attribution."));
  if (!CAMERA) fig1();   // the author block shifts the text: in the camera-ready the figure fits only after the next paragraph

  add(H2("Stressor Families"));
  add(P(["Table I lists the perturbations. All run without root. Network shaping uses the emulator console ", c("emu"), "; packet loss and DNS failure use a local HTTP(S) proxy that the device reaches through ", code("adb reverse"), " and that answers dropped requests with HTTP 503 (loss) or 502 (DNS), which also works on physical phones. CPU load is held at a whole-device target by planning ", it("k"), " fully busy workers plus one duty-cycled worker (e.g. 85% of four cores is three workers plus one busy 40% of the time); workers run at nice 19 so system services stay responsive, and they stop when a sentinel file is removed or a safety timeout expires. Memory pressure is genuine: the engine allocates incompressible blocks until available memory falls to the target, then sends the matching trim-memory signal. Interruptions include emulated GSM calls, SMS, backgrounding with resume, Doze and a seeded repeating schedule (", code("interruptionFreq"), "). A single ", code("reset_all"), " restores the nominal device."]));
  if (CAMERA) fig1();
  add(table("Perturbations Implemented by C1", [
    ["Family", "Perturbations", "Mechanism (no root)"],
    ["Network", "latency, bandwidth (EDGE/3G/LTE), loss, DNS failure, offline, Wi-Fi\u2194data handover", "emulator console; proxy via adb reverse; airplane/svc"],
    ["System", "CPU 10\u201398%, RAM to x% of total, disk I/O, battery level, thermal status", "nice-19 workers; dd holders + trim; dumpsys; thermalservice"],
    ["Interrupt.", "incoming call, SMS, background/resume, Doze, standby bucket, repeating schedule", "console gsm/sms; key events; deviceidle"],
    ["Context", "rotation, dark theme, font scale, device/app locale (RTL), brightness, GPS", "settings; cmd uimode; cmd locale; geo fix"],
  ], [880, 2380, 1780], { align: ["l", "l", "l"] }));

  add(H2("Profiles and Step-Synchronised Scheduling"));
  add(P(["A profile (YAML or JSON) states static stress levels (e.g. ", code("cpuStress: 95"), ", ", code("latency: 2400"), ", ", code("thermalState: Critical"), ") and an optional timeline whose entries carry an action, parameters, an offset and a ", it("step"), " tag. ", code("arm_profile"), " validates the profile, runs entries tagged ", code("IMMEDIATE"), " at once and registers every other entry as a hook on its named step; offsets within a step become delays relative to the step's first action. When the test reaches a step it calls ", code("trigger_step(\"MID_TRANSACTION\")"), " (or the REST equivalent) and exactly that step's hooks fire, each reporting its status and dispatch time. The call is synchronous: the test continues only once the perturbation is in place, so the perturbation follows the test's progress rather than the clock. This matters because perturbations change how fast the app and the test run (Section IV-C). The scheduler can also raise the stress level when the sampled frame rate or latency crosses a threshold."]));

  add(H2("App Response Monitor"));
  add(P(["During a run the monitor samples the app under test in the background: frames rendered, jank share and frame-time percentiles per window (from differences of the cumulative counters and histogram of ", code("dumpsys gfxinfo"), ", without resetting them), whether the process is alive, and new ANR or fatal log lines. Each sample enters the same event log, and failing samples become failure records for attribution. Sampling costs one adb round trip, so a guard keeps the monitor's duty cycle under 10%: the interval is at least 2 s and stretches to ", it("cost"), "/0.1 \u2212 ", it("cost"), " when a sample is slow. The first interval is seeded from the cost of an initial priming sample, so the cap also holds before any regular sample has been measured."]));

  add(H2("Environment-to-Failure Attribution"));
  add(P(["The log is a sequence of events ", it("e"), " = (", it("t"), ", ", it("c"), ", ", it("a"), ", \u03B8) with time, category, action and parameters. A failure ", it("f"), " observed at ", it("t"), { t: "f", i: true, sub: true }, " is mapped to a class \u03BA(", it("f"), ") (network, layout, state or resource) by terms in its type and message, and each class has an ordered list of admissible families ", it("F"), "(\u03BA); for instance a state-loss failure admits interruption \u227B context \u227B system, because a call, a rotation or a memory kill can all recreate an activity. The candidate set is ", it("C"), " = ", it("W"), " \u222A ", it("A"), ", where ", it("W"), " holds injections with ", it("t"), { t: "f", i: true, sub: true }, " \u2212 \u0394 \u2264 ", it("t"), " \u2264 ", it("t"), { t: "f", i: true, sub: true }, " + 0.5 s (\u0394 = 3.5 s; a stressor injected after the failure cannot have caused it) and ", it("A"), " holds the stressors still in effect at ", it("t"), { t: "f", i: true, sub: true }, ", obtained by replaying the log with its per-stressor clears, family resets and full resets. Among admissible candidates the engine picks the lexicographic minimum of (rank of the family in ", it("F"), "(\u03BA), not active, outside ", it("W"), ", \u2212", it("t"), "). The confidence is ", it("c"), { t: "\u03BA", i: true, sub: true }, "\u00B70.9", { t: "r", sup: true }, ", where ", it("r"), " is the family rank, times a further 0.9 when the cause lies outside the window; with no admissible candidate the failure stays unclassified. The report lists the trigger, the co-active stressors and a mitigation hint, and is exported as a seed for the framework's test-repair component."]));

  // Evaluation, discussion, conclusion
  require("./paper_eval.js")({ ...L, add, c, it, bd, code });

  // Abstract last: its numbers are computed by the evaluation.
  body.unshift(new Paragraph({
    children: [...runs("Abstract", { size: pt(9), b: true, i: true }), ...runs("\u2014" + R.abstract, { size: pt(9), b: true })],
    alignment: AlignmentType.JUSTIFIED, spacing: { after: 120 },
  }));

  // ------------------------------------------------------------ references
  add(H1u("References"));
  order.forEach((k, i) => add(new Paragraph({
    children: runs(`[${i + 1}]\u00A0\u00A0${REFS[k]}`, { size: pt(8) }),
    alignment: AlignmentType.JUSTIFIED, indent: { left: 360, hanging: 360 }, spacing: { after: 20 },
  })));
  const unused = Object.keys(REFS).filter((k) => !order.includes(k));
  if (unused.length) console.warn("uncited references:", unused.join(", "));

  return { title, front, body };
};
