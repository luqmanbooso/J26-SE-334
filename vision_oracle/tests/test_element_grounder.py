"""Unit tests for EXP-14 Hierarchy Element Grounding (element_grounder.py)."""

from __future__ import annotations

from PIL import Image, ImageDraw

from vision_oracle.local_vision_oracle.element_grounder import (
    box_area_ratios,
    box_center_error_px,
    box_iou,
    build_som_prompt,
    compute_ap_ar_at_iou,
    exact_mcnemar_p,
    ground_defect_to_element,
    is_element_hit,
    match_gold_element,
    parse_som_index,
    render_som_image,
    snap_nearest_element,
    summarize_arm,
)
from vision_oracle.local_vision_oracle.hierarchy_text import LayoutElement


def _sample_elements():
    return [
        # Fullscreen container
        LayoutElement("android.widget.FrameLayout", "", "", False, False, [0, 0, 1000, 1000]),
        # Wrapper LinearLayout with exact same bounds as the TextView inside it
        LayoutElement("android.widget.LinearLayout", "", "", False, False, [100, 40, 160, 960]),
        LayoutElement("android.widget.TextView", "com.app:id/title", "Welcome to HEART", False, False, [100, 40, 160, 960]),
        # A blank ImageView card
        LayoutElement("android.widget.ImageView", "com.app:id/hero_img", "", False, False, [200, 100, 420, 900]),
        # A TextView containing a live null-binding literal
        LayoutElement("android.widget.TextView", "com.app:id/price", "null", False, False, [450, 50, 510, 500]),
        # Two overlapping sibling buttons
        LayoutElement("android.widget.Button", "com.app:id/btn_cancel", "Cancel", True, False, [820, 60, 900, 540]),
        LayoutElement("android.widget.Button", "com.app:id/btn_ok", "OK", True, False, [820, 460, 900, 940]),
    ]


def test_metrics_center_error_and_area_ratio():
    assert box_iou([100, 100, 200, 200], [100, 100, 200, 200]) == 1.0
    assert box_center_error_px([100, 100, 200, 200], [100, 100, 200, 200], 1080, 1920) == 0.0
    # Shift x by 100 in 0..1000 => 108 px on 1080 width
    err = box_center_error_px([100, 200, 200, 300], [100, 100, 200, 200], 1080, 1920)
    assert abs(err - 108.0) < 0.01
    signed, sym = box_area_ratios([0, 0, 200, 200], [0, 0, 100, 100])
    assert abs(signed - 4.0) < 0.001
    assert abs(sym - 4.0) < 0.001
    signed2, sym2 = box_area_ratios([0, 0, 100, 100], [0, 0, 200, 200])
    assert abs(signed2 - 0.25) < 0.001
    assert abs(sym2 - 4.0) < 0.001


def test_dedup_prefers_textview_over_identical_bounds_wrapper():
    elements = _sample_elements()
    res = ground_defect_to_element(
        pred_type="text_truncation",
        pred_box_yxyx_1000=[95, 50, 165, 900],
        elements=elements,
    )
    assert res.element is not None
    assert res.element_ref == "com.app:id/title"
    assert res.bounds_yxyx_1000 == [100, 40, 160, 960]


def test_type_aware_grounder_uses_null_text_and_blank_image_cues():
    elements = _sample_elements()
    # Create an image with noisy background everywhere EXCEPT a flat solid blank patch at hero_img
    img = Image.new("RGB", (200, 400), (245, 245, 245))
    draw = ImageDraw.Draw(img)
    for y in range(0, 400, 4):
        for x in range(0, 200, 4):
            draw.rectangle([x, y, x + 2, y + 2], fill=((x * 7) % 255, (y * 5) % 255, 120))
    # Blank out hero_img [200, 100, 420, 900] -> y: 80..168, x: 20..180
    draw.rectangle([20, 80, 180, 168], fill=(230, 230, 230))

    # Coarse VLM box sitting between hero_img and price
    res_missing = ground_defect_to_element(
        pred_type="missing_component",
        pred_box_yxyx_1000=[250, 120, 440, 880],
        elements=elements,
        image=img,
    )
    assert res_missing.element_ref == "com.app:id/hero_img"

    # Live UIAutomator XML text == "null" boosts data_binding_null strongly
    res_null = ground_defect_to_element(
        pred_type="data_binding_null",
        pred_box_yxyx_1000=[420, 40, 520, 550],
        elements=elements,
        image=img,
    )
    assert res_null.element_ref == "com.app:id/price"


def test_som_rendering_prompt_and_index_parsing():
    elements = _sample_elements()
    res = ground_defect_to_element("text_truncation", [100, 40, 160, 960], elements)
    img = Image.new("RGB", (360, 640), (255, 255, 255))
    som_img = render_som_image(img, res.candidates)
    assert som_img.size == img.size
    prompt = build_som_prompt("text_truncation", res.candidates)
    assert "[1]" in prompt and "title" in prompt
    assert parse_som_index("2", len(res.candidates)) == 2
    assert parse_som_index("Box [1] has the defect.", len(res.candidates)) == 1
    assert parse_som_index("99", len(res.candidates)) is None
    assert parse_som_index("none", len(res.candidates)) is None


def test_ap_ar_and_mcnemar_and_element_hit():
    items = [
        {"score": 0.9, "iou": 0.8, "has_pred": True, "type_match": True},
        {"score": 0.7, "iou": 0.6, "has_pred": True, "type_match": False},
        {"score": 0.5, "iou": 0.2, "has_pred": True, "type_match": True},
    ]
    ag = compute_ap_ar_at_iou(items, iou_threshold=0.5, require_class_match=False)
    aw = compute_ap_ar_at_iou(items, iou_threshold=0.5, require_class_match=True)
    assert abs(ag["ap"] - (2.0 / 3.0)) < 0.001
    assert abs(ag["ar"] - (2.0 / 3.0)) < 0.001
    assert abs(aw["ap"] - (1.0 / 3.0)) < 0.001
    assert exact_mcnemar_p(10, 0) < 0.003

    elements = _sample_elements()
    gold_el, has_id = match_gold_element([100, 40, 160, 960], "com.app:id/title", elements)
    assert has_id is True and gold_el is not None
    b1 = snap_nearest_element([100, 40, 160, 960], elements)
    b2 = ground_defect_to_element("text_truncation", [100, 40, 160, 960], elements)
    hit_id_b2, hit_node_b2 = is_element_hit(b2.element, gold_el, "com.app:id/title", has_id)
    assert hit_id_b2 is True and hit_node_b2 is True

    # Summarize synthetic record cleanly
    rec = {
        "gold_type": "text_truncation",
        "gold_box": [100, 40, 160, 960],
        "pred_type": "text_truncation",
        "p_defect": 0.9,
        "image_size": [1080, 1920],
        "arms": {
            "arm_b2": {
                "box": b2.bounds_yxyx_1000,
                "hit_strict_id": hit_id_b2,
                "hit_gold_node": hit_node_b2,
                "latency_ms": b2.latency_ms,
            }
        },
    }
    summary = summarize_arm([rec], "arm_b2")
    assert summary["iou_ge_0_5_rate"] == 1.0
    assert summary["element_hit_gold_node"]["rate"] == 1.0
    assert b1.bounds_yxyx_1000 == [100, 40, 160, 960]


def test_pipeline_wires_type_aware_grounder_and_snaps_bbox():
    import json as _json
    from vision_oracle.contracts.v2 import CaptureBundle
    from vision_oracle.local_vision_oracle.pipeline import AnalysisPipeline

    class FakeBackend:
        inference_contract = {"decision_threshold": 0.5, "image_max_pixels": 262144, "user_prompt": "x"}
        last_call = {}

        def generate(self, messages, image, **kw):
            # Coarse box slightly shifted around the TextView containing "null"
            return _json.dumps({
                "has_defect": True,
                "defect_type": "data_binding_null",
                "bounding_box": [430, 30, 530, 560],
            })

    xml = (
        '<hierarchy>'
        '<node class="android.widget.FrameLayout" bounds="[0,0][1000,1000]" text="" clickable="false">'
        '<node class="android.widget.TextView" resource-id="com.app:id/price" text="null" clickable="false" bounds="[50,450][500,510]"/>'
        '</node></hierarchy>'
    )
    img = Image.new("RGB", (1000, 1000), (255, 255, 255))
    bundle = CaptureBundle(
        capture_id="cap_g",
        session_id="sess_g",
        action_id="act_g",
        width=1000,
        height=1000,
        image_sha256="abc",
        artifact_path="g.png",
        raw_hierarchy=xml,
        hierarchy_status="available",
    )
    verdict = AnalysisPipeline(backend=FakeBackend()).analyze(
        bundle=bundle, image=img, coverage_policy="global_only"
    )
    f = verdict.findings[0]
    assert f.element_ref == "com.app:id/price"
    assert f.bbox_xyxy == [50, 450, 510, 510] or f.bbox_xyxy == [50, 450, 500, 510]
    assert f.bbox_xyxy == [50, 450, 500, 510]
    ref_meta = verdict.metadata["element_refs"][f.finding_id]
    assert ref_meta["source"] == "type_aware_hierarchy_grounder"
    assert ref_meta["raw_vlm_bbox_xyxy"] == [30, 430, 560, 530]

