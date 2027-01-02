"""Temporal self-consistency veto (EXP-21).

Under C2 stress testing, frame n is both the result of action n and the starting
frame of action n+1. The frozen adapter gives identical scores for identical input
(EXP-19), so a verdict that flips from clean to defective while the pixels barely
moved is model instability, not a new bug. A real stress-induced defect changes
pixels, and it changes them where the verdict points.

The previous frame is used only to check the model's own verdict. It is never
diffed against as an approved baseline, and nothing here needs a human to approve it.

Two rules, evaluated and reported separately:
  * S1 (screen level): the whole screen is nearly unchanged (aHash distance <= d).
    Needs no localization, but a small real defect can leave the whole-screen hash
    almost unchanged, so it can cost recall.
  * S2 (region level): the flagged region is unchanged (changed-pixel share < e).
    Depends on the flagged box being roughly right.

A flagged frame is then one of:
  veto   previous frame was clean and the rule says nothing changed: drop the verdict
  merge  previous frame was already flagged and nothing changed: the same finding
  keep   the screen or region changed, or there is no previous frame to check against

Boxes are [ymin, xmin, ymax, xmax] in 0-1000, as everywhere else in C3.

    python -m local_vision_oracle.temporal_consistency pixel-check \\
        --meta-dir evidence/12_dataset_v3/mutated_v3/val --output <file.json>
"""

from __future__ import annotations

import argparse
import json
import random
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence

import numpy as np
from PIL import Image

from local_vision_oracle.false_alarms import wilson_ci

HASH_SIDE = 16          # 16 x 16 = 256-bit aHash, the same algorithm as C2's fingerprint
DEFAULT_D = 10          # bits that may differ and still be "the same screen"
DEFAULT_E = 0.01        # share of region pixels that must change to count as changed
PIXEL_THRESHOLD = 25    # grey-level difference (0-255) that counts as a changed pixel
WORK_HEIGHT = 480       # both frames are scaled to this height before comparing


def screen_fingerprint(image: Image.Image, side: int = HASH_SIDE) -> str:
    """Average-hash of a downscaled grey image as hex. Same algorithm as C2's `ahash`."""
    grey = image.convert("L").resize((side, side))
    px = list(grey.tobytes())
    avg = sum(px) / len(px)
    bits = "".join("1" if p >= avg else "0" for p in px)
    return "{:0{}x}".format(int(bits, 2), side * side // 4)


def fingerprint_distance(a: str, b: str) -> int:
    """Hamming distance between two fingerprints; huge when they cannot be compared."""
    if not a or not b or len(a) != len(b):
        return 10 ** 9
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def _grey_pair(before: Image.Image, after: Image.Image, work_height: int = WORK_HEIGHT):
    w = max(1, round(before.width * work_height / before.height))
    a = np.asarray(before.convert("L").resize((w, work_height)), dtype=np.int16)
    b = np.asarray(after.convert("L").resize((w, work_height)), dtype=np.int16)
    return a, b


def _slice(box: Sequence[float], shape, pad: float):
    h, w = shape
    y0, x0, y1, x1 = box
    y0, x0, y1, x1 = y0 - pad * 1000, x0 - pad * 1000, y1 + pad * 1000, x1 + pad * 1000
    r0 = max(0, int(np.floor(y0 / 1000 * h)))
    r1 = min(h, int(np.ceil(y1 / 1000 * h)))
    c0 = max(0, int(np.floor(x0 / 1000 * w)))
    c1 = min(w, int(np.ceil(x1 / 1000 * w)))
    return r0, r1, c0, c1


def region_change(before: Image.Image, after: Image.Image, box: Optional[Sequence[float]],
                  pad: float = 0.02, pixel_threshold: int = PIXEL_THRESHOLD) -> Optional[float]:
    """Share of pixels in the (padded) region that differ between two frames, or None without a box."""
    if not box or len(box) != 4:
        return None
    a, b = _grey_pair(before, after)
    r0, r1, c0, c1 = _slice(box, a.shape, pad)
    if r1 <= r0 or c1 <= c0:
        return None
    diff = np.abs(a[r0:r1, c0:c1] - b[r0:r1, c0:c1])
    return float((diff > pixel_threshold).mean())


@dataclass
class Decision:
    verdict: str                         # "clean" | "keep" | "veto" | "merge"
    reason: str
    distance: Optional[int] = None       # aHash distance to the previous frame
    region_change: Optional[float] = None
    rule: Optional[str] = None           # "S1" | "S2" when a rule fired


def decide(post_score: float, threshold: float, pre_score: Optional[float] = None,
           distance: Optional[int] = None, region: Optional[float] = None,
           d: int = DEFAULT_D, e: float = DEFAULT_E,
           use_screen: bool = True, use_region: bool = True) -> Decision:
    """Verdict for one frame given its score and what changed since the previous frame."""
    if post_score < threshold:
        return Decision("clean", "below threshold", distance, region)
    if pre_score is None:
        return Decision("keep", "no previous frame to check against", distance, region)
    rule = None
    if use_screen and distance is not None and distance <= d:
        rule = "S1"
    elif use_region and region is not None and region < e:
        rule = "S2"
    if rule is None:
        return Decision("keep", "screen or flagged region changed since the previous frame", distance, region)
    if pre_score < threshold:
        why = "screen unchanged since a clean frame" if rule == "S1" else "flagged region unchanged since a clean frame"
        return Decision("veto", why, distance, region, rule)
    return Decision("merge", "same finding as the previous frame, nothing changed", distance, region, rule)


def run_session(frames: List[Dict], threshold: float, d: int = DEFAULT_D, e: float = DEFAULT_E,
                use_screen: bool = True, use_region: bool = True, pad: float = 0.02) -> List[Dict]:
    """Apply the veto down one session.

    Each frame is ``{"action_id", "score", "image" (PIL), "box" (optional)}``. Returns one dict per
    frame with a ``decision`` and, for kept or merged findings, ``first_action_id``: the earliest
    action in the unbroken run of flagged frames the finding belongs to (the action to blame).
    """
    out: List[Dict] = []
    origin: Optional[str] = None
    for i, f in enumerate(frames):
        prev = frames[i - 1] if i else None
        distance = region = None
        if prev is not None and f.get("image") is not None and prev.get("image") is not None:
            distance = fingerprint_distance(screen_fingerprint(prev["image"]), screen_fingerprint(f["image"]))
            region = region_change(prev["image"], f["image"], f.get("box"), pad=pad)
        dec = decide(f["score"], threshold, prev["score"] if prev else None, distance, region,
                     d, e, use_screen, use_region)
        rec = {"action_id": f.get("action_id"), "score": f["score"], "decision": dec, "first_action_id": None}
        if dec.verdict == "keep":
            origin = f.get("action_id")
            rec["first_action_id"] = origin
        elif dec.verdict == "merge":
            rec["first_action_id"] = origin or f.get("action_id")
        else:
            origin = None
        out.append(rec)
    return out


def veto_effect(rows: Iterable[Dict]) -> Dict:
    """False alarms and recall with and without the veto.

    Rows: ``{"kind": "clean" | "defect", "score": float, "verdict": str}`` where ``verdict`` is the
    `Decision.verdict` for that frame. Merged frames count as removed new alarms (they repeat an
    earlier one) and are reported separately.
    """
    rows = list(rows)
    clean = [r for r in rows if r["kind"] == "clean"]
    defect = [r for r in rows if r["kind"] == "defect"]

    def flagged(rs, after: bool):
        if not after:
            return sum(1 for r in rs if r["verdict"] != "clean")
        return sum(1 for r in rs if r["verdict"] == "keep")

    def pack(k, n):
        lo, hi = wilson_ci(k, n) if n else (0.0, 0.0)
        return {"k": k, "n": n, "rate": round(k / n, 4) if n else None, "ci95": [round(lo, 4), round(hi, 4)]}

    return {
        "false_alarms_before": pack(flagged(clean, False), len(clean)),
        "false_alarms_after": pack(flagged(clean, True), len(clean)),
        "recall_before": pack(flagged(defect, False), len(defect)),
        "recall_after": pack(flagged(defect, True), len(defect)),
        "vetoed_clean": sum(1 for r in clean if r["verdict"] == "veto"),
        "vetoed_defect": sum(1 for r in defect if r["verdict"] == "veto"),
        "merged": sum(1 for r in rows if r["verdict"] == "merge"),
    }


def select_params(grid_rows: Dict, max_recall_loss: float = 0.05) -> Optional[Dict]:
    """Pick the (d, e) with the lowest false-alarm rate whose recall loss stays within the budget.

    ``grid_rows`` maps a ``(d, e)`` pair to a `veto_effect` result. Selection uses validation data only.
    """
    best = None
    for key, eff in grid_rows.items():
        rb, ra = eff["recall_before"]["rate"], eff["recall_after"]["rate"]
        fa = eff["false_alarms_after"]["rate"]
        if rb is None or ra is None or fa is None or rb - ra > max_recall_loss:
            continue
        if best is None or fa < best["false_alarm_rate"]:
            best = {"d": key[0], "e": key[1], "false_alarm_rate": fa, "recall_loss": round(rb - ra, 4)}
    return best


def control_box(box: Sequence[float], rng: random.Random) -> Optional[List[int]]:
    """A box of the same size that does not touch ``box``, or None when the screen has no room for one.

    Used to measure the noise floor of the pixel check. Large boxes (for example a missing list that
    covers most of the screen) leave no untouched area of that size, so they get no control.
    """
    y0, x0, y1, x1 = box
    h, w = y1 - y0, x1 - x0
    for _ in range(200):
        ny = rng.randint(0, max(0, 1000 - int(h)))
        nx = rng.randint(0, max(0, 1000 - int(w)))
        if ny + h < y0 - 30 or ny > y1 + 30 or nx + w < x0 - 30 or nx > x1 + 30:
            return [ny, nx, int(ny + h), int(nx + w)]
    return None


def shift_box(box: Sequence[float], dy: float, dx: float) -> List[int]:
    """The same box moved by (dy, dx) in 0-1000 units, kept inside the screen. Mimics a coarse predicted box."""
    y0, x0, y1, x1 = box
    h, w = y1 - y0, x1 - x0
    ny = min(max(0, y0 + dy), 1000 - h)
    nx = min(max(0, x0 + dx), 1000 - w)
    return [int(ny), int(nx), int(ny + h), int(nx + w)]


def _quantiles(values: List[float]) -> Dict:
    if not values:
        return {}
    a = np.asarray(values)
    return {q: round(float(np.quantile(a, p)), 5) for q, p in
            (("min", 0), ("p05", .05), ("p25", .25), ("median", .5), ("p75", .75), ("p95", .95), ("p99", .99), ("max", 1))}


def pixel_check(meta_dir: str, seed: int = 7, e_grid: Sequence[float] = (0.0005, 0.001, 0.002, 0.005, 0.01, 0.02, 0.05),
                pad: float = 0.02, limit: Optional[int] = None,
                shifts: Sequence[int] = (25, 50, 100)) -> Dict:
    """Pixel-only test of S2 on real (clean source, mutated screen) pairs with their exact defect box.

    For each pair it measures the changed-pixel share inside the true defect box (a defect that
    must survive the veto) and inside a same-size control box that the mutation never touched (the
    noise floor, mostly from JPEG re-encoding). No model is involved. The gold box is the best case.
    A model's predicted box is coarser (median vertical centre error about 5% of the screen height in
    EXP-09), so each defect box is also moved by ``shifts`` units (random direction) to show how the
    region rule behaves with a box that is only roughly right.
    """
    rng = random.Random(seed)
    metas = sorted(Path(meta_dir).glob("*.meta.json"))
    if limit:
        metas = metas[:limit]
    rows: List[Dict] = []
    for mp in metas:
        meta = json.loads(mp.read_text(encoding="utf-8"))
        mutated = mp.with_name(mp.name.replace(".meta.json", ".jpg"))
        src = Path(meta["source_image"])
        if not mutated.exists() or not src.exists() or not meta.get("bounding_box"):
            continue
        with Image.open(src) as s, Image.open(mutated) as m:
            before, after = s.convert("RGB"), m.convert("RGB")
        box = meta["bounding_box"]
        ctrl = control_box(box, rng)
        row = {
            "file": mutated.name, "type": meta["defect_type"], "box": box,
            "defect_change": region_change(before, after, box, pad),
            "control_change": region_change(before, after, ctrl, pad) if ctrl else None,
            "distance": fingerprint_distance(screen_fingerprint(before), screen_fingerprint(after)),
        }
        for j in shifts:
            ang = rng.uniform(0, 2 * np.pi)
            row[f"shift{j}_change"] = region_change(before, after, shift_box(box, j * np.sin(ang), j * np.cos(ang)), pad)
        rows.append(row)
    types = sorted({r["type"] for r in rows})

    def share(values, e, ge=True):
        v = [x for x in values if x is not None]
        return round(sum(1 for x in v if (x >= e if ge else x < e)) / len(v), 4) if v else None

    d_all = [r["defect_change"] for r in rows]
    c_all = [r["control_change"] for r in rows]
    return {
        "meta_dir": str(meta_dir), "n_pairs": len(rows), "n_with_control": sum(1 for x in c_all if x is not None),
        "pad": pad, "pixel_threshold": PIXEL_THRESHOLD,
        "defect_change_quantiles": _quantiles([x for x in d_all if x is not None]),
        "control_change_quantiles": _quantiles([x for x in c_all if x is not None]),
        "distance_quantiles": _quantiles([r["distance"] for r in rows]),
        "by_e": {str(e): {
            "defects_kept": share(d_all, e),
            "controls_vetoed": share(c_all, e, ge=False),
            "by_type_defects_kept": {t: share([r["defect_change"] for r in rows if r["type"] == t], e) for t in types},
            "defects_kept_with_shifted_box": {str(j): share([r[f"shift{j}_change"] for r in rows], e) for j in shifts},
        } for e in e_grid},
        "share_defects_hash_within_d": {str(d): share([r["distance"] for r in rows], d + 1, ge=False) for d in (2, 5, 10, 20)},
        "rows": rows,
    }


def main(argv=None) -> Dict:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pixel-check", help="pixel-only test of the region rule on mutated screens")
    p.add_argument("--meta-dir", required=True)
    p.add_argument("--output", required=True)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--limit", type=int, default=None)
    args = ap.parse_args(argv)
    result = pixel_check(args.meta_dir, seed=args.seed, limit=args.limit)
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "rows"}, indent=1))
    return result


if __name__ == "__main__":
    main()
