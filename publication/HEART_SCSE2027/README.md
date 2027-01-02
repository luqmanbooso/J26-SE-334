# HEART — SCSE 2027 paper (whole framework, C1–C4)

IEEE A4 two-column manuscript for the 10th IEEE SCSE 2027 (University of Kelaniya).
Limits checked by the build: at most 6 pages, abstract at most 300 words, at most 5 keywords.

## Build

```powershell
$env:NODE_PATH = "<folder with node_modules/docx>"
python make_figures.py                      # Fig. 1 architecture, Fig. 2 joint C1+C2 result
node build_paper.js                         # HEART_SCSE2027_submission_blind.docx  (double-blind, submit this as PDF)
node build_paper.js --camera                # HEART_SCSE2027_camera_ready.docx     (authors + acknowledgment)
python render.py HEART_SCSE2027_submission_blind.docx   # PDF through MS Word + page/font check
```

Every number in the text is computed from result files by `results_digest.js`; none is typed by hand.

| Component | Source of its numbers |
|---|---|
| C1 | `env testing/results/*.json` (live checks, step-sync experiment, attribution benchmark) |
| C2 | `biometry/results/exp-03/summary.json`, `exp-05/summary.json` |
| C1 + C2 | `env testing/results/joint_c1_c2_experiment.json`, produced by `env testing/evaluation/joint_c1_c2_experiment.py` (sessions in `biometry/results/exp-02/joint2027-*`; `joint-*` holds the four December 2026 sessions, no longer reported) |
| C3 | `reported_results.json`, transcribed from `vision_oracle/notebooks/C3_v3_measured_results.ipynb` (earlier models) and `vision_oracle/docs/C3_FINAL_EVIDENCE_AND_PP2_RUNBOOK.md` (current adapter, v4) |
| C4 | `reported_results.json`, transcribed from `component4/docs/experiment-log.md` |
| The chain (C1 + C2 + C4; C3 absent) | `results/integration/`, described in its README |

## Before submission — each team member

1. **C3 and C4 leads:** check your block in `reported_results.json` against your own records and set
   `confirmed_by_lead` to `true`. The raw evidence (`vision_oracle/evidence/15_model_v3/`,
   `component4/evaluation/runs/`) is not in this repository, so it could not be re-checked here.
2. **C2 lead:** RQ2 states that the spread coefficient (0.493) was taken from Bi et al., the same study
   EXP-03 compares against, so EXP-03 verifies the implementation rather than out-of-sample realism.
   Correct this if the coefficient has an independent source.
3. **Everyone:** read the whole paper and agree to be an author. Confirm the author order and the
   spelling of names in `paper_content.js` (`AUTH`), and whether the supervisors are co-authors.
4. Keep the AI-assistance statement in the camera-ready acknowledgment (IEEE policy).

## Things found while preparing this paper

- `results/exp-02/mon-joint-session/` (the coupling result in the earlier team draft) was produced by
  `biometry/run_simulated_exp02.py`, but its manifest names the device `pixel-7-pro-physical-baseline`.
  It is simulated data and must not be reported as a physical-device run. This paper uses the live
  joint sessions instead.
- The earlier team draft (`publication/HEART_IEEE_SCSE2027_Publication_Updated.docx`) reports a
  latency/FPS table whose source file (`results/experiment_results.json`) is not produced by any
  script in the repository (`run_paper_benchmark.py` only prints it); its P95 is 4950 ms in every row,
  which is a timeout ceiling. It also claims 0.66–25 ms dispatch within a 100 ms SLA, while C1's
  measured dispatch is about 60–590 ms per stressor. Its C3 figures (69.62% recall etc.) come from a
  notebook marked SUPERSEDED by the C3 lead.
- `biometry/run_exp02.py` gained an `--exclude` option (default empty, so existing behaviour is
  unchanged) so that arms can be kept on one screen.
