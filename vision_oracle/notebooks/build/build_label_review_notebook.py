"""Builds and executes 6_Label_Review.ipynb: progress and agreement of the human label review.

Reads label files only; no model, no GPU. Re-run it any time to refresh the numbers.

    python vision_oracle/notebooks/build/build_label_review_notebook.py
"""
from pathlib import Path

import nbformat as nbf
from nbclient import NotebookClient

md, code = nbf.v4.new_markdown_cell, nbf.v4.new_code_cell
HERE = Path(__file__).resolve().parents[1]

cells = [
    md("""# 6. Human label review: how far along, and how much did it change?

Every C3 result so far was scored against labels made with model help. This notebook tracks the human check of those labels (tool: `local_vision_oracle.label_review`, guide: `docs/LABEL_REVIEW_GUIDE.md`).

**How to read it:** first the progress bars, then how often the human changed the model-assisted label, then the agreement between two reviewers, if a second reviewer has started. Run all cells (a few seconds)."""),
    code("""import json, sys
from collections import Counter
from pathlib import Path
import matplotlib.pyplot as plt
from PIL import Image, ImageDraw

C3 = next(p for p in [Path.cwd().resolve(), *Path.cwd().resolve().parents] if (p / 'evidence' / '18_label_review').exists())
sys.path.insert(0, str(C3))   # this repo's module, not an older installed copy
from local_vision_oracle.label_review import LabelStore, cohen_kappa, load_items, progress, label_key

LR = C3 / 'evidence' / '18_label_review'
ORIGINAL = json.loads((C3 / 'evidence' / '12_dataset_v3' / 'owleye_labels_v3_all.json').read_text(encoding='utf-8'))
REVIEW = LabelStore(str(LR / 'owleye_labels_human_review.json'))
batches = {'OwlEye test (83)': LR / 'owleye_test_to_verify.json', 'OwlEye val (82)': LR / 'owleye_val_to_verify.json'}
for name, manifest in batches.items():
    p = progress(load_items(str(manifest)), REVIEW)
    print(f"{name}: {p['reviewed']} of {p['total']} reviewed  {p['by_status']}")"""),
    md("""## Look at this: progress per batch"""),
    code("""fig, ax = plt.subplots(figsize=(7, 1.8))
for row, (name, manifest) in enumerate(batches.items()):
    p = progress(load_items(str(manifest)), REVIEW)
    ax.barh(row, p['total'], color='#e2e8f0'); ax.barh(row, p['reviewed'], color='#2563eb')
    ax.text(p['total'], row, f"  {p['reviewed']}/{p['total']}", va='center')
ax.set_yticks(range(len(batches)), list(batches)); ax.set_xlabel('screens'); ax.set_title('Human-verified so far'); plt.show()"""),
    md("""## Did the human change the model-assisted labels?
For every reviewed screen, compare the person's verdict and type with the original model-assisted label. Many changes mean the earlier test numbers need rescoring on the verified labels."""),
    code("""changes = Counter()
for key, lab in REVIEW.labels.items():
    if not lab.get('human_verified') or key not in ORIGINAL:
        continue
    o = ORIGINAL[key]
    if o.get('status') != lab['status']:
        changes[f"verdict {o.get('status')} -> {lab['status']}"] += 1
    elif lab['status'] == 'labelled' and o.get('defect_type') != lab.get('defect_type'):
        changes['type changed'] += 1
    elif lab['status'] == 'labelled' and o.get('bounding_box') != lab.get('bounding_box'):
        changes['box redrawn'] += 1
    else:
        changes['confirmed unchanged'] += 1
print(dict(changes) if changes else 'No screens reviewed yet: start batch 1 (see docs/LABEL_REVIEW_GUIDE.md).')"""),
    md("""## Agreement between two reviewers (Cohen's kappa)
Needs `evidence/18_label_review/owleye_test_reviewer2.json` from a second person. Above 0.8 is strong; below 0.6 means the rules need tightening."""),
    code("""second = LR / 'owleye_test_reviewer2.json'
if second.exists():
    other = json.loads(second.read_text(encoding='utf-8'))
    print('defect vs clean:', cohen_kappa(REVIEW.labels, other, 'binary'))
    print('defect type    :', cohen_kappa(REVIEW.labels, other, 'defect_type'))
else:
    print('No second reviewer yet.')"""),
    md("""## What a reviewed label looks like
Up to four reviewed defects, with the human box in red."""),
    code("""done = [(k, v) for k, v in REVIEW.labels.items() if v.get('human_verified') and v.get('bounding_box')][:4]
if not done:
    print('No reviewed boxes yet.')
else:
    paths = {label_key(p): p for m in batches.values() for p in load_items(str(m))}
    fig, axes = plt.subplots(1, len(done), figsize=(3.2 * len(done), 5))
    for ax, (k, v) in zip(axes if len(done) > 1 else [axes], done):
        im = Image.open(paths[k]).convert('RGB'); w, h = im.size; y0, x0, y1, x1 = v['bounding_box']
        ImageDraw.Draw(im).rectangle([x0 * w / 1000, y0 * h / 1000, x1 * w / 1000, y1 * h / 1000], outline='red', width=max(3, w // 150))
        ax.imshow(im); ax.set_title(v['defect_type'], fontsize=9); ax.axis('off')
    plt.show()"""),
]

nb = nbf.v4.new_notebook(cells=cells, metadata={"kernelspec": {"name": "python3", "display_name": "Python 3"}})
NotebookClient(nb, timeout=120, resources={"metadata": {"path": str(HERE)}}).execute()
out = HERE / "6_Label_Review.ipynb"
nbf.write(nb, out)
print("wrote", out)
