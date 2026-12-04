"""EXP-14 Hierarchy Element Grounding and Localization Benchmark for Component 3.

Bridges coarse 2B VLM region predictions to exact Android layout nodes (UIAutomator XML
or Rico JSON) with zero extra GPU VRAM, and benchmarks all EXP-14 localization arms and
metrics side by side:

Metrics (matching EXP-14 protocol):
  1. Mean / median IoU and share at IoU >= 0.5 (plus coarse IoU >= 0.25)
  2. Class-agnostic and class-aware AP@0.5 and AR@0.5 (Nighthawk comparison format)
  3. Center distance in pixels and area ratio (RotDroid comparison format)
  4. Element-Hit@1 (exact layout node match + strict resource-id match — what C4 needs)
  5. Peak GPU VRAM (< 4 GB budget) and latency percentiles (p50, p95, mean)

Arms:
  - Arm A: Raw VLM coordinate generation (baseline)
  - Arm B1: Nearest-IoU hierarchy snap (existing ``hierarchy_text.resolve_element``)
  - Arm B2: Type-aware + visual-cue hierarchy grounder (CPU < 5 ms, 0 MB extra VRAM)
  - Arm B3: Set-of-Marks (SoM) VLM element selection via ``disable_adapter()``
            (0 MB extra VRAM, chooses numbered layout candidate [1..K] instead of coords)

Usage:
    python -m vision_oracle.local_vision_oracle.element_grounder ^
        --manifest vision_oracle/evidence/21_dataset_v4/val_424_remapped.json ^
        --adapter D:/university/Resesarch/results/c3_lora_v4_3ep_lr1e4_s42 ^
        --output vision_oracle/evidence/23_exp14_localization/exp14_val_v4_arm3.json
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageDraw, ImageFont

from vision_oracle.local_vision_oracle.hierarchy_text import (
    LayoutElement,
    _iou,
    element_reference,
    parse_elements,
    resolve_element,
)

BASE_MODEL = Path(__file__).resolve().parents[1] / "models" / "Qwen2-VL-2B-Instruct"

TEXT_WIDGET_CLASSES = frozenset({
    "TextView",
    "Button",
    "EditText",
    "CheckedTextView",
    "CheckBox",
    "RadioButton",
    "Switch",
    "ToggleButton",
    "AutoCompleteTextView",
    "AppCompatTextView",
    "AppCompatButton",
    "AppCompatEditText",
    "MaterialButton",
})

IMAGE_WIDGET_CLASSES = frozenset({
    "ImageView",
    "ImageButton",
    "AppCompatImageView",
    "AppCompatImageButton",
    "FloatingActionButton",
    "VideoView",
    "WebView",
})

CONTAINER_CLASSES = frozenset({
    "ViewGroup",
    "LinearLayout",
    "RelativeLayout",
    "FrameLayout",
    "ConstraintLayout",
    "CoordinatorLayout",
    "ScrollView",
    "HorizontalScrollView",
    "ListView",
    "RecyclerView",
    "GridView",
    "DrawerLayout",
    "CardView",
})

# Tokens that strongly indicate a data_binding_null defect in live UIAutomator XML text.
NULL_TEXT_RE = re.compile(
    r"(^|\b)(null|nan|undefined|nil|n/a|\[object\s+object\]|error\s*404)(\b|$)"
    r"|\{\{[^}]+\}\}|\$\{[^}]+\}|%s|%d",
    re.IGNORECASE,
)

SOM_COLORS = [
    (220, 38, 38),   # red
    (37, 99, 235),   # blue
    (22, 163, 74),   # green
    (217, 119, 6),   # amber
    (147, 51, 234),  # purple
    (14, 165, 233),  # cyan
    (234, 88, 12),   # orange
    (219, 39, 119),  # pink
]


@dataclass
class RankedCandidate:
    element: LayoutElement
    score: float
    spatial_score: float
    type_score: float
    iou_with_pred: float
    element_ref: str


@dataclass
class GroundingResult:
    element: Optional[LayoutElement]
    bounds_yxyx_1000: Optional[List[int]]
    element_ref: Optional[str]
    score: float
    method: str
    candidates: List[RankedCandidate] = field(default_factory=list)
    latency_ms: float = 0.0
    raw_som_response: Optional[str] = None


def short_class(class_name: str) -> str:
    return (class_name or "View").split(".")[-1]


def box_area(b: Sequence[float]) -> float:
    return max(0.0, float(b[2]) - float(b[0])) * max(0.0, float(b[3]) - float(b[1]))


def box_intersection(a: Sequence[float], b: Sequence[float]) -> float:
    ya = max(float(a[0]), float(b[0]))
    xa = max(float(a[1]), float(b[1]))
    yb = min(float(a[2]), float(b[2]))
    xb = min(float(a[3]), float(b[3]))
    return max(0.0, yb - ya) * max(0.0, xb - xa)


def box_iou(a: Sequence[float], b: Sequence[float]) -> float:
    inter = box_intersection(a, b)
    union = box_area(a) + box_area(b) - inter
    return inter / union if union > 0.0 else 0.0


def box_center_error_px(
    pred_yxyx_1000: Sequence[float],
    gold_yxyx_1000: Sequence[float],
    width: int = 1080,
    height: int = 1920,
) -> float:
    """Euclidean distance in pixels between predicted and gold box centres."""
    py = ((float(pred_yxyx_1000[0]) + float(pred_yxyx_1000[2])) * 0.5 / 1000.0) * height
    px = ((float(pred_yxyx_1000[1]) + float(pred_yxyx_1000[3])) * 0.5 / 1000.0) * width
    gy = ((float(gold_yxyx_1000[0]) + float(gold_yxyx_1000[2])) * 0.5 / 1000.0) * height
    gx = ((float(gold_yxyx_1000[1]) + float(gold_yxyx_1000[3])) * 0.5 / 1000.0) * width
    return math.hypot(px - gx, py - gy)


def box_area_ratios(
    pred_yxyx_1000: Sequence[float],
    gold_yxyx_1000: Sequence[float],
) -> Tuple[float, float]:
    """Return (signed_ratio = pred/gold, symmetric_ratio = max(pred/gold, gold/pred))."""
    pa = max(1.0, box_area(pred_yxyx_1000))
    ga = max(1.0, box_area(gold_yxyx_1000))
    signed = pa / ga
    sym = max(signed, 1.0 / signed)
    return signed, sym


def _element_key(e: LayoutElement) -> Tuple[Tuple[int, int, int, int], str, str]:
    return (tuple(e.bounds), e.element_id, e.class_name)  # type: ignore[arg-type]


def _is_text_widget(e: LayoutElement) -> bool:
    return bool(e.text) or short_class(e.class_name) in TEXT_WIDGET_CLASSES


def _is_image_widget(e: LayoutElement) -> bool:
    return short_class(e.class_name) in IMAGE_WIDGET_CLASSES


def _is_container(e: LayoutElement) -> bool:
    return short_class(e.class_name) in CONTAINER_CLASSES


def _deduplicate_by_bounds(elements: Sequence[LayoutElement]) -> List[LayoutElement]:
    """Collapse exact-same-bounds wrappers in favour of concrete/named/text widgets."""
    by_bounds: Dict[Tuple[int, int, int, int], LayoutElement] = {}

    def richness(el: LayoutElement) -> Tuple[int, int, int, int]:
        return (
            1 if not _is_container(el) else 0,
            1 if el.element_id else 0,
            1 if el.text else 0,
            1 if el.clickable else 0,
        )

    for el in elements:
        key = (el.bounds[0], el.bounds[1], el.bounds[2], el.bounds[3])
        prev = by_bounds.get(key)
        if prev is None or richness(el) > richness(prev):
            by_bounds[key] = el
    return list(by_bounds.values())


def _region_interior_std(image: Image.Image, bounds_yxyx_1000: Sequence[int]) -> Optional[float]:
    """Grayscale pixel standard deviation inside the inner 80% of a widget's crop."""
    w, h = image.size
    y1 = max(0, min(h - 1, int(round(bounds_yxyx_1000[0] / 1000.0 * h))))
    x1 = max(0, min(w - 1, int(round(bounds_yxyx_1000[1] / 1000.0 * w))))
    y2 = max(y1 + 1, min(h, int(round(bounds_yxyx_1000[2] / 1000.0 * h))))
    x2 = max(x1 + 1, min(w, int(round(bounds_yxyx_1000[3] / 1000.0 * w))))
    bw, bh = x2 - x1, y2 - y1
    if bw < 4 or bh < 4:
        return None
    mx, my = max(1, int(bw * 0.1)), max(1, int(bh * 0.1))
    crop = image.crop((x1 + mx, y1 + my, max(x1 + mx + 1, x2 - mx), max(y1 + my + 1, y2 - my))).convert("L")
    hist = crop.histogram()
    total = sum(hist)
    if total <= 0:
        return None
    mean = sum(i * c for i, c in enumerate(hist)) / total
    var = sum(((i - mean) ** 2) * c for i, c in enumerate(hist)) / total
    return math.sqrt(max(0.0, var))


def _has_sibling_overlap(target: LayoutElement, pool: Sequence[LayoutElement]) -> bool:
    """True when ``target`` partially overlaps another non-containing element."""
    ta = box_area(target.bounds)
    if ta <= 0.0:
        return False
    for other in pool:
        if other is target or other.bounds == target.bounds:
            continue
        oa = box_area(other.bounds)
        if oa <= 0.0:
            continue
        inter = box_intersection(target.bounds, other.bounds)
        if inter <= 0.0:
            continue
        # Exclude pure parent-child containment (>= 90% of smaller box inside larger).
        min_a = min(ta, oa)
        if 0.05 <= inter / min_a < 0.90:
            return True
    return False


def _type_compatibility(
    element: LayoutElement,
    defect_type: Optional[str],
    pool: Sequence[LayoutElement],
    image: Optional[Image.Image] = None,
) -> float:
    """Domain-general UI widget compatibility score in [0, 1] for a predicted defect type."""
    dtype = (defect_type or "").strip().lower()
    bw = max(1, element.bounds[3] - element.bounds[1])
    bh = max(1, element.bounds[2] - element.bounds[0])
    is_text = _is_text_widget(element)
    is_img = _is_image_widget(element)
    is_cont = _is_container(element)

    if dtype == "data_binding_null":
        if element.text and NULL_TEXT_RE.search(element.text):
            return 1.0
        if is_text:
            return 0.80 if element.text else 0.55
        return 0.25 if not is_cont else 0.10

    if dtype == "text_truncation":
        if is_text:
            horiz_bonus = 0.10 if bw >= bh * 1.5 else 0.0
            return min(1.0, (0.80 if element.text else 0.55) + horiz_bonus)
        return 0.20 if not is_cont else 0.10

    if dtype == "missing_component":
        base = 0.70 if is_img else (0.55 if not is_cont else 0.25)
        if image is not None:
            std = _region_interior_std(image, element.bounds)
            if std is not None:
                # Flat/uniform interior patches strongly indicate a missing/blanked widget.
                blankness = max(0.0, min(1.0, (18.0 - std) / 18.0))
                return min(1.0, 0.55 * base + 0.45 * blankness)
        return base

    if dtype == "component_overlap":
        base = 0.65 if not is_cont else 0.30
        if _has_sibling_overlap(element, pool):
            base = min(1.0, base + 0.30)
        return base

    # Unknown or generic defect: mildly prefer concrete named widgets over containers.
    if not is_cont:
        return 0.65 if (element.element_id or element.text) else 0.50
    return 0.25


def snap_nearest_element(
    pred_box_yxyx_1000: Optional[List[int]],
    elements: Sequence[LayoutElement],
    min_iou: float = 0.1,
) -> GroundingResult:
    """Arm B1: baseline nearest-IoU snap using existing ``hierarchy_text.resolve_element``."""
    t0 = time.perf_counter()
    if not pred_box_yxyx_1000 or not elements:
        return GroundingResult(
            element=None,
            bounds_yxyx_1000=list(pred_box_yxyx_1000) if pred_box_yxyx_1000 else None,
            element_ref=None,
            score=0.0,
            method="nearest_iou",
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )
    el, iou = resolve_element(pred_box_yxyx_1000, list(elements), min_iou=min_iou)
    ms = round((time.perf_counter() - t0) * 1000.0, 3)
    if el is None:
        return GroundingResult(
            element=None,
            bounds_yxyx_1000=list(pred_box_yxyx_1000),
            element_ref=None,
            score=0.0,
            method="nearest_iou",
            latency_ms=ms,
        )
    return GroundingResult(
        element=el,
        bounds_yxyx_1000=list(el.bounds),
        element_ref=element_reference(el),
        score=round(iou, 4),
        method="nearest_iou",
        latency_ms=ms,
    )


def rank_elements(
    pred_type: Optional[str],
    pred_box_yxyx_1000: Optional[List[int]],
    elements: Sequence[LayoutElement],
    image: Optional[Image.Image] = None,
    max_candidates: int = 8,
) -> List[RankedCandidate]:
    """Rank layout elements by spatial affinity to VLM box + defect-type compatibility."""
    if not elements:
        return []
    deduped = _deduplicate_by_bounds(elements)
    non_fullscreen = [e for e in deduped if box_area(e.bounds) < 850_000]
    pool = non_fullscreen if non_fullscreen else deduped

    ranked: List[RankedCandidate] = []
    for el in pool:
        t_score = _type_compatibility(el, pred_type, pool, image=image)
        if pred_box_yxyx_1000 and len(pred_box_yxyx_1000) == 4:
            iou = _iou(pred_box_yxyx_1000, el.bounds)
            inter = box_intersection(pred_box_yxyx_1000, el.bounds)
            min_a = max(1.0, min(box_area(pred_box_yxyx_1000), box_area(el.bounds)))
            contain = inter / min_a
            py = (pred_box_yxyx_1000[0] + pred_box_yxyx_1000[2]) * 0.5
            px = (pred_box_yxyx_1000[1] + pred_box_yxyx_1000[3]) * 0.5
            ey = (el.bounds[0] + el.bounds[2]) * 0.5
            ex = (el.bounds[1] + el.bounds[3]) * 0.5
            dist = math.hypot(px - ex, py - ey)
            center_prox = math.exp(-dist / 180.0)
            s_score = 0.50 * iou + 0.25 * contain + 0.25 * center_prox
            total = 0.72 * s_score + 0.28 * t_score
        else:
            iou = 0.0
            s_score = 0.0
            total = t_score

        ranked.append(
            RankedCandidate(
                element=el,
                score=round(total, 5),
                spatial_score=round(s_score, 5),
                type_score=round(t_score, 5),
                iou_with_pred=round(iou, 5),
                element_ref=element_reference(el),
            )
        )

    ranked.sort(key=lambda c: (c.score, c.iou_with_pred, 1 if c.element.element_id else 0), reverse=True)
    return ranked[:max_candidates]


def ground_defect_to_element(
    pred_type: Optional[str],
    pred_box_yxyx_1000: Optional[List[int]],
    elements: Sequence[LayoutElement],
    image: Optional[Image.Image] = None,
    min_spatial_score: float = 0.12,
    max_candidates: int = 8,
) -> GroundingResult:
    """Arm B2: type-aware + visual-cue hierarchy grounding (0 MB extra VRAM, < 5 ms CPU)."""
    t0 = time.perf_counter()
    ranked = rank_elements(
        pred_type=pred_type,
        pred_box_yxyx_1000=pred_box_yxyx_1000,
        elements=elements,
        image=image,
        max_candidates=max_candidates,
    )
    ms = round((time.perf_counter() - t0) * 1000.0, 3)
    if not ranked:
        return GroundingResult(
            element=None,
            bounds_yxyx_1000=list(pred_box_yxyx_1000) if pred_box_yxyx_1000 else None,
            element_ref=None,
            score=0.0,
            method="type_aware_grounder",
            candidates=[],
            latency_ms=ms,
        )
    best = ranked[0]
    if pred_box_yxyx_1000 and best.spatial_score < min_spatial_score:
        # Predicted region is far from every known layout element; keep raw box.
        return GroundingResult(
            element=None,
            bounds_yxyx_1000=list(pred_box_yxyx_1000),
            element_ref=None,
            score=best.score,
            method="type_aware_grounder_fallback",
            candidates=ranked,
            latency_ms=ms,
        )
    return GroundingResult(
        element=best.element,
        bounds_yxyx_1000=list(best.element.bounds),
        element_ref=best.element_ref,
        score=best.score,
        method="type_aware_grounder",
        candidates=ranked,
        latency_ms=ms,
    )


def render_som_image(
    image: Image.Image,
    candidates: Sequence[RankedCandidate],
) -> Image.Image:
    """Draw numbered Set-of-Marks boxes [1..K] onto a copy of ``image``."""
    canvas = image.convert("RGB").copy()
    draw = ImageDraw.Draw(canvas)
    w, h = canvas.size
    stroke = max(2, min(w, h) // 180)
    font = ImageFont.load_default()

    for idx, cand in enumerate(candidates, start=1):
        color = SOM_COLORS[(idx - 1) % len(SOM_COLORS)]
        y1 = max(0, min(h - 1, int(round(cand.element.bounds[0] / 1000.0 * h))))
        x1 = max(0, min(w - 1, int(round(cand.element.bounds[1] / 1000.0 * w))))
        y2 = max(y1 + 1, min(h - 1, int(round(cand.element.bounds[2] / 1000.0 * h))))
        x2 = max(x1 + 1, min(w - 1, int(round(cand.element.bounds[3] / 1000.0 * w))))
        draw.rectangle([x1, y1, x2, y2], outline=color, width=stroke)

        label = str(idx)
        badge_w = 14 + 7 * len(label)
        badge_h = 16
        bx1 = max(0, min(w - badge_w, x1))
        by1 = max(0, y1 - badge_h if y1 >= badge_h else y1)
        draw.rectangle([bx1, by1, bx1 + badge_w, by1 + badge_h], fill=color)
        draw.text((bx1 + 4, by1 + 2), label, fill=(255, 255, 255), font=font)
    return canvas


def build_som_prompt(defect_type: str, candidates: Sequence[RankedCandidate]) -> str:
    """Compact prompt asking the VLM to choose the single defective box index [1..K]."""
    lines = []
    for idx, cand in enumerate(candidates, start=1):
        el = cand.element
        desc = short_class(el.class_name)
        if el.element_id:
            desc += "#" + el.element_id.split("/")[-1]
        if el.text:
            txt = " ".join(el.text.split()).replace('"', "'")
            if len(txt) > 28:
                txt = txt[:25] + "..."
            desc += f' "{txt}"'
        lines.append(f"[{idx}] {desc}")
    menu = "\n".join(lines)
    return (
        f"This Android screenshot contains a '{defect_type}' visual UI defect.\n"
        f"Candidate UI elements are marked with numbered boxes:\n{menu}\n\n"
        f"Which numbered box (1 to {len(candidates)}) contains the defect? "
        f"Reply with ONLY the single integer number."
    )


def parse_som_index(raw: str, num_candidates: int) -> Optional[int]:
    """Parse a 1-based candidate index from a short Set-of-Marks model response."""
    if not raw or num_candidates <= 0:
        return None
    for match in re.finditer(r"\b(\d{1,2})\b", raw):
        val = int(match.group(1))
        if 1 <= val <= num_candidates:
            return val
    return None


def select_element_som(
    backend: Any,
    image: Image.Image,
    pred_type: str,
    candidates: Sequence[RankedCandidate],
    max_pixels: int = 262_144,
    max_new_tokens: int = 6,
) -> GroundingResult:
    """Arm B3: Set-of-Marks VLM element selection using the already-loaded 4-bit model.

    Temporarily disables the LoRA adapter (if PEFT) so Qwen2-VL-2B's base instruction
    following selects a single candidate index [1..K] with zero extra GPU VRAM.
    """
    from vision_oracle.local_vision_oracle.engine import resize_to_max_pixels

    t0 = time.perf_counter()
    if not candidates:
        return GroundingResult(
            element=None,
            bounds_yxyx_1000=None,
            element_ref=None,
            score=0.0,
            method="som_vlm",
            candidates=[],
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )
    if len(candidates) == 1:
        only = candidates[0]
        return GroundingResult(
            element=only.element,
            bounds_yxyx_1000=list(only.element.bounds),
            element_ref=only.element_ref,
            score=only.score,
            method="som_vlm_singleton",
            candidates=list(candidates),
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )

    som_img = render_som_image(image, candidates)
    som_img = resize_to_max_pixels(som_img, max_pixels)
    prompt = build_som_prompt(pred_type or "visual", candidates)
    messages = [
        {
            "role": "user",
            "content": [
                {"type": "image"},
                {"type": "text", "text": prompt},
            ],
        }
    ]
    text_prompt = backend.processor.apply_chat_template(
        messages, tokenize=False, add_generation_prompt=True
    )
    disable_ctx = (
        backend.model.disable_adapter()
        if hasattr(backend.model, "disable_adapter")
        else contextlib.nullcontext()
    )
    with disable_ctx:
        raw = backend._decode(text_prompt, som_img, max_new_tokens=max_new_tokens, temperature=0.0)

    picked = parse_som_index(raw, len(candidates))
    ms = round((time.perf_counter() - t0) * 1000.0, 3)
    if picked is None:
        # Graceful fallback to rank #1 candidate if model did not emit a valid index.
        best = candidates[0]
        return GroundingResult(
            element=best.element,
            bounds_yxyx_1000=list(best.element.bounds),
            element_ref=best.element_ref,
            score=best.score,
            method="som_vlm_fallback",
            candidates=list(candidates),
            latency_ms=ms,
            raw_som_response=raw,
        )

    chosen = candidates[picked - 1]
    return GroundingResult(
        element=chosen.element,
        bounds_yxyx_1000=list(chosen.element.bounds),
        element_ref=chosen.element_ref,
        score=chosen.score,
        method="som_vlm",
        candidates=list(candidates),
        latency_ms=ms,
        raw_som_response=raw,
    )


def match_gold_element(
    gold_box_yxyx_1000: Sequence[int],
    affected_element_id: Optional[str],
    elements: Sequence[LayoutElement],
) -> Tuple[Optional[LayoutElement], bool]:
    """Identify the ground-truth layout node in ``elements``.

    Returns ``(gold_element, has_exact_resource_id_in_elements)``.
    """
    if not elements:
        return None, False
    deduped = _deduplicate_by_bounds(elements)
    aid = (affected_element_id or "").strip()
    if aid and (":id/" in aid or "/" in aid):
        id_matches = [e for e in deduped if e.element_id == aid]
        if id_matches:
            best = max(id_matches, key=lambda e: box_iou(gold_box_yxyx_1000, e.bounds))
            return best, True
    non_fs = [e for e in deduped if box_area(e.bounds) < 850_000]
    pool = non_fs if non_fs else deduped
    best = max(pool, key=lambda e: box_iou(gold_box_yxyx_1000, e.bounds))
    if box_iou(gold_box_yxyx_1000, best.bounds) >= 0.30:
        return best, False
    return None, False


def is_element_hit(
    pred_element: Optional[LayoutElement],
    gold_element: Optional[LayoutElement],
    affected_element_id: Optional[str],
    has_exact_id: bool,
) -> Tuple[Optional[bool], Optional[bool]]:
    """Return ``(hit_strict_id, hit_gold_node)``.

    ``hit_strict_id`` is ``None`` when the ground-truth resource-id is not present in
    ``parse_elements(hierarchy)`` (e.g. obfuscated Rico class name or ``visible-to-user: False``).
    ``hit_gold_node`` is ``None`` when no visible parsed node matches the gold box at IoU >= 0.30.
    """
    hit_id: Optional[bool] = None
    if has_exact_id and affected_element_id:
        hit_id = bool(pred_element is not None and pred_element.element_id == affected_element_id)

    hit_node: Optional[bool] = None
    if gold_element is not None:
        hit_node = bool(
            pred_element is not None
            and (
                _element_key(pred_element) == _element_key(gold_element)
                or (pred_element.bounds == gold_element.bounds)
            )
        )
    return hit_id, hit_node


def wilson_ci(successes: int, total: int, z: float = 1.959963984540054) -> List[float]:
    if total <= 0:
        return [0.0, 0.0]
    p = successes / total
    denom = 1.0 + (z * z) / total
    center = (p + (z * z) / (2.0 * total)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * total)) / total)) / denom
    return [round(max(0.0, center - half), 4), round(min(1.0, center + half), 4)]


def exact_mcnemar_p(b: int, c: int) -> float:
    """Two-sided exact binomial McNemar p-value for discordant pairs (b, c)."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    # Sum_{i=0..k} C(n, i) * 0.5^n, doubled and clamped to 1.0.
    tail = sum(math.comb(n, i) for i in range(k + 1)) * (0.5 ** n)
    return min(1.0, 2.0 * tail)


def compute_ap_ar_at_iou(
    items: Sequence[Dict[str, Any]],
    iou_threshold: float = 0.5,
    require_class_match: bool = False,
) -> Dict[str, float]:
    """Single-box-per-image AP and AR at ``iou_threshold`` (VOC/COCO all-point AP).

    Each item must provide: ``score`` (float), ``iou`` (Optional[float]),
    ``has_pred`` (bool), and (if ``require_class_match``) ``type_match`` (bool).
    Every item represents one ground-truth defect screen (1 GT box per screen).
    """
    n_gt = len(items)
    if n_gt == 0:
        return {"ap": 0.0, "ar": 0.0, "tp": 0, "fp": 0, "n_gt": 0}

    preds = [it for it in items if it.get("has_pred")]
    preds.sort(key=lambda x: float(x.get("score") or 0.0), reverse=True)

    tps: List[int] = []
    fps: List[int] = []
    for it in preds:
        iou = it.get("iou")
        ok = iou is not None and float(iou) >= iou_threshold
        if require_class_match:
            ok = ok and bool(it.get("type_match"))
        tps.append(1 if ok else 0)
        fps.append(0 if ok else 1)

    cum_tp = 0
    cum_fp = 0
    precisions: List[float] = []
    recalls: List[float] = []
    for t, f in zip(tps, fps):
        cum_tp += t
        cum_fp += f
        precisions.append(cum_tp / (cum_tp + cum_fp))
        recalls.append(cum_tp / n_gt)

    if not recalls:
        return {"ap": 0.0, "ar": 0.0, "tp": 0, "fp": 0, "n_gt": n_gt}

    # Standard VOC 2010+ / COCO all-point precision envelope integration.
    mrec = [0.0] + recalls + [1.0]
    mpre = [0.0] + precisions + [0.0]
    for i in range(len(mpre) - 2, -1, -1):
        mpre[i] = max(mpre[i], mpre[i + 1])

    ap = 0.0
    for i in range(1, len(mrec)):
        if mrec[i] != mrec[i - 1]:
            ap += (mrec[i] - mrec[i - 1]) * mpre[i]

    return {
        "ap": round(ap, 4),
        "ar": round(cum_tp / n_gt, 4),
        "tp": cum_tp,
        "fp": cum_fp,
        "n_gt": n_gt,
    }


def _percentile(values: Sequence[float], pct: float) -> Optional[float]:
    if not values:
        return None
    s = sorted(values)
    idx = min(len(s) - 1, max(0, int(round((pct / 100.0) * (len(s) - 1)))))
    return round(float(s[idx]), 2)


def summarize_arm(
    records: Sequence[Dict[str, Any]],
    arm_key: str,
    canonical_size: Tuple[int, int] = (1080, 1920),
) -> Dict[str, Any]:
    """Summarize all 4 EXP-14 metrics + latency for one arm over ``records``."""
    n = len(records)
    if n == 0:
        return {"n": 0}

    ious: List[float] = []
    center_errs_canon: List[float] = []
    center_errs_native: List[float] = []
    area_signed: List[float] = []
    area_sym: List[float] = []
    latencies: List[float] = []
    ap_items: List[Dict[str, Any]] = []

    iou_ge_05 = 0
    iou_ge_025 = 0
    type_hits = 0
    id_eval = 0
    id_hits = 0
    node_eval = 0
    node_hits = 0
    per_type: Dict[str, Dict[str, Any]] = {}

    for rec in records:
        arm = rec["arms"][arm_key]
        gold_box = rec["gold_box"]
        pred_box = arm.get("box")
        gold_type = rec["gold_type"]
        pred_type = rec.get("pred_type")
        type_match = pred_type == gold_type
        if type_match:
            type_hits += 1

        iou = box_iou(pred_box, gold_box) if (pred_box and gold_box) else 0.0
        ious.append(iou)
        if iou >= 0.5:
            iou_ge_05 += 1
        if iou >= 0.25:
            iou_ge_025 += 1

        if pred_box and gold_box:
            center_errs_canon.append(
                box_center_error_px(pred_box, gold_box, canonical_size[0], canonical_size[1])
            )
            w, h = rec.get("image_size", canonical_size)
            center_errs_native.append(box_center_error_px(pred_box, gold_box, w, h))
            signed, sym = box_area_ratios(pred_box, gold_box)
            area_signed.append(signed)
            area_sym.append(sym)

        if arm.get("latency_ms") is not None:
            latencies.append(float(arm["latency_ms"]))

        hit_id = arm.get("hit_strict_id")
        if hit_id is not None:
            id_eval += 1
            if hit_id:
                id_hits += 1

        hit_node = arm.get("hit_gold_node")
        if hit_node is not None:
            node_eval += 1
            if hit_node:
                node_hits += 1

        ap_items.append({
            "score": rec.get("p_defect", 1.0),
            "iou": iou if pred_box else None,
            "has_pred": pred_box is not None,
            "type_match": type_match,
        })

        bucket = per_type.setdefault(
            gold_type,
            {"n": 0, "ious": [], "iou_ge_05": 0, "type_hits": 0, "node_eval": 0, "node_hits": 0},
        )
        bucket["n"] += 1
        bucket["ious"].append(iou)
        if iou >= 0.5:
            bucket["iou_ge_05"] += 1
        if type_match:
            bucket["type_hits"] += 1
        if hit_node is not None:
            bucket["node_eval"] += 1
            if hit_node:
                bucket["node_hits"] += 1

    per_type_summary = {}
    for cls, b in sorted(per_type.items()):
        per_type_summary[cls] = {
            "n": b["n"],
            "mean_iou": round(sum(b["ious"]) / b["n"], 4),
            "iou_ge_0_5": b["iou_ge_05"],
            "iou_ge_0_5_rate": round(b["iou_ge_05"] / b["n"], 4),
            "type_accuracy": round(b["type_hits"] / b["n"], 4),
            "element_hit_gold_node_rate": (
                round(b["node_hits"] / b["node_eval"], 4) if b["node_eval"] else None
            ),
        }

    ap_agnostic = compute_ap_ar_at_iou(ap_items, iou_threshold=0.5, require_class_match=False)
    ap_aware = compute_ap_ar_at_iou(ap_items, iou_threshold=0.5, require_class_match=True)

    return {
        "n": n,
        "type_accuracy": round(type_hits / n, 4),
        "mean_iou": round(sum(ious) / n, 4),
        "median_iou": round(sorted(ious)[n // 2], 4),
        "iou_ge_0_5": iou_ge_05,
        "iou_ge_0_5_rate": round(iou_ge_05 / n, 4),
        "iou_ge_0_5_95ci": wilson_ci(iou_ge_05, n),
        "iou_ge_0_25": iou_ge_025,
        "iou_ge_0_25_rate": round(iou_ge_025 / n, 4),
        "ap_ar_0_5_class_agnostic": ap_agnostic,
        "ap_ar_0_5_class_aware": ap_aware,
        "center_error_px_1080x1920": {
            "mean": round(sum(center_errs_canon) / len(center_errs_canon), 1) if center_errs_canon else None,
            "median": _percentile(center_errs_canon, 50),
            "p95": _percentile(center_errs_canon, 95),
        },
        "center_error_px_native": {
            "mean": round(sum(center_errs_native) / len(center_errs_native), 1) if center_errs_native else None,
            "median": _percentile(center_errs_native, 50),
        },
        "area_ratio_symmetric": {
            "mean": round(sum(area_sym) / len(area_sym), 2) if area_sym else None,
            "median": _percentile(area_sym, 50),
        },
        "area_ratio_pred_over_gt": {
            "mean": round(sum(area_signed) / len(area_signed), 2) if area_signed else None,
            "median": _percentile(area_signed, 50),
        },
        "element_hit_gold_node": {
            "hits": node_hits,
            "evaluated": node_eval,
            "rate": round(node_hits / node_eval, 4) if node_eval else None,
            "95ci": wilson_ci(node_hits, node_eval) if node_eval else [],
        },
        "element_hit_strict_id": {
            "hits": id_hits,
            "evaluated": id_eval,
            "rate": round(id_hits / id_eval, 4) if id_eval else None,
            "95ci": wilson_ci(id_hits, id_eval) if id_eval else [],
        },
        "grounding_latency_ms": {
            "mean": round(sum(latencies) / len(latencies), 2) if latencies else None,
            "p50": _percentile(latencies, 50),
            "p95": _percentile(latencies, 95),
        },
        "per_type": per_type_summary,
    }


def _paired_comparison(
    records: Sequence[Dict[str, Any]],
    arm_a: str,
    arm_b: str,
    metric: str,
) -> Dict[str, Any]:
    """Paired exact McNemar test between two arms on ``iou_ge_0_5`` or ``hit_gold_node``."""
    b_wins = 0
    a_wins = 0
    both_yes = 0
    both_no = 0
    for rec in records:
        if metric == "iou_ge_0_5":
            pa = rec["arms"][arm_a].get("box")
            pb = rec["arms"][arm_b].get("box")
            va = bool(pa and box_iou(pa, rec["gold_box"]) >= 0.5)
            vb = bool(pb and box_iou(pb, rec["gold_box"]) >= 0.5)
        elif metric == "hit_gold_node":
            va_raw = rec["arms"][arm_a].get("hit_gold_node")
            vb_raw = rec["arms"][arm_b].get("hit_gold_node")
            if va_raw is None or vb_raw is None:
                continue
            va, vb = bool(va_raw), bool(vb_raw)
        else:
            raise ValueError(f"Unsupported metric: {metric}")

        if va and vb:
            both_yes += 1
        elif (not va) and vb:
            b_wins += 1
        elif va and (not vb):
            a_wins += 1
        else:
            both_no += 1

    return {
        "arm_a": arm_a,
        "arm_b": arm_b,
        "metric": metric,
        "b_only_wins": b_wins,
        "a_only_wins": a_wins,
        "both_yes": both_yes,
        "both_no": both_no,
        "exact_mcnemar_p": round(exact_mcnemar_p(b_wins, a_wins), 6),
    }


def _force_localize_with_backend(
    backend: Any,
    image: Image.Image,
    max_new_tokens: int = 80,
) -> Tuple[float, Optional[str], Optional[List[int]], str, float, float]:
    """Run one verdict forward pass + forced defect localization tail on ``backend``.

    Returns ``(p_defect, pred_type, pred_box, raw_json, verdict_ms, localize_ms)``.
    Forcing the ``"has_defect": true,`` prefix measures localization quality on every
    defect screen independently of binary threshold, while ``p_defect`` lets us also
    compute exact threshold-gated end-to-end metrics at any operating point.
    """
    from vision_oracle.local_vision_oracle.engine import (
        BOX_FIELD,
        VERDICT_PREFIX,
        contract_messages,
        resize_to_max_pixels,
    )

    contract = backend.inference_contract
    img_eval = resize_to_max_pixels(image, contract["image_max_pixels"])
    messages = contract_messages(contract, hierarchy_text=None)
    text_prompt = backend.processor.apply_chat_template(
        messages, tokenize=False, add_generation_prompt=True
    )

    t0 = time.perf_counter()
    p_defect = backend._defect_probability_from_prompt(text_prompt, img_eval)
    verdict_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    prefix = VERDICT_PREFIX + " true,"
    t1 = time.perf_counter()
    tail = backend._decode(
        text_prompt + prefix,
        img_eval,
        max_new_tokens=max_new_tokens,
        temperature=0.0,
        stop_after_box=True,
    )
    loc_ms = round((time.perf_counter() - t1) * 1000.0, 2)

    raw = prefix + tail
    match = BOX_FIELD.search(raw)
    if match:
        raw = raw[: match.end()] + "}"

    pred_type = None
    pred_box = None
    try:
        obj = json.loads(raw[raw.index("{") : raw.rindex("}") + 1])
        if isinstance(obj, dict):
            dt = obj.get("defect_type")
            if isinstance(dt, str):
                pred_type = dt.strip().lower()
            box = obj.get("bounding_box")
            if (
                isinstance(box, list)
                and len(box) == 4
                and all(isinstance(v, (int, float)) for v in box)
                and box[0] < box[2]
                and box[1] < box[3]
            ):
                pred_box = [int(round(v)) for v in box]
    except (ValueError, json.JSONDecodeError):
        pass

    return p_defect, pred_type, pred_box, raw, verdict_ms, loc_ms


def _load_meta_for_image(image_path: str) -> Optional[Dict[str, Any]]:
    p = Path(image_path)
    meta_path = p.with_suffix(".meta.json")
    if meta_path.exists():
        return json.loads(meta_path.read_text(encoding="utf-8"))
    return None


def run_exp14_benchmark(
    manifest: str,
    adapter: str,
    output: str,
    limit: Optional[int] = None,
    run_som: bool = True,
    som_k: int = 8,
    thresholds: Sequence[float] = (0.18713, 0.50, 0.70),
) -> Dict[str, Any]:
    """Run the full EXP-14 localization benchmark on validation defects."""
    import torch
    from vision_oracle.local_vision_oracle.engine import TransformersInferenceBackend

    rows = json.loads(Path(manifest).read_text(encoding="utf-8"))
    defect_rows = [r for r in rows if json.loads(r["messages"][-1]["content"]).get("has_defect")]
    if limit:
        defect_rows = defect_rows[:limit]

    out = Path(output)
    out.parent.mkdir(parents=True, exist_ok=True)

    backend = TransformersInferenceBackend(
        model_name_or_path=str(BASE_MODEL),
        adapter_dir=adapter,
        quantization_bit=4,
        device="cuda",
    )
    t_load = time.perf_counter()
    backend._load_model()
    load_s = round(time.perf_counter() - t_load, 2)

    torch.cuda.reset_peak_memory_stats()
    records: List[Dict[str, Any]] = []

    for idx, row in enumerate(defect_rows, start=1):
        gold = json.loads(row["messages"][-1]["content"])
        image_path = row["images"][0]
        gold_type = str(gold["defect_type"]).strip().lower()
        gold_box = [int(round(v)) for v in gold["bounding_box"]]

        with Image.open(image_path) as src:
            image = src.convert("RGB")
        img_size = list(image.size)

        p_defect, pred_type, pred_box, raw_vlm, verdict_ms, loc_ms = _force_localize_with_backend(
            backend, image
        )

        meta = _load_meta_for_image(image_path)
        has_hierarchy = False
        elements: List[LayoutElement] = []
        affected_id: Optional[str] = None
        if meta and meta.get("source_hierarchy") and Path(meta["source_hierarchy"]).exists():
            elements = parse_elements(Path(meta["source_hierarchy"]))
            has_hierarchy = len(elements) > 0
            affected_id = meta.get("affected_element_id")

        gold_el, has_exact_id = (
            match_gold_element(gold_box, affected_id, elements) if has_hierarchy else (None, False)
        )

        # Arm A: raw VLM predicted coordinates
        arm_a_el = None
        arm_a_hit_id, arm_a_hit_node = (None, None)
        if has_hierarchy and pred_box:
            # For Arm A, raw VLM has no element_ref; record raw IoU only.
            arm_a_hit_id = False if has_exact_id else None
            arm_a_hit_node = False if gold_el is not None else None

        arms: Dict[str, Dict[str, Any]] = {
            "arm_a_raw_vlm": {
                "box": pred_box,
                "element_ref": None,
                "iou": round(box_iou(pred_box, gold_box), 4) if pred_box else 0.0,
                "hit_strict_id": arm_a_hit_id,
                "hit_gold_node": arm_a_hit_node,
                "latency_ms": 0.0,
            }
        }

        if has_hierarchy:
            # Arm B1: baseline nearest-IoU snap (existing resolve_element)
            b1 = snap_nearest_element(pred_box, elements)
            b1_hit_id, b1_hit_node = is_element_hit(b1.element, gold_el, affected_id, has_exact_id)
            arms["arm_b1_nearest_snap"] = {
                "box": b1.bounds_yxyx_1000,
                "element_ref": b1.element_ref,
                "iou": round(box_iou(b1.bounds_yxyx_1000, gold_box), 4) if b1.bounds_yxyx_1000 else 0.0,
                "hit_strict_id": b1_hit_id,
                "hit_gold_node": b1_hit_node,
                "latency_ms": b1.latency_ms,
            }

            # Arm B2: type-aware + visual-cue hierarchy grounder
            b2 = ground_defect_to_element(
                pred_type=pred_type,
                pred_box_yxyx_1000=pred_box,
                elements=elements,
                image=image,
                max_candidates=som_k,
            )
            b2_hit_id, b2_hit_node = is_element_hit(b2.element, gold_el, affected_id, has_exact_id)
            arms["arm_b2_type_aware"] = {
                "box": b2.bounds_yxyx_1000,
                "element_ref": b2.element_ref,
                "iou": round(box_iou(b2.bounds_yxyx_1000, gold_box), 4) if b2.bounds_yxyx_1000 else 0.0,
                "hit_strict_id": b2_hit_id,
                "hit_gold_node": b2_hit_node,
                "latency_ms": b2.latency_ms,
                "top_k_contains_gold_node": (
                    any(
                        c.element.bounds == gold_el.bounds
                        for c in b2.candidates
                    )
                    if gold_el is not None
                    else None
                ),
            }

            # Arm B3: Set-of-Marks VLM element selection over top-K candidates
            if run_som:
                b3 = select_element_som(
                    backend=backend,
                    image=image,
                    pred_type=pred_type or gold_type,
                    candidates=b2.candidates,
                    max_pixels=backend.inference_contract["image_max_pixels"],
                )
                b3_hit_id, b3_hit_node = is_element_hit(b3.element, gold_el, affected_id, has_exact_id)
                arms["arm_b3_som_vlm"] = {
                    "box": b3.bounds_yxyx_1000,
                    "element_ref": b3.element_ref,
                    "iou": round(box_iou(b3.bounds_yxyx_1000, gold_box), 4) if b3.bounds_yxyx_1000 else 0.0,
                    "hit_strict_id": b3_hit_id,
                    "hit_gold_node": b3_hit_node,
                    "latency_ms": b3.latency_ms,
                    "raw_som_response": b3.raw_som_response,
                    "method": b3.method,
                }

        records.append({
            "image": image_path,
            "source": "rico_with_layout" if has_hierarchy else "owleye_no_layout",
            "has_hierarchy": has_hierarchy,
            "image_size": img_size,
            "gold_type": gold_type,
            "gold_box": gold_box,
            "affected_element_id": affected_id,
            "gold_element_found": gold_el is not None,
            "gold_element_bounds": list(gold_el.bounds) if gold_el else None,
            "has_exact_id_in_hierarchy": has_exact_id,
            "p_defect": round(p_defect, 5),
            "pred_type": pred_type,
            "raw_vlm": raw_vlm,
            "verdict_ms": verdict_ms,
            "vlm_localize_ms": loc_ms,
            "arms": arms,
        })

        # Checkpoint every 10 screens and at the end.
        if idx % 10 == 0 or idx == len(defect_rows):
            payload = _build_report(
                records=records,
                manifest=manifest,
                adapter=adapter,
                load_s=load_s,
                peak_vram_bytes=torch.cuda.max_memory_allocated(),
                gpu_name=torch.cuda.get_device_name(0),
                contract=backend.inference_contract,
                run_som=run_som,
                som_k=som_k,
                thresholds=thresholds,
            )
            tmp = out.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, indent=1), encoding="utf-8")
            tmp.replace(out)

        b2_iou = arms.get("arm_b2_type_aware", {}).get("iou")
        b3_iou = arms.get("arm_b3_som_vlm", {}).get("iou")
        print(
            f"{idx}/{len(defect_rows)} [{'XML' if has_hierarchy else 'IMG'}] "
            f"gold={gold_type} pred={pred_type} p={p_defect:.3f} "
            f"A_iou={arms['arm_a_raw_vlm']['iou']:.2f}"
            + (f" B1={arms['arm_b1_nearest_snap']['iou']:.2f} B2={b2_iou:.2f}" if has_hierarchy else "")
            + (f" B3={b3_iou:.2f}" if (has_hierarchy and run_som) else "")
            + f" ({verdict_ms:.0f}+{loc_ms:.0f}ms)",
            flush=True,
        )

    return _build_report(
        records=records,
        manifest=manifest,
        adapter=adapter,
        load_s=load_s,
        peak_vram_bytes=torch.cuda.max_memory_allocated(),
        gpu_name=torch.cuda.get_device_name(0),
        contract=backend.inference_contract,
        run_som=run_som,
        som_k=som_k,
        thresholds=thresholds,
    )


def _build_report(
    records: Sequence[Dict[str, Any]],
    manifest: str,
    adapter: str,
    load_s: float,
    peak_vram_bytes: int,
    gpu_name: str,
    contract: Dict[str, Any],
    run_som: bool,
    som_k: int,
    thresholds: Sequence[float],
) -> Dict[str, Any]:
    with_hier = [r for r in records if r["has_hierarchy"]]
    no_hier = [r for r in records if not r["has_hierarchy"]]

    verdict_ms = [r["verdict_ms"] for r in records]
    loc_ms = [r["vlm_localize_ms"] for r in records]
    total_vlm_ms = [r["verdict_ms"] + r["vlm_localize_ms"] for r in records]

    # End-to-end threshold-gated summaries on all defects (counts FN screens as IoU=0).
    e2e_thresholds: Dict[str, Any] = {}
    for th in thresholds:
        detected_all = [r for r in records if r["p_defect"] >= th]
        detected_xml = [r for r in with_hier if r["p_defect"] >= th]
        e2e_thresholds[f"at_{th:.3f}"] = {
            "threshold": th,
            "all_defects_recall": round(len(detected_all) / len(records), 4) if records else 0.0,
            "all_defects_arm_a_iou_ge_0_5": round(
                sum(r["arms"]["arm_a_raw_vlm"]["iou"] >= 0.5 for r in detected_all) / len(records), 4
            ) if records else 0.0,
            "with_layout_recall": round(len(detected_xml) / len(with_hier), 4) if with_hier else 0.0,
            "with_layout_arm_b2_iou_ge_0_5": round(
                sum(r["arms"]["arm_b2_type_aware"]["iou"] >= 0.5 for r in detected_xml) / len(with_hier), 4
            ) if with_hier else 0.0,
            "with_layout_arm_b2_element_hit": round(
                sum(bool(r["arms"]["arm_b2_type_aware"].get("hit_gold_node")) for r in detected_xml)
                / max(1, sum(r["gold_element_found"] for r in with_hier)),
                4,
            ) if with_hier else 0.0,
        }

    with_layout_arms = {
        "arm_a_raw_vlm": summarize_arm(with_hier, "arm_a_raw_vlm"),
        "arm_b1_nearest_snap": summarize_arm(with_hier, "arm_b1_nearest_snap"),
        "arm_b2_type_aware": summarize_arm(with_hier, "arm_b2_type_aware"),
    }
    if run_som and with_hier:
        with_layout_arms["arm_b3_som_vlm"] = summarize_arm(with_hier, "arm_b3_som_vlm")

    topk_eval = [r for r in with_hier if r["arms"]["arm_b2_type_aware"].get("top_k_contains_gold_node") is not None]
    topk_hits = sum(bool(r["arms"]["arm_b2_type_aware"]["top_k_contains_gold_node"]) for r in topk_eval)

    mcnemar = []
    if with_hier:
        mcnemar.append(_paired_comparison(with_hier, "arm_a_raw_vlm", "arm_b1_nearest_snap", "iou_ge_0_5"))
        mcnemar.append(_paired_comparison(with_hier, "arm_a_raw_vlm", "arm_b2_type_aware", "iou_ge_0_5"))
        mcnemar.append(_paired_comparison(with_hier, "arm_b1_nearest_snap", "arm_b2_type_aware", "iou_ge_0_5"))
        mcnemar.append(_paired_comparison(with_hier, "arm_b1_nearest_snap", "arm_b2_type_aware", "hit_gold_node"))
        if run_som:
            mcnemar.append(_paired_comparison(with_hier, "arm_a_raw_vlm", "arm_b3_som_vlm", "iou_ge_0_5"))
            mcnemar.append(_paired_comparison(with_hier, "arm_b2_type_aware", "arm_b3_som_vlm", "iou_ge_0_5"))
            mcnemar.append(_paired_comparison(with_hier, "arm_b2_type_aware", "arm_b3_som_vlm", "hit_gold_node"))

    return {
        "meta": {
            "experiment": "EXP-14",
            "manifest": str(manifest),
            "adapter": str(adapter),
            "gpu": gpu_name,
            "load_seconds": load_s,
            "peak_vram_bytes": peak_vram_bytes,
            "peak_vram_mb": round(peak_vram_bytes / (1024 * 1024), 1),
            "under_4gb_budget": peak_vram_bytes < 4 * 1024 * 1024 * 1024,
            "som_enabled": run_som,
            "som_k": som_k,
            "contract": contract,
            "n_total_defects": len(records),
            "n_with_layout": len(with_hier),
            "n_no_layout": len(no_hier),
        },
        "vlm_latency_ms": {
            "verdict_p50": _percentile(verdict_ms, 50),
            "verdict_p95": _percentile(verdict_ms, 95),
            "localize_p50": _percentile(loc_ms, 50),
            "localize_p95": _percentile(loc_ms, 95),
            "total_vlm_p50": _percentile(total_vlm_ms, 50),
            "total_vlm_p95": _percentile(total_vlm_ms, 95),
            "total_vlm_mean": round(sum(total_vlm_ms) / len(total_vlm_ms), 2) if total_vlm_ms else None,
        },
        "all_defects_arm_a": summarize_arm(records, "arm_a_raw_vlm"),
        "no_layout_owleye_arm_a": summarize_arm(no_hier, "arm_a_raw_vlm") if no_hier else {},
        "with_layout_rico": {
            "shortlist_top_k_recall_gold_node": {
                "k": som_k,
                "hits": topk_hits,
                "evaluated": len(topk_eval),
                "rate": round(topk_hits / len(topk_eval), 4) if topk_eval else None,
            },
            "arms": with_layout_arms,
            "paired_mcnemar": mcnemar,
        },
        "end_to_end_at_thresholds": e2e_thresholds,
        "records": list(records),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--adapter", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--no-som", action="store_true", help="Skip Arm B3 Set-of-Marks VLM selection")
    ap.add_argument("--som-k", type=int, default=8, help="Max candidate elements shown to Arm B3 SoM")
    args = ap.parse_args()

    res = run_exp14_benchmark(
        manifest=args.manifest,
        adapter=args.adapter,
        output=args.output,
        limit=args.limit,
        run_som=not args.no_som,
        som_k=args.som_k,
    )
    compact = {
        "meta": {k: v for k, v in res["meta"].items() if k != "contract"},
        "vlm_latency_ms": res["vlm_latency_ms"],
        "all_defects_arm_a": {k: v for k, v in res["all_defects_arm_a"].items() if k != "per_type"},
        "with_layout_arms": {
            arm: {k: v for k, v in stats.items() if k != "per_type"}
            for arm, stats in res["with_layout_rico"]["arms"].items()
        },
        "shortlist_top_k": res["with_layout_rico"]["shortlist_top_k_recall_gold_node"],
        "paired_mcnemar": res["with_layout_rico"]["paired_mcnemar"],
    }
    print(json.dumps(compact, indent=2))


if __name__ == "__main__":
    main()
