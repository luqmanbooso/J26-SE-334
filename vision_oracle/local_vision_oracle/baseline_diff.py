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
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image, ImageDraw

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
) -> Tuple[Image.Image, List[int]]:
    """Create a benign dynamic-content variant (e.g., banner/image tint or timestamp swap) without breaking layout.

    Returns ``(edited_image, changed_box_yxyx_1000)`` so the ignore-regions variant can mask the
    exact dynamic area (fair comparison against Applitools ignore regions / Dynamic match level).
    """
    import random

    rng = random.Random(seed)
    edited = image.copy().convert("RGB")
    w, h = edited.size
    nodes = _extract_layout_nodes(hierarchy)

    # Prefer an ImageView or medium-sized leaf widget inside the screen to simulate dynamic feed/ad/clock content.
    candidates = []
    for sig, (x1, y1, x2, y2) in nodes:
        if "ImageView" in sig or "TextView" in sig:
            bw, bh = x2 - x1, y2 - y1
            if 60 <= bw <= 900 and 30 <= bh <= 600:
                candidates.append((sig, (x1, y1, x2, y2)))

    if candidates:
        _sig, (bx1, by1, bx2, by2) = rng.choice(candidates)
        # Scale Rico 1440x2560 bounds to screenshot pixels.
        root = (hierarchy.get("activity") or {}).get("root") or {}
        rb = root.get("bounds") or [0, 0, 1440, 2560]
        rw = max(1, int(rb[2]) - int(rb[0]))
        rh = max(1, int(rb[3]) - int(rb[1]))
        x1 = max(0, min(w - 2, int(round(bx1 * w / rw))))
        y1 = max(0, min(h - 2, int(round(by1 * h / rh))))
        x2 = max(x1 + 2, min(w, int(round(bx2 * w / rw))))
        y2 = max(y1 + 2, min(h, int(round(by2 * h / rh))))
    else:
        # Fallback: a dynamic hero banner strip in the upper content area.
        x1, y1, x2, y2 = int(w * 0.1), int(h * 0.15), int(w * 0.9), int(h * 0.30)

    # Apply a clean benign content change (subtle hue/luminance swap inside the widget bounds).
    crop = np.asarray(edited.crop((x1, y1, x2, y2)), dtype=np.int16)
    shifted = np.roll(crop, shift=1, axis=2) if crop.std() >= 10 else crop.copy()
    if abs(float(shifted.mean()) - float(crop.mean())) < 35.0:
        delta = np.array([-70, -45, -20]) if crop.mean() > 128 else np.array([70, 45, 20])
        shifted = np.clip(crop + delta, 0, 255)
    edited.paste(Image.fromarray(shifted.astype(np.uint8)), (x1, y1))

    box_1000 = [
        int(round(y1 / h * 1000)),
        int(round(x1 / w * 1000)),
        int(round(y2 / h * 1000)),
        int(round(x2 / w * 1000)),
    ]
    return edited, box_1000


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
    ap.add_argument("--baseline", default=None, help="Baseline screenshot path (omit for S3 novel state)")
    ap.add_argument("--current", required=True, help="Current screenshot path")
    ap.add_argument("--threshold", type=float, default=0.002)
    args = ap.parse_args(argv)

    base = Image.open(args.baseline).convert("RGB") if args.baseline else None
    curr = Image.open(args.current).convert("RGB")
    res = asdict(compare_strict(base, curr, threshold=args.threshold))
    print(json.dumps(res, indent=2))
    return res


if __name__ == "__main__":
    main()
