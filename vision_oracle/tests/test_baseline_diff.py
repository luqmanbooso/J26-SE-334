"""Unit tests for EXP-22 baseline-diff comparator (Strict, Layout, Ignore Regions, and hybrids)."""

from __future__ import annotations

from PIL import Image, ImageDraw

from local_vision_oracle.baseline_diff import (
    compare_layout,
    compare_strict,
    evaluate_scenarios,
    make_benign_dynamic_edit,
    pixel_diff_score,
    run_exp22_part_b,
    ssim_dissimilarity,
)


def _sample_screen(bg=(240, 240, 240), patch=None):
    im = Image.new("RGB", (360, 640), bg)
    draw = ImageDraw.Draw(im)
    draw.rectangle([20, 40, 340, 110], fill=(30, 100, 220))
    if patch:
        draw.rectangle(patch["box"], fill=patch["color"])
    return im


def _sample_hierarchy(y_shift: int = 0):
    return {
        "activity_name": "com.demo.app/.Main",
        "activity": {
            "root": {
                "class": "android.widget.FrameLayout",
                "bounds": [0, 0, 1440, 2560],
                "visible-to-user": True,
                "children": [
                    {
                        "class": "android.widget.TextView",
                        "resource-id": "com.demo.app:id/header",
                        "bounds": [40, 100, 1400, 260],
                        "visible-to-user": True,
                    },
                    {
                        "class": "android.widget.ImageView",
                        "resource-id": "com.demo.app:id/hero",
                        "bounds": [120, 320 + y_shift, 1320, 920 + y_shift],
                        "visible-to-user": True,
                    },
                ],
            }
        },
    }


def test_strict_diff_detects_regression_and_misses_day_zero_and_novel_state():
    clean = _sample_screen()
    defective = _sample_screen(patch={"box": [40, 220, 280, 320], "color": (220, 30, 30)})

    # S1 Regression: clean vs defective -> flagged
    s1 = compare_strict(clean, defective, threshold=0.002)
    assert s1.judged is True and s1.flagged is True and s1.score > 0.02

    # S2 Day-zero: defective baseline vs same defective screen -> missed (score == 0)
    s2 = compare_strict(defective, defective, threshold=0.002)
    assert s2.judged is True and s2.flagged is False and s2.score == 0.0

    # S3 Novel state: no baseline -> cannot judge
    s3 = compare_strict(None, defective, threshold=0.002)
    assert s3.judged is False and s3.flagged is None


def test_ignore_regions_suppresses_benign_dynamic_change():
    clean = _sample_screen()
    hier = _sample_hierarchy()
    edited, box_1000 = make_benign_dynamic_edit(clean, hier, seed=7)

    # Without ignore regions, strict diff flags the benign dynamic edit.
    raw = compare_strict(clean, edited, threshold=0.002)
    assert raw.flagged is True
    assert ssim_dissimilarity(clean, edited) > 0.0

    # With ignore regions covering the dynamic widget, strict diff does NOT flag.
    masked = compare_strict(clean, edited, threshold=0.002, ignore_boxes=[box_1000])
    assert masked.mode == "strict_ignore_regions"
    assert masked.flagged is False
    assert pixel_diff_score(clean, edited, ignore_boxes=[box_1000]) == 0.0


def test_layout_comparator_detects_structural_shift_and_ignores_identical_layout():
    h1 = _sample_hierarchy(y_shift=0)
    h2 = _sample_hierarchy(y_shift=200)

    same = compare_layout(h1, h1, threshold=0.05)
    assert same.judged is True and same.flagged is False and same.score == 0.0

    shifted = compare_layout(h1, h2, threshold=0.05)
    assert shifted.judged is True and shifted.flagged is True and shifted.score == 0.5

    missing = compare_layout(None, h1)
    assert missing.judged is False and missing.flagged is None


def test_evaluate_scenarios_computes_coverage_recall_and_hybrids():
    records = [
        # S1 Regression: diff catches, C3 catches
        {"scenario": "S1_regression", "gold_defect": True, "diff_judged": True, "diff_flagged": True, "c3_flagged": True},
        # S2 Day-zero: diff misses, C3 catches
        {"scenario": "S2_day_zero", "gold_defect": True, "diff_judged": True, "diff_flagged": False, "c3_flagged": True},
        # S3 Novel state: diff has 0% coverage, C3 catches
        {"scenario": "S3_novel_state", "gold_defect": True, "diff_judged": False, "diff_flagged": None, "c3_flagged": True},
        # S4 Benign dynamic: strict diff false-alarms, ignore-regions & C3 stay clean
        {"scenario": "S4_benign_dynamic", "gold_defect": False, "diff_judged": True, "diff_flagged": True, "diff_ignore_flagged": False, "c3_flagged": False},
    ]
    res = evaluate_scenarios(records)
    assert res["S1_regression"]["baseline_diff_strict"]["recall"]["rate"] == 1.0
    assert res["S2_day_zero"]["baseline_diff_strict"]["recall"]["rate"] == 0.0
    assert res["S2_day_zero"]["c3_reference_free"]["recall"]["rate"] == 1.0
    assert res["S3_novel_state"]["baseline_diff_strict"]["coverage"]["rate"] == 0.0
    assert res["S3_novel_state"]["fallback_hybrid"]["recall"]["rate"] == 1.0
    assert res["S4_benign_dynamic"]["baseline_diff_strict"]["false_alarm_rate"]["rate"] == 1.0
    assert res["S4_benign_dynamic"]["baseline_diff_ignore_regions"]["false_alarm_rate"]["rate"] == 0.0
    assert res["S4_benign_dynamic"]["baseline_optional_c3"]["false_alarm_rate"]["rate"] == 0.0


def test_run_exp22_part_b_end_to_end_with_stub_scorer(tmp_path):
    import json

    clean_dir = tmp_path / "dataset" / "clean"
    clean_dir.mkdir(parents=True)
    mut_dir = tmp_path / "mutated_v3" / "val"
    mut_dir.mkdir(parents=True)

    c1 = clean_dir / "101.jpg"
    c2 = clean_dir / "102.jpg"
    _sample_screen().save(c1, quality=95)
    _sample_screen(bg=(200, 215, 230)).save(c2, quality=95)
    c1.with_suffix(".json").write_text(json.dumps(_sample_hierarchy()), encoding="utf-8")
    c2.with_suffix(".json").write_text(json.dumps(_sample_hierarchy()), encoding="utf-8")

    mut = mut_dir / "101_v3_overlap.jpg"
    _sample_screen(patch={"box": [40, 220, 280, 320], "color": (220, 30, 30)}).save(mut, quality=95)
    (mut_dir / "101_v3_overlap.meta.json").write_text(
        json.dumps({"source_screen": "101", "source_image": str(c1), "source_hierarchy": str(c1.with_suffix(".json")), "defect_type": "component_overlap"}),
        encoding="utf-8",
    )

    val_manifest = tmp_path / "val.json"
    val_manifest.write_text(json.dumps([
        {"images": [c1.as_posix()], "messages": [{"role": "user", "content": ""}, {"role": "assistant", "content": json.dumps({"has_defect": False})}]},
        {"images": [c2.as_posix()], "messages": [{"role": "user", "content": ""}, {"role": "assistant", "content": json.dumps({"has_defect": False})}]},
    ]), encoding="utf-8")

    val_scores = tmp_path / "scores.json"
    val_scores.write_text(json.dumps({"records": [
        {"image": mut.as_posix(), "gold_has": True, "p_defect": 0.92},
        {"image": c1.as_posix(), "gold_has": False, "p_defect": 0.05},
        {"image": c2.as_posix(), "gold_has": False, "p_defect": 0.08},
    ]}), encoding="utf-8")

    out_dir = tmp_path / "exp22_out"
    report = run_exp22_part_b(
        mutated_val_dir=mut_dir,
        clean_val_manifest=val_manifest,
        c3_val_scores_path=val_scores,
        out_dir=out_dir,
        score_fn=lambda _im: 0.09,
        c3_thresholds=(0.50,),
    )
    assert report["counts"] == {"S1_regression": 1, "S2_day_zero": 1, "S3_novel_state": 3, "S4_benign_dynamic": 2}
    sc = report["by_c3_threshold"]["0.5"]["scenarios"]
    assert sc["S1_regression"]["baseline_diff_strict"]["recall"]["rate"] == 1.0
    assert sc["S2_day_zero"]["baseline_diff_strict"]["recall"]["rate"] == 0.0
    assert sc["S2_day_zero"]["c3_reference_free"]["recall"]["rate"] == 1.0
    assert sc["S3_novel_state"]["baseline_diff_strict"]["coverage"]["rate"] == 0.0
    assert sc["S3_novel_state"]["c3_reference_free"]["coverage"]["rate"] == 1.0
    assert sc["S4_benign_dynamic"]["baseline_diff_strict"]["false_alarm_rate"]["rate"] == 1.0
    assert sc["S4_benign_dynamic"]["baseline_diff_ignore_regions"]["false_alarm_rate"]["rate"] == 0.0
    assert sc["S4_benign_dynamic"]["c3_reference_free"]["false_alarm_rate"]["rate"] == 0.0
    assert (out_dir / "exp22_part_b_report.json").exists()
