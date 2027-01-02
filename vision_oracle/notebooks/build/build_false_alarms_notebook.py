"""Builds and executes 7_False_Alarms.ipynb from evidence/17_unseen_rico_false_alarms (EXP-13 pilot).

Reads saved scores only; no model, no GPU.

    python vision_oracle/notebooks/build/build_false_alarms_notebook.py
"""
from pathlib import Path

import nbformat as nbf
from nbclient import NotebookClient

md, code = nbf.v4.new_markdown_cell, nbf.v4.new_code_cell
HERE = Path(__file__).resolve().parents[1]

cells = [
    md("""# 7. False alarms on apps C3 has never seen

**The problem in one line:** the test set is about half defective, so a model that flags too much still looks fine. Real apps are mostly clean. OwlEye's authors found visible defects on only about 1.2% of Rico screens.

**What was done:**
- 1,000 Rico screens were chosen from 559 apps that C3 never saw, in training, validation, test or as a source for synthetic defects. At most 3 screens come from each app.
- The frozen v3 adapter scored every screen.
- These screens are **not yet checked by a person**. A few may really be defective, so the flag rate here is an upper bound on the false-alarm rate.

Combined with the recall on the 232 test defects, this gives the precision a tester would see at different bug rates. Run all cells (a few seconds)."""),
    code("""import json, sys
from pathlib import Path
import matplotlib.pyplot as plt

C3 = next(p for p in [Path.cwd().resolve(), *Path.cwd().resolve().parents] if (p / 'evidence' / '17_unseen_rico_false_alarms').exists())
sys.path.insert(0, str(C3))
from local_vision_oracle.false_alarms import sweep, precision_at

EV = C3 / 'evidence' / '17_unseen_rico_false_alarms'
R = json.loads((EV / 'false_alarm_report.json').read_text(encoding='utf-8'))
clean = [r['p_defect'] for r in json.loads((EV / 'v3_unseen_rico_scores.json').read_text(encoding='utf-8'))['records']]
test = json.loads((C3 / 'evidence' / '15_model_v3' / 'v3_test_scores.json').read_text(encoding='utf-8'))['records']
defects = [r['p_defect'] for r in test if r['gold_has']]
test_clean = [r['p_defect'] for r in test if not r['gold_has']]
op = R['operating_point']
print(f"Unseen-app screens: {R['n_clean']}   test defects: {R['n_defects']}   threshold: {op['threshold']}")
print(f"Flagged as defective: {op['false_alarm_rate']:.1%}  (95% CI {op['false_alarm_ci95'][0]:.1%} to {op['false_alarm_ci95'][1]:.1%})")
print(f"Recall on test defects: {op['recall']:.1%}")
for p, v in op['precision_at'].items():
    print(f"  if {float(p):.1%} of screens were defective, precision would be {v:.1%}")"""),
    md("""## Look at this: where clean screens and defects land
If the two colours overlap a lot, no threshold separates them well."""),
    code("""fig, ax = plt.subplots(figsize=(8, 3.5))
bins = [i / 40 for i in range(41)]
ax.hist(clean, bins=bins, alpha=.55, density=True, label=f'unseen-app screens (n={len(clean)})')
ax.hist(test_clean, bins=bins, alpha=.45, density=True, label=f'test clean screens (n={len(test_clean)})')
ax.hist(defects, bins=bins, alpha=.55, density=True, label=f'test defects (n={len(defects)})')
ax.axvline(op['threshold'], color='k', ls='--', label='current threshold')
ax.set_xlabel('P(defect)'); ax.set_ylabel('density'); ax.legend(fontsize=8); plt.show()"""),
    md("""## Precision a tester would see, by threshold and bug rate
Each line is one bug rate. Read where it crosses 70% (the proposal's target)."""),
    code("""rows = R['sweep']
fig, ax = plt.subplots(figsize=(8, 3.5))
for p in ['0.52', '0.1', '0.05', '0.012']:
    ax.plot([r['threshold'] for r in rows], [r['precision_at'][p] or 0 for r in rows], label=f'bug rate {float(p):.1%}')
ax2 = ax.twinx(); ax2.plot([r['threshold'] for r in rows], [r['recall'] for r in rows], 'k:', label='recall')
ax.axhline(.7, color='red', lw=.8); ax.axvline(op['threshold'], color='grey', ls='--')
ax.set_xlabel('threshold'); ax.set_ylabel('precision'); ax2.set_ylabel('recall (dotted)')
ax.legend(fontsize=8, loc='center right'); plt.show()
for p, row in R['best_recall_with_precision_0.7'].items():
    print(f"bug rate {float(p):.1%}: " + (f"precision >= 70% needs threshold {row['threshold']}, recall {row['recall']:.1%}" if row else 'no threshold reaches 70% precision'))"""),
    md("""## What to conclude
- The flag rate on unseen apps is C3's real-world false-alarm problem in one number. Compare it with the test-set clean screens: if it is higher, the test set flattered the model.
- At realistic bug rates, precision is what a tester feels. The proposal's 70% target holds only at the stated rate.
- These screens are unverified. The 200-screen human check (`docs/LABEL_REVIEW_GUIDE.md`, batch 3) turns this upper bound into a measured rate.
- Next steps in EXP-13: hard negatives, re-chosen threshold, retraining, and the rule-plus-model veto."""),
]

nb = nbf.v4.new_notebook(cells=cells, metadata={"kernelspec": {"name": "python3", "display_name": "Python 3"}})
NotebookClient(nb, timeout=120, resources={"metadata": {"path": str(HERE)}}).execute()
out = HERE / "7_False_Alarms.ipynb"
nbf.write(nb, out)
print("wrote", out)
