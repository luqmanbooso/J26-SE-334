// Manuscript text. Numbers in the evaluation come from R (results_digest.js), never typed by hand.
module.exports = function (L) {
  const { P, H1, H1u, H2, figure, table, it, code, runs, R, CAMERA, pt, Paragraph, AlignmentType } = L;

  // ------------------------------------------------------------ references (IEEE, numbered by first citation)
  const REFS = {
    monkey: "Android Developers, \u201CUI/Application Exerciser Monkey.\u201D [Online]. Available: https://developer.android.com/studio/test/other-testing-tools/monkey",
    sapienz: "K. Mao, M. Harman, and Y. Jia, \u201CSapienz: Multi-objective automated testing for Android applications,\u201D in Proc. 25th Int. Symp. Software Testing and Analysis (ISSTA), 2016, pp. 94\u2013105.",
    stoat: "T. Su et al., \u201CGuided, stochastic model-based GUI testing of Android apps,\u201D in Proc. 11th Joint Meeting on Foundations of Software Engineering (ESEC/FSE), 2017, pp. 245\u2013256.",
    ape: "T. Gu et al., \u201CPractical GUI testing of Android applications via model abstraction and refinement,\u201D in Proc. 41st Int. Conf. Software Engineering (ICSE), 2019, pp. 269\u2013280.",
    choudhary: "S. R. Choudhary, A. Gorla, and A. Orso, \u201CAutomated test input generation for Android: Are we there yet?\u201D in Proc. 30th IEEE/ACM Int. Conf. Automated Software Engineering (ASE), 2015, pp. 429\u2013440.",
    thor: "C. Q. Adamsen, G. Mezzetti, and A. M\u00F8ller, \u201CSystematic execution of Android test suites in adverse conditions,\u201D in Proc. Int. Symp. Software Testing and Analysis (ISSTA), 2015, pp. 83\u201393.",
    kre: "Z. Shan, T. Azim, and I. Neamtiu, \u201CFinding resume and restart errors in Android applications,\u201D in Proc. ACM SIGPLAN Int. Conf. Object-Oriented Programming, Systems, Languages, and Applications (OOPSLA), 2016, pp. 864\u2013880.",
    crashscope: "K. Moran et al., \u201CAutomatically discovering, reporting and reproducing Android application crashes,\u201D in Proc. IEEE Int. Conf. Software Testing, Verification and Validation (ICST), 2016, pp. 33\u201344.",
    chaos: "A. Basiri et al., \u201CChaos engineering,\u201D IEEE Software, vol. 33, no. 3, pp. 35\u201341, 2016.",
    ffitts: "X. Bi, Y. Li, and S. Zhai, \u201CFFitts law: Modeling finger touch with Fitts\u2019 law,\u201D in Proc. SIGCHI Conf. Human Factors in Computing Systems (CHI), 2013, pp. 1363\u20131372.",
    grossman: "T. Grossman and R. Balakrishnan, \u201CA probabilistic approach to modeling two-dimensional pointing,\u201D ACM Trans. Computer-Human Interaction, vol. 12, no. 3, pp. 435\u2013459, 2005.",
    owleye: "Z. Liu et al., \u201COwl Eyes: Spotting UI display issues via visual understanding,\u201D in Proc. 35th IEEE/ACM Int. Conf. Automated Software Engineering (ASE), 2020, pp. 398\u2013409.",
    rico: "B. Deka et al., \u201CRico: A mobile app dataset for building data-driven design applications,\u201D in Proc. 30th ACM Symp. User Interface Software and Technology (UIST), 2017, pp. 845\u2013854.",
    qwen2vl: "P. Wang et al., \u201CQwen2-VL: Enhancing vision-language model\u2019s perception of the world at any resolution,\u201D arXiv:2409.12191, 2024.",
    lora: "E. J. Hu et al., \u201CLoRA: Low-rank adaptation of large language models,\u201D in Proc. Int. Conf. Learning Representations (ICLR), 2022.",
    qlora: "T. Dettmers, A. Pagnoni, A. Holtzman, and L. Zettlemoyer, \u201CQLoRA: Efficient finetuning of quantized LLMs,\u201D in Advances in Neural Information Processing Systems (NeurIPS), 2023.",
    recdroid: "Y. Zhao et al., \u201CReCDroid: Automatically reproducing Android application crashes from bug reports,\u201D in Proc. 41st Int. Conf. Software Engineering (ICSE), 2019, pp. 128\u2013139.",
    adbgpt: "S. Feng and C. Chen, \u201CPrompting is all you need: Automated Android bug replay with large language models,\u201D in Proc. 46th Int. Conf. Software Engineering (ICSE), 2024.",
    themis: "T. Su, J. Wang, and Z. Su, \u201CBenchmarking automated GUI testing for Android against real-world bugs,\u201D in Proc. 29th ACM Joint European Software Engineering Conf. and Symp. Foundations of Software Engineering (ESEC/FSE), 2021, pp. 119\u2013130.",
    andror2: "T. Wendland et al., \u201CAndror2: A dataset of manually-reproduced bug reports for Android apps,\u201D in Proc. 18th Int. Conf. Mining Software Repositories (MSR), 2021, pp. 600\u2013604.",
    water: "S. R. Choudhary, D. Zhao, H. Versee, and A. Orso, \u201CWATER: Web application test repair,\u201D in Proc. 1st Int. Workshop on End-to-End Test Script Engineering (ETSE), 2011, pp. 24\u201329.",
    atom: "X. Li et al., \u201CATOM: Automatic maintenance of GUI test scripts for evolving mobile applications,\u201D in Proc. IEEE Int. Conf. Software Testing, Verification and Validation (ICST), 2017, pp. 161\u2013171.",
    sbert: "N. Reimers and I. Gurevych, \u201CSentence-BERT: Sentence embeddings using Siamese BERT-networks,\u201D in Proc. Conf. Empirical Methods in Natural Language Processing (EMNLP-IJCNLP), 2019, pp. 3982\u20133992.",
    mcnemar: "Q. McNemar, \u201CNote on the sampling error of the difference between correlated proportions or percentages,\u201D Psychometrika, vol. 12, no. 2, pp. 153\u2013157, 1947.",
  };
  const order = [];
  const c = (...keys) => "[" + keys.map((k) => {
    if (!REFS[k]) throw new Error("unknown ref " + k);
    if (!order.includes(k)) order.push(k);
    return order.indexOf(k) + 1;
  }).join("], [") + "]";

  const title = "HEART: Robustness Testing of Android Apps under Environmental Stress and Human-Like Interaction, with a Local Visual Oracle and Self-Healing Tests";

  // ------------------------------------------------------------ front matter (single column)
  const front = [
    new Paragraph({ children: runs(title, { size: pt(24) }), alignment: AlignmentType.CENTER, spacing: { after: 240 } }),
  ];
  if (CAMERA) {
    // Author list, order and spelling to be confirmed by the team (see README in this folder).
    const AUTH = ["G. L. S. Chanlaka", "L. T. Jayawardhana", "M. L. Booso", "H. N. Madubashini", "D. Senadheera", "D. De Silva"];
    front.push(
      new Paragraph({ children: runs(AUTH.join(", "), { size: pt(11) }), alignment: AlignmentType.CENTER }),
      new Paragraph({ children: runs("Department of Software Engineering, Faculty of Computing", { size: pt(10), i: true }), alignment: AlignmentType.CENTER }),
      new Paragraph({ children: runs("Sri Lanka Institute of Information Technology, Malabe, Sri Lanka", { size: pt(10), i: true }), alignment: AlignmentType.CENTER }),
      new Paragraph({ children: runs("[author e-mails]", { size: pt(10) }), alignment: AlignmentType.CENTER, spacing: { after: 240 } }),
    );
  }

  // ------------------------------------------------------------ body (two columns)
  const body = [];
  const add = (...xs) => xs.forEach((x) => (Array.isArray(x) ? body.push(...x) : body.push(x)));

  add(new Paragraph({
    children: [...runs("Keywords", { size: pt(9), b: true, i: true }),
      ...runs("\u2014Android testing, robustness testing, environmental perturbation, GUI test oracle, self-healing tests", { size: pt(9), b: true, i: true })],
    alignment: AlignmentType.JUSTIFIED, spacing: { after: 120 },
  }));

  // ============================================================ I. INTRODUCTION
  add(H1("Introduction"));
  add(P(["Picture someone paying for a ticket on a crowded train. The connection drops to a weak cellular signal, the phone is warm and short of memory, a call comes in, and the person, in a hurry, taps slightly beside the button and then taps again. If the app fails, the failure may not be a crash: the button may be hidden behind a banner or the price may be cut off. Weeks later the crash report that does arrive has to be turned into a test by hand, and that test breaks at the next redesign of the screen."]));
  add(P(["Automated GUI testing for Android, from Monkey ", c("monkey"), " to search- and model-based explorers ", c("sapienz", "stoat", "ape"), ", has become good at reaching screens ", c("choudhary"), ". The scenario above shows four things it usually leaves out. (G1) Tests run on a quiet device with a fast network, and when adverse conditions are injected ", c("thor", "kre", "crashscope"), " they are placed by the clock or at random, not at the step of the test where they matter. (G2) Inputs are exact: taps land on the centre of the target at a steady pace, unlike a stressed person\u2019s. (G3) The oracle is usually a crash or an exception, so visual and responsiveness failures go unnoticed. (G4) Production crash reports are reproduced by hand, and the resulting scripts break when locators change."]));
  add(P(["Each of these gaps has been studied, but separately, and the separate results do not compose: a perturbation tool cannot tell whether a slower UI changed how a person would tap, and a test generator cannot tell whether a screen was visibly broken. This paper presents HEART, a framework in which four components share one device, one event log and two data contracts. C1 applies network, system, interruption and context stressors at named test steps and attributes failures to them. C2 drives the app with human-like taps whose scatter and timing follow a stress state that rises when the app responds slowly. C3 judges each screen for visual defects with a small vision-language model that runs offline. C4 turns crash telemetry into Appium tests and repairs broken locators only when the match is unambiguous."]));
  add(P(["Our contributions are: (1) the architecture and contracts that connect the four components; (2) the components themselves, each with an evaluation against simpler baselines; (3) a live experiment on an emulator in which C1\u2019s stressors and C2\u2019s adaptive input run together; and (4) an account of what did not work, including a fusion variant of C3 that was worse than vision alone and a test-repair study in which no real release broke a locator."]));

  // ============================================================ II. RELATED WORK
  add(H1("Related Work"));
  add(P([it("Adverse conditions. "), "Thor ", c("thor"), " inserts neutral event sequences such as pause\u2013resume and rotation into existing tests; KREfinder ", c("kre"), " targets restart errors; CrashScope ", c("crashscope"), " varies contextual features during exploration. Chaos engineering ", c("chaos"), " injects faults into running services. These tools cover one family of conditions each and schedule them by event count, time or chance; C1 covers four families, arms them on named test steps and attributes failures to the condition that caused them."]));
  add(P([it("Human-like input. "), "FFitts law ", c("ffitts"), " models finger-touch accuracy as a function of target width, and probabilistic pointing models describe two-dimensional endpoint scatter ", c("grossman"), ". GUI test tools do not use these models; C2 does, and lets a stress state, raised by measured UI delay, widen the scatter and change the timing."]));
  add(P([it("Visual oracles. "), "OwlEye ", c("owleye"), " detects UI display issues with a convolutional classifier trained on screenshots. Vision-language models such as Qwen2-VL ", c("qwen2vl"), " can describe a defect and point to it, and low-rank adaptation of a quantised model ", c("lora", "qlora"), " makes fine-tuning one feasible on a laptop GPU. C3 fine-tunes a 2-billion-parameter model on Rico ", c("rico"), " and OwlEye screens and keeps it local, so screenshots never leave the test machine."]));
  add(P([it("Crash reproduction and test repair. "), "ReCDroid ", c("recdroid"), " and AdbGPT ", c("adbgpt"), " replay bug reports on a device; AndroR2 ", c("andror2"), " provides manually reproduced reports. WATER ", c("water"), " and ATOM ", c("atom"), " repair broken test scripts after an app changes. C4 combines the two, generating tests from crash journeys with a local language model and repairing locators with structural rules and Sentence-BERT ", c("sbert"), ", and it refuses a repair when two candidates are too close to call."]));
  add(table("Coverage of the four gaps", [
    ["Approach", "G1 env.", "G2 input", "G3 oracle", "G4 tests"],
    ["Explorers " + c("sapienz", "stoat", "ape"), "\u2013", "\u2013", "crash", "\u2013"],
    ["Thor, KREfinder, CrashScope", "partial", "\u2013", "crash", "partial"],
    ["OwlEye " + c("owleye"), "\u2013", "\u2013", "visual", "\u2013"],
    ["ReCDroid, AdbGPT, ATOM", "\u2013", "\u2013", "crash", "yes"],
    ["HEART (this paper)", "C1", "C2", "C3", "C4"],
  ], [2050, 640, 640, 700, 620], { align: ["l", "c", "c", "c", "c"] }));

  // ============================================================ III. HEART
  add(H1("The HEART Framework"));
  add(figure("fig1_architecture.png", ["HEART components and data flow. C1 and C2 act on the same device; C2 reads the app\u2019s frame times; C3 sends a verdict for each judged screen to C4, which also reads production telemetry and exports a journey seed (dashed) that C1 and C2 can replay."]));
  add(P(["Fig. 1 shows the components. All four reach the device through adb; C1 also uses the emulator console and a local HTTP proxy. Three artefacts connect them. C1 writes every action to a JSON event log with millisecond epochs, so C2\u2019s analysis can place each of its arms against the conditions C1 had applied and C1\u2019s attribution engine can explain a failure. C3 emits a versioned verdict (defect flag, type, confidence, regions, and whether the evidence is complete enough for test generation), which C4 reads when it decides whether a failure deserves a test and whether a repair may proceed. C4 exports a journey seed, the ordered steps of a real failure, which C1 and C2 can replay under other conditions. A desktop application starts the components and shows their output."]));

  add(H2("C1: Step-Armed Environmental Perturbation"));
  add(P(["C1 provides stressors in four families: network (latency and bandwidth through the emulator console; packet loss and DNS failure through a proxy that answers HTTP 503 and 502), system (CPU load from low-priority workers, RAM pressure from real memory holders, I/O, battery and thermal state), interruptions (calls, SMS, backgrounding) and context (rotation, dark mode, font scale, locale). None needs root. A test declares a profile that ties stressors to step names; when the test reaches a step it calls ", code("trigger_step(name)"), " and the hooks for that step fire before the call returns. Every action and every sample of the app\u2019s responsiveness enters the event log. When a failure is reported, C1 classifies it (network, layout, state or resource), collects the injections in a window before it together with the stressors still active, and names the most specific admissible family, so that a state-loss failure is blamed on the interruption that recreated the activity rather than on background CPU load."]));

  add(H2("C2: Stress-Aware Interaction"));
  add(P(["C2 replaces exact taps with sampled touches. A touch endpoint is drawn from two Gaussians in the frame of the finger\u2019s approach and rotated to its direction, so scatter elongates along the movement; the spread grows with target size as in FFitts law ", c("ffitts"), ". A stress value ", it("s"), " \u2208 [0, 1] scales every distortion through one factor 1 + \u03B1", it("s"), " (\u03B1 = 2.5): scatter widens, inter-action delays become shorter and right-skewed, and hesitations, early releases and repeated \u201Crage\u201D taps become more frequent. In adaptive mode ", it("s"), " comes from a three-state Markov chain (calm, impatient, frustrated) that moves one rung at a time. Its input is the provocation measured after each action from the app\u2019s frame statistics: 0 for frames at 16.7 ms, rising linearly to 1 at 250 ms or a jank share of 20%, and 1 when nothing is rendered. A slow app therefore makes the simulated user less precise, and a responsive one lets the user settle."]));

  add(H2("C3: Local Visual Oracle"));
  add(P(["C3 decides whether a screen shows one of four defect types: overlapping components, a missing component, truncated text, or a null data binding (placeholder text such as \u201Cnull\u201D). It loads Qwen2-VL-2B ", c("qwen2vl"), " in 4-bit NF4 and adds a LoRA adapter of rank 16 ", c("lora", "qlora"), " (18.5 M trainable parameters, 0.83% of the model), trained on " + R.c3.v4_current.training_examples.toLocaleString("en-US") + " labelled examples from Rico ", c("rico"), " and OwlEye ", c("owleye"), ". A first forward pass gives a defect score; for flagged screens the model then generates the type and a bounding box. When the view hierarchy is available, the box is resolved to one of its elements, so the finding names a resource id that C4 can use. Each verdict also records which of C1\u2019s perturbations were in effect when the screen was captured. Everything runs on a 4 GB laptop GPU without network access."]));

  add(H2("C4: Telemetry-Driven Test Synthesis and Healing"));
  add(P(["C4 ingests crash events from Sentry or Crashlytics exports (or step traces), removes duplicates and personal data, and groups the events before each crash into a failure journey. A local Qwen3-8B model writes an Appium test for the journey in parts of up to eight events, one compact step per event; a coverage check rejects output that omits any journey event, and each step is checked against the journey for grounding. When a generated or existing test later fails with a missing locator, C4 compares the old and new screens. Seven structural rules first discard elements of the new screen that cannot be the target (disabled, without visible bounds, from another package, pure layout containers, or unable to take the test\u2019s action), and the survivors are ranked by Sentence-BERT ", c("sbert"), " similarity to the old element\u2019s text and description. The best candidate is accepted only if it scores at least 0.5 and, when the runner-up also passes 0.5, leads it by at least 0.05; otherwise the test is left unchanged and the refusal is reported. A confident C3 verdict that the expected element is missing from the screen also blocks the repair, since there is then nothing correct to repair to."]));

  // Evaluation, discussion, conclusion
  require("./paper_eval.js")({ ...L, add, c, it, code });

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
