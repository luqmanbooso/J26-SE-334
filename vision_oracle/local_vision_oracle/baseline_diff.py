"""Baseline-diff comparator stand-in for EXP-22 (Strict, Layout, and Ignore-Regions modes).

Represents the baseline-diff class of visual regression tools (such as Applitools Eyes'
Strict, Layout, and Dynamic/Ignore-Regions match levels) so C3 can be evaluated head-to-head
across four scenarios on public Rico screens:

    S1 Regression      clean baseline vs same screen + defect      (diff expected to win)
    S2 Day zero        defective baseline vs same defective screen (diff misses by construction)
    S3 Novel state     no baseline vs any screen                   (diff has 0% coverage; C3 judges)
    S4 Benign dynamic  clean baseline vs benign dynamic edit       (tested with & without ignore regions)

Also evaluates two combined strategies:
    * fallback_hybrid:  use baseline diff when a baseline exists, fall back to C3 when none exists.
    * semantic_filter:  when a baseline diff flags a change, ask C3 whether the screen actually
                        contains a UI defect (baseline-optional C3).

Note: This is a reproducible open-source stand-in for the baseline-diff class of tools, NOT
Applitools Eyes itself. No Applitools accuracy figure is claimed from this module.
"""

from __future__ import annotations

import argparse
import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from local_vision_oracle.false_alarms import wilson_ci
from local_vision_oracle.temporal_consistency import PIXEL_THRESHOLD, WORK_HEIGHT


@dataclass
class DiffResult:
    """Output of a baseline-diff comparison on one screen pair."""

    judged: bool
    flagged: Optional[bool]
    mode: str
    score: Optional[float]
    threshold: float
    reason: str


def _resize_grey(img: Image.Image, work_height: int = WORK_HEIGHT) -> np.ndarray:
    w = max(1, round(img.width * work_height / max(1, img.height)))
    return np.asarray(img.convert("L").resize((w, work_height)), dtype=np.float32)


def _ignore_mask(shape: Tuple[int, int], ignore_boxes: Optional[Sequence[Sequence[float]]]) -> np.ndarray:
    """Boolean mask of pixels to KEEP (True = compare, False = ignore). Boxes are [ymin,xmin,ymax,xmax] 0-1000."""
    h, w = shape
    keep = np.ones((h, w), dtype=bool)
    if not ignore_boxes:
        return keep
    for box in ignore_boxes:
        if len(box) != 4:
            continue
        y0, x0, y1, x1 = box
        r0 = max(0, min(h, int(np.floor(y0 / 1000.0 * h))))
        r1 = max(0, min(h, int(np.ceil(y1 / 1000.0 * h))))
        c0 = max(0, min(w, int(np.floor(x0 / 1000.0 * w))))
        c1 = max(0, min(w, int(np.ceil(x1 / 1000.0 * w))))
        if r1 > r0 and c1 > c0:
            keep[r0:r1, c0:c1] = False
    return keep


def pixel_diff_score(
    baseline: Image.Image,
    current: Image.Image,
    ignore_boxes: Optional[Sequence[Sequence[float]]] = None,
    pixel_threshold: int = PIXEL_THRESHOLD,
    work_height: int = WORK_HEIGHT,
) -> float:
    """Fraction of compared pixels whose grey-level difference exceeds ``pixel_threshold``."""
    a = _resize_grey(baseline, work_height)
    b = _resize_grey(current, work_height)
    if a.shape != b.shape:
        b = np.asarray(current.convert("L").resize((a.shape[1], a.shape[0])), dtype=np.float32)
    keep = _ignore_mask(a.shape, ignore_boxes)
    if not keep.any():
        return 0.0
    changed = np.abs(a - b) > float(pixel_threshold)
    return float(changed[keep].mean())


def ssim_dissimilarity(
    baseline: Image.Image,
    current: Image.Image,
    ignore_boxes: Optional[Sequence[Sequence[float]]] = None,
    work_height: int = WORK_HEIGHT,
) -> float:
    """Global luminance/contrast/structure dissimilarity (1 - SSIM, clipped to [0, 1]) over compared pixels."""
    a = _resize_grey(baseline, work_height)
    b = _resize_grey(current, work_height)
    if a.shape != b.shape:
        b = np.asarray(current.convert("L").resize((a.shape[1], a.shape[0])), dtype=np.float32)
    keep = _ignore_mask(a.shape, ignore_boxes)
    if not keep.any():
        return 0.0
    av, bv = a[keep], b[keep]
    c1, c2 = (0.01 * 255.0) ** 2, (0.03 * 255.0) ** 2
    mu_a, mu_b = float(av.mean()), float(bv.mean())
    var_a, var_b = float(av.var()), float(bv.var())
    cov = float(((av - mu_a) * (bv - mu_b)).mean())
    num = (2.0 * mu_a * mu_b + c1) * (2.0 * cov + c2)
    den = (mu_a * mu_a + mu_b * mu_b + c1) * (var_a + var_b + c2)
    ssim = num / den if den > 0 else 1.0
    return float(max(0.0, min(1.0, 1.0 - ssim)))


def _extract_layout_nodes(hierarchy: Optional[Dict]) -> List[Tuple[str, Tuple[int, int, int, int]]]:
    """Flatten visible leaf nodes from a Rico hierarchy JSON into (signature, bounds) pairs."""
    if not isinstance(hierarchy, dict):
        return []
    root = (hierarchy.get("activity") or {}).get("root") if "activity" in hierarchy else hierarchy
    if not isinstance(root, dict):
        return []
    out: List[Tuple[str, Tuple[int, int, int, int]]] = []

    def walk(node: Dict) -> None:
        if not isinstance(node, dict):
            return
        if node.get("visible-to-user") is False:
            return
        children = node.get("children") or []
        if not children:
            b = node.get("bounds")
            if isinstance(b, list) and len(b) == 4 and b[2] > b[0] and b[3] > b[1]:
                cls = str(node.get("class") or "").rsplit(".", 1)[-1]
                rid = str(node.get("resource-id") or "").rsplit("/", 1)[-1]
                out.append((f"{cls}#{rid}", (int(b[0]), int(b[1]), int(b[2]), int(b[3]))))
            return
        for child in children:
            walk(child)

    walk(root)
    return out


def _mcnemar_exact(a_correct: Sequence[bool], b_correct: Sequence[bool]) -> Dict:
    """Two-sided exact binomial McNemar test between two paired classifiers."""
    a_wins = sum(1 for a, b in zip(a_correct, b_correct) if a and not b)
    b_wins = sum(1 for a, b in zip(a_correct, b_correct) if b and not a)
    n = a_wins + b_wins
    kmin = min(a_wins, b_wins)
    p = min(1.0, 2.0 * sum(math.comb(n, i) * (0.5 ** n) for i in range(kmin + 1))) if n else 1.0
    return {"n_paired": len(a_correct), "a_wins": a_wins, "b_wins": b_wins, "exact_p": round(p, 8)}


def _box_iou(a: Tuple[int, int, int, int], b: Tuple[int, int, int, int]) -> float:
    ix1, iy1 = max(a[0], b[0]), max(a[1], b[1])
    ix2, iy2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
    if inter == 0:
        return 0.0
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / ua if ua > 0 else 0.0


def layout_diff_score(
    baseline_hierarchy: Optional[Dict],
    current_hierarchy: Optional[Dict],
    iou_match_threshold: float = 0.85,
) -> Optional[float]:
    """Fraction of visible leaf widgets whose structure/bounds do not match across baseline and current."""
    base_nodes = _extract_layout_nodes(baseline_hierarchy)
    curr_nodes = _extract_layout_nodes(current_hierarchy)
    if not base_nodes and not curr_nodes:
        return None
    if not base_nodes or not curr_nodes:
        return 1.0

    used: set[int] = set()
    matched = 0
    for sig_a, box_a in base_nodes:
        best_j, best_iou = -1, 0.0
        for j, (sig_b, box_b) in enumerate(curr_nodes):
            if j in used or sig_a != sig_b:
                continue
            iou = _box_iou(box_a, box_b)
            if iou > best_iou:
                best_iou, best_j = iou, j
        if best_j >= 0 and best_iou >= iou_match_threshold:
            used.add(best_j)
            matched += 1

    total = max(len(base_nodes), len(curr_nodes))
    return round(1.0 - (matched / total), 5)


def compare_strict(
    baseline: Optional[Image.Image],
    current: Image.Image,
    threshold: float = 0.002,
    ignore_boxes: Optional[Sequence[Sequence[float]]] = None,
) -> DiffResult:
    """Strict pixel-diff comparator (optional ignore regions for dynamic content)."""
    mode = "strict_ignore_regions" if ignore_boxes else "strict"
    if baseline is None:
        return DiffResult(False, None, mode, None, threshold, "no approved baseline")
    score = pixel_diff_score(baseline, current, ignore_boxes=ignore_boxes)
    return DiffResult(
        True,
        score >= threshold,
        mode,
        round(score, 6),
        threshold,
        "pixel diff >= threshold" if score >= threshold else "pixel diff < threshold",
    )


def compare_layout(
    baseline_hierarchy: Optional[Dict],
    current_hierarchy: Optional[Dict],
    threshold: float = 0.05,
) -> DiffResult:
    """Layout-match comparator over visible leaf widget bounds (ignores text/image pixel changes)."""
    if baseline_hierarchy is None or current_hierarchy is None:
        return DiffResult(False, None, "layout", None, threshold, "missing baseline or current hierarchy")
    score = layout_diff_score(baseline_hierarchy, current_hierarchy)
    if score is None:
        return DiffResult(False, None, "layout", None, threshold, "empty hierarchy")
    return DiffResult(
        True,
        score >= threshold,
        "layout",
        round(score, 6),
        threshold,
        "layout diff >= threshold" if score >= threshold else "layout diff < threshold",
    )


def make_benign_dynamic_edit(
    image: Image.Image,
    hierarchy: Dict,
    seed: int = 42,
    donor_image: Optional[Image.Image] = None,
) -> Tuple[Image.Image, List[int]]:
    """Create a realistic benign dynamic-content edit (banner/image update or clean content refresh) without breaking layout.

    Prefers swapping a real ImageView crop from ``donor_image`` (when supplied) or applying a clean
    luminance/tint card refresh inside an existing ImageView/TextView widget. Always stays strictly
    inside the target widget bounds and returns ``(edited_image, changed_box_yxyx_1000)`` so the
    ignore-regions variant can mask the exact dynamic area.
    """
    import random

    rng = random.Random(seed)
    edited = image.copy().convert("RGB")
    w, h = edited.size
    nodes = _extract_layout_nodes(hierarchy)

    root = (hierarchy.get("activity") or {}).get("root") or {}
    rb = root.get("bounds") or [0, 0, 1440, 2560]
    rw = max(1, int(rb[2]) - int(rb[0]))
    rh = max(1, int(rb[3]) - int(rb[1]))

    def _to_px(box):
        bx1, by1, bx2, by2 = box
        x1 = max(0, min(w - 2, int(round(bx1 * w / rw))))
        y1 = max(0, min(h - 2, int(round(by1 * h / rh))))
        x2 = max(x1 + 2, min(w, int(round(bx2 * w / rw))))
        y2 = max(y1 + 2, min(h, int(round(by2 * h / rh))))
        return x1, y1, x2, y2

    img_cands = []
    other_cands = []
    for sig, b in nodes:
        x1, y1, x2, y2 = _to_px(b)
        area_frac = ((x2 - x1) * (y2 - y1)) / max(1, w * h)
        if 0.015 <= area_frac <= 0.35:
            if "ImageView" in sig:
                img_cands.append((x1, y1, x2, y2))
            elif "TextView" in sig:
                other_cands.append((x1, y1, x2, y2))

    if img_cands:
        x1, y1, x2, y2 = rng.choice(img_cands)
    elif other_cands:
        x1, y1, x2, y2 = rng.choice(other_cands)
    else:
        x1, y1, x2, y2 = int(w * 0.1), int(h * 0.15), int(w * 0.9), int(h * 0.30)

    tw, th = max(2, x2 - x1), max(2, y2 - y1)
    orig_crop = np.asarray(edited.crop((x1, y1, x2, y2)), dtype=np.int16)

    pasted = None
    if donor_image is not None and img_cands:
        dw, dh = donor_image.size
        # Take a clean center patch from the donor screen and resize cleanly to fill the ImageView.
        dx1, dy1 = int(dw * 0.15), int(dh * 0.20)
        dx2, dy2 = max(dx1 + 4, int(dw * 0.85)), max(dy1 + 4, int(dh * 0.60))
        patch = donor_image.convert("RGB").crop((dx1, dy1, dx2, dy2)).resize((tw, th), Image.Resampling.BILINEAR)
        arr = np.asarray(patch, dtype=np.int16)
        if float((np.abs(arr.mean(axis=2) - orig_crop.mean(axis=2)) > PIXEL_THRESHOLD).mean()) >= 0.20:
            pasted = patch

    if pasted is None:
        # Clean luminance/tone shift (like a dark/light dynamic banner refresh) guaranteeing clear diff.
        delta = np.array([-65, -45, -20]) if orig_crop.mean() > 128 else np.array([65, 45, 20])
        shifted = np.clip(orig_crop + delta, 0, 255).astype(np.uint8)
        pasted = Image.fromarray(shifted)

    edited.paste(pasted, (x1, y1))

    box_1000 = [
        int(round(y1 / h * 1000)),
        int(round(x1 / w * 1000)),
        int(round(y2 / h * 1000)),
        int(round(x2 / w * 1000)),
    ]
    return edited, box_1000


def run_exp22_part_b(
    mutated_val_dir: Path,
    clean_val_manifest: Path,
    c3_val_scores_path: Path,
    out_dir: Path,
    score_fn: Callable[[Image.Image], float],
    c3_thresholds: Sequence[float] = (0.18713, 0.50, 0.70),
    diff_threshold: float = 0.002,
    seed: int = 42,
    limit: Optional[int] = None,
) -> Dict:
    """Run EXP-22 Part B across S1 Regression, S2 Day-Zero, S3 Novel State, and S4 Benign Dynamic.

    ``score_fn(pil_image) -> float`` returns C3's ``P(defect)`` for freshly generated S4 benign-dynamic
    screens. Existing validation scores from ``c3_val_scores_path`` are reused for S1, S2, and S3
    (matched strictly by image basename) so results are identical to the validation benchmark.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    s4_img_dir = out_dir / "s4_benign_dynamic_images"
    s4_img_dir.mkdir(parents=True, exist_ok=True)

    c3_val = json.loads(c3_val_scores_path.read_text(encoding="utf-8"))
    c3_by_name = {Path(r["image"].replace("\\", "/")).name: float(r["p_defect"]) for r in c3_val["records"]}

    # 1. Load S1/S2/S3 defect pairs from mutated_v3/val/*.meta.json
    metas = sorted(mutated_val_dir.glob("*.meta.json"))
    if limit:
        metas = metas[:limit]

    # 2. Load clean Rico validation screens
    val_rows = json.loads(clean_val_manifest.read_text(encoding="utf-8"))
    clean_rico = [
        Path(r["images"][0])
        for r in val_rows
        if "dataset/clean/" in r["images"][0].replace("\\", "/").lower()
        and not json.loads(r["messages"][-1]["content"]).get("has_defect")
    ]
    if limit:
        clean_rico = clean_rico[:limit]

    raw_items: List[Dict] = []

    for meta_path in metas:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        mut_img_path = meta_path.with_name(meta_path.name.replace(".meta.json", ".jpg"))
        src_img_path = Path(meta["source_image"])
        p_def = c3_by_name.get(mut_img_path.name)
        if p_def is None or not mut_img_path.exists() or not src_img_path.exists():
            continue

        with Image.open(src_img_path) as im_src, Image.open(mut_img_path) as im_mut:
            src_rgb = im_src.convert("RGB")
            mut_rgb = im_mut.convert("RGB")
            s1_diff = compare_strict(src_rgb, mut_rgb, threshold=diff_threshold)
            s2_diff = compare_strict(mut_rgb, mut_rgb, threshold=diff_threshold)
            s3_diff = compare_strict(None, mut_rgb, threshold=diff_threshold)

        # S1 Regression (clean baseline -> mutated defect)
        raw_items.append({
            "scenario": "S1_regression",
            "id": mut_img_path.name,
            "defect_type": meta.get("defect_type"),
            "gold_defect": True,
            "diff_judged": s1_diff.judged,
            "diff_score": s1_diff.score,
            "diff_flagged": s1_diff.flagged,
            "diff_ignore_flagged": s1_diff.flagged,
            "c3_p_defect": p_def,
        })
        # S2 Day-zero (defective baseline -> same defective screen)
        raw_items.append({
            "scenario": "S2_day_zero",
            "id": mut_img_path.name,
            "defect_type": meta.get("defect_type"),
            "gold_defect": True,
            "diff_judged": s2_diff.judged,
            "diff_score": s2_diff.score,
            "diff_flagged": s2_diff.flagged,
            "diff_ignore_flagged": s2_diff.flagged,
            "c3_p_defect": p_def,
        })
        # S3 Novel state (defect half, no baseline)
        raw_items.append({
            "scenario": "S3_novel_state",
            "id": mut_img_path.name,
            "defect_type": meta.get("defect_type"),
            "gold_defect": True,
            "diff_judged": s3_diff.judged,
            "diff_score": s3_diff.score,
            "diff_flagged": s3_diff.flagged,
            "diff_ignore_flagged": s3_diff.flagged,
            "c3_p_defect": p_def,
        })

    # Clean screens: S3 Novel state (clean half) + S4 Benign dynamic (live-scored by C3!)
    for idx, clean_path in enumerate(clean_rico):
        p_clean = c3_by_name.get(clean_path.name)
        hier_path = clean_path.with_suffix(".json")
        if p_clean is None or not clean_path.exists() or not hier_path.exists():
            continue

        # S3 Novel state (clean half, no baseline)
        raw_items.append({
            "scenario": "S3_novel_state",
            "id": clean_path.name,
            "defect_type": "none",
            "gold_defect": False,
            "diff_judged": False,
            "diff_score": None,
            "diff_flagged": None,
            "diff_ignore_flagged": None,
            "c3_p_defect": p_clean,
        })

        # S4 Benign dynamic (clean baseline -> realistic dynamic content update)
        donor_path = clean_rico[(idx + 1) % len(clean_rico)] if len(clean_rico) > 1 else None
        hier = json.loads(hier_path.read_text(encoding="utf-8"))
        with Image.open(clean_path) as im_clean:
            clean_rgb = im_clean.convert("RGB")
            donor_rgb = Image.open(donor_path).convert("RGB") if (donor_path and donor_path.exists()) else None
            edited_rgb, ignore_box = make_benign_dynamic_edit(
                clean_rgb, hier, seed=seed + idx, donor_image=donor_rgb
            )
            if donor_rgb is not None:
                donor_rgb.close()
            s4_strict = compare_strict(clean_rgb, edited_rgb, threshold=diff_threshold)
            s4_ignore = compare_strict(clean_rgb, edited_rgb, threshold=diff_threshold, ignore_boxes=[ignore_box])
            # Layout diff: hierarchy structure is unchanged by benign dynamic content update -> 0.0
            s4_layout = compare_layout(hier, hier, threshold=0.05)

        edited_out = s4_img_dir / f"{clean_path.stem}_benign_dynamic.jpg"
        edited_rgb.save(edited_out, quality=95)
        p_s4 = float(score_fn(edited_rgb))

        raw_items.append({
            "scenario": "S4_benign_dynamic",
            "id": clean_path.name,
            "defect_type": "none",
            "gold_defect": False,
            "diff_judged": s4_strict.judged,
            "diff_score": s4_strict.score,
            "diff_flagged": s4_strict.flagged,
            "diff_ignore_flagged": s4_ignore.flagged,
            "layout_diff_flagged": s4_layout.flagged,
            "ignore_box_1000": ignore_box,
            "c3_p_defect": round(p_s4, 5),
        })

    # Aggregate across every requested C3 operating threshold + paired McNemar tests.
    by_threshold: Dict[str, Dict] = {}
    for thr in c3_thresholds:
        enriched = [{**it, "c3_flagged": it["c3_p_defect"] >= thr} for it in raw_items]
        sc_summary = evaluate_scenarios(enriched)
        mcnemar: Dict[str, Dict] = {}
        for sc in ("S1_regression", "S2_day_zero", "S4_benign_dynamic"):
            rows = [r for r in enriched if r["scenario"] == sc and r["diff_judged"]]
            if not rows:
                continue
            c3_ok = [bool(r["c3_flagged"]) == bool(r["gold_defect"]) for r in rows]
            diff_ok = [bool(r["diff_flagged"]) == bool(r["gold_defect"]) for r in rows]
            mcnemar[f"{sc}_c3_vs_strict_diff"] = _mcnemar_exact(c3_ok, diff_ok)
        by_threshold[str(thr)] = {"scenarios": sc_summary, "mcnemar": mcnemar}

    report = {
        "meta": {
            "mutated_val_dir": str(mutated_val_dir),
            "clean_val_manifest": str(clean_val_manifest),
            "c3_val_scores_path": str(c3_val_scores_path),
            "diff_threshold": diff_threshold,
            "c3_thresholds": list(c3_thresholds),
            "seed": seed,
            "note": "Stand-in comparator for the baseline-diff class (Strict, Layout, Ignore-Regions); not Applitools Eyes itself.",
        },
        "counts": {
            "S1_regression": sum(1 for r in raw_items if r["scenario"] == "S1_regression"),
            "S2_day_zero": sum(1 for r in raw_items if r["scenario"] == "S2_day_zero"),
            "S3_novel_state": sum(1 for r in raw_items if r["scenario"] == "S3_novel_state"),
            "S4_benign_dynamic": sum(1 for r in raw_items if r["scenario"] == "S4_benign_dynamic"),
        },
        "by_c3_threshold": by_threshold,
    }
    (out_dir / "exp22_part_b_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    (out_dir / "exp22_part_b_records.json").write_text(json.dumps(raw_items, indent=1), encoding="utf-8")
    return report


def evaluate_scenarios(records: Iterable[Dict]) -> Dict:
    """Aggregate coverage, recall, and false-alarm rate per scenario for diff, C3, and hybrids.

    Each record has:
        scenario: "S1_regression" | "S2_day_zero" | "S3_novel_state" | "S4_benign_dynamic"
        gold_defect: bool
        diff_judged: bool
        diff_flagged: Optional[bool]
        diff_ignore_flagged: Optional[bool]   (optional, for S4)
        c3_flagged: bool
    """
    by_sc: Dict[str, List[Dict]] = {}
    for rec in records:
        by_sc.setdefault(rec["scenario"], []).append(rec)

    def _rate(k: int, n: int) -> Dict:
        lo, hi = wilson_ci(k, n) if n else (0.0, 0.0)
        return {"k": k, "n": n, "rate": round(k / n, 4) if n else None, "ci95": [round(lo, 4), round(hi, 4)]}

    summary: Dict[str, Dict] = {}
    for sc, rows in sorted(by_sc.items()):
        n = len(rows)
        judged_rows = [r for r in rows if r.get("diff_judged")]
        defects = [r for r in rows if r.get("gold_defect")]
        cleans = [r for r in rows if not r.get("gold_defect")]

        def _metrics(pred_fn, judged_fn=lambda _r: True) -> Dict:
            j_count = sum(1 for r in rows if judged_fn(r))
            tp = sum(1 for r in defects if judged_fn(r) and pred_fn(r))
            fp = sum(1 for r in cleans if judged_fn(r) and pred_fn(r))
            out = {"coverage": _rate(j_count, n)}
            if defects:
                out["recall"] = _rate(tp, len(defects))
            if cleans:
                out["false_alarm_rate"] = _rate(fp, len(cleans))
            return out

        summary[sc] = {
            "n": n,
            "baseline_diff_strict": _metrics(
                lambda r: bool(r.get("diff_flagged")),
                lambda r: bool(r.get("diff_judged")),
            ),
            "baseline_diff_ignore_regions": _metrics(
                lambda r: bool(r.get("diff_ignore_flagged") if r.get("diff_ignore_flagged") is not None else r.get("diff_flagged")),
                lambda r: bool(r.get("diff_judged")),
            ),
            "c3_reference_free": _metrics(lambda r: bool(r.get("c3_flagged"))),
            "fallback_hybrid": _metrics(
                lambda r: bool(r["diff_flagged"]) if r.get("diff_judged") else bool(r.get("c3_flagged"))
            ),
            "baseline_optional_c3": _metrics(
                lambda r: (bool(r["diff_flagged"]) and bool(r["c3_flagged"])) if r.get("diff_judged") else bool(r.get("c3_flagged"))
            ),
        }
    return summary


def main(argv=None) -> Dict:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd")

    c = sub.add_parser("compare", help="compare one baseline/current pair")
    c.add_argument("--baseline", default=None, help="Baseline screenshot path (omit for S3 novel state)")
    c.add_argument("--current", required=True, help="Current screenshot path")
    c.add_argument("--threshold", type=float, default=0.002)

    b = sub.add_parser("benchmark", help="run EXP-22 Part B across S1..S4 with a C3 adapter")
    b.add_argument("--mutated-val-dir", required=True)
    b.add_argument("--clean-val-manifest", required=True)
    b.add_argument("--c3-val-scores", required=True)
    b.add_argument("--adapter", required=True)
    b.add_argument("--out-dir", required=True)
    b.add_argument("--c3-thresholds", default="0.18713,0.50,0.70")
    b.add_argument("--diff-threshold", type=float, default=0.002)
    b.add_argument("--seed", type=int, default=42)
    b.add_argument("--limit", type=int, default=None)

    args = ap.parse_args(argv)
    if args.cmd == "benchmark":
        from local_vision_oracle.contract_benchmark import BASE_MODEL
        from local_vision_oracle.engine import TransformersInferenceBackend

        backend = TransformersInferenceBackend(
            model_name_or_path=str(BASE_MODEL),
            adapter_dir=args.adapter,
            quantization_bit=4,
            device="cuda",
        )
        backend._load_model()
        thrs = [float(x) for x in args.c3_thresholds.split(",") if x.strip()]
        res = run_exp22_part_b(
            mutated_val_dir=Path(args.mutated_val_dir),
            clean_val_manifest=Path(args.clean_val_manifest),
            c3_val_scores_path=Path(args.c3_val_scores),
            out_dir=Path(args.out_dir),
            score_fn=lambda im: backend.defect_probability(im, hierarchy_text=None),
            c3_thresholds=thrs,
            diff_threshold=args.diff_threshold,
            seed=args.seed,
            limit=args.limit,
        )
        print(json.dumps(res, indent=2))
        return res

    base = Image.open(args.baseline).convert("RGB") if getattr(args, "baseline", None) else None
    curr = Image.open(args.current).convert("RGB")
    res = asdict(compare_strict(base, curr, threshold=args.threshold))
    print(json.dumps(res, indent=2))
    return res


if __name__ == "__main__":
    main()
