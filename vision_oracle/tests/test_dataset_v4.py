"""Unit tests for C3 dataset v4 builder (EXP-12 / EXP-13 arm C)."""

from __future__ import annotations

import json
from pathlib import Path
from PIL import Image

import pytest

from local_vision_oracle.dataset_v2 import TRAINING_PROMPT
from local_vision_oracle.dataset_v4 import (
    build_v4,
    remap_image_path,
    select_hard_negatives,
    select_unflagged_clean,
    verify_no_eval_leakage,
)
from local_vision_oracle.hard_negatives import CLEAN_ANSWER
from local_vision_oracle.synthetic_mutator import SyntheticMutator


def _make_screen(directory: Path, sid: str, app: str, text: str = "Settings") -> tuple[Path, Path]:
    img_path = directory / f"{sid}.jpg"
    js_path = directory / f"{sid}.json"
    Image.new("RGB", (540, 960), (245, 245, 245)).save(img_path, quality=95)
    hierarchy = {
        "activity_name": f"{app}/.MainActivity",
        "activity": {
            "root": {
                "class": "android.widget.FrameLayout",
                "bounds": [0, 0, 1080, 1920],
                "visible-to-user": True,
                "children": [
                    {
                        "class": "android.widget.TextView",
                        "resource-id": f"{app}:id/title",
                        "text": text,
                        "bounds": [40, 120, 900, 260],
                        "visible-to-user": True,
                    }
                ],
            }
        },
    }
    js_path.write_text(json.dumps(hierarchy), encoding="utf-8")
    return img_path, js_path


def test_select_hard_negatives_strict_vs_model_assisted_and_excludes_defects(tmp_path):
    pool = [
        {"images": [str(tmp_path / "101.jpg")], "app": "com.clean.verified"},
        {"images": [str(tmp_path / "102.jpg")], "app": "com.clean.prelabel"},
        {"images": [str(tmp_path / "103.jpg")], "app": "com.real.bug"},
        {"images": [str(tmp_path / "104.jpg")], "app": "com.unclear.app"},
        {"images": [str(tmp_path / "105.jpg")], "app": "com.eval.blocked"},
    ]
    labels = {
        "101.jpg": {"status": "no_visible_defect", "human_verified": True, "v3_p_defect": 0.91},
        "102.jpg": {"status": "no_visible_defect", "human_verified": False, "v3_p_defect": 0.95},
        "103.jpg": {"status": "labelled", "defect_type": "missing_component", "human_verified": True, "v3_p_defect": 0.99},
        "104.jpg": {"status": "unclear", "human_verified": True, "v3_p_defect": 0.88},
        "105.jpg": {"status": "no_visible_defect", "human_verified": True, "v3_p_defect": 0.97},
    }

    strict, s_stats = select_hard_negatives(
        pool, labels, blocked_ids=set(), blocked_apps={"com.eval.blocked"}, allow_model_assisted=False
    )
    assert [Path(r["image"]).name for r in strict] == ["101.jpg"]
    assert s_stats["skipped_unverified"] == 1
    assert s_stats["skipped_non_clean_status"] == 2
    assert s_stats["blocked_leakage_rejected"] == 1

    assisted, a_stats = select_hard_negatives(
        pool, labels, blocked_ids=set(), blocked_apps={"com.eval.blocked"}, allow_model_assisted=True
    )
    # Ordered hardest first: 102 (0.95) before 101 (0.91); 103/104/105 still excluded.
    assert [Path(r["image"]).name for r in assisted] == ["102.jpg", "101.jpg"]
    assert a_stats["eligible_verified"] == 1
    assert a_stats["eligible_model_assisted"] == 1


def test_select_unflagged_clean_respects_threshold_and_blocks_eval_apps(tmp_path):
    pool = [
        {"images": [str(tmp_path / "201.jpg")], "app": "com.ok.a"},
        {"images": [str(tmp_path / "202.jpg")], "app": "com.ok.b"},
        {"images": [str(tmp_path / "203.jpg")], "app": "com.eval.app"},
        {"images": [str(tmp_path / "204.jpg")], "app": "com.ok.c"},
    ]
    scores = [
        {"image": str(tmp_path / "201.jpg"), "gold_has": False, "p_defect": 0.12},
        {"image": str(tmp_path / "202.jpg"), "gold_has": False, "p_defect": 0.45},  # above threshold
        {"image": str(tmp_path / "203.jpg"), "gold_has": False, "p_defect": 0.05},  # blocked app
        {"image": str(tmp_path / "204.jpg"), "gold_has": False, "p_defect": 0.08},  # marked defect in labels
    ]
    labels = {"204.jpg": {"status": "labelled", "defect_type": "component_overlap"}}
    chosen, stats = select_unflagged_clean(
        pool, scores, labels, blocked_ids=set(), blocked_apps={"com.eval.app"},
        threshold=0.30075, limit=10, seed=42,
    )
    assert [Path(r["image"]).name for r in chosen] == ["201.jpg"]
    assert stats == {"eligible": 1, "chosen": 1}


def test_verify_no_eval_leakage_raises_on_violation():
    with pytest.raises(ValueError, match="Leakage detected"):
        verify_no_eval_leakage(
            [{"rico_id": "999", "app": "com.safe.app"}],
            blocked_ids={"999"},
            blocked_apps=set(),
        )
    with pytest.raises(ValueError, match="Leakage detected"):
        verify_no_eval_leakage(
            [{"rico_id": "1000", "app": "com.exp20.app"}],
            blocked_ids=set(),
            blocked_apps={"com.exp20.app"},
        )


def test_build_v4_end_to_end_regenerates_null_without_none_and_registers_dataset(tmp_path):
    clean_dir = tmp_path / "clean"
    clean_dir.mkdir()
    data_dir = tmp_path / "lf_data"
    data_dir.mkdir()
    (data_dir / "dataset_info.json").write_text("{}", encoding="utf-8")
    mut_v3_dir = tmp_path / "mutated_v3" / "train"
    mut_v3_dir.mkdir(parents=True)

    # Create source screens: 10 (train clean), 11 (train null mut source), 20 (hard neg), 21 (unflagged), 30 (eval blocked)
    s10_img, _ = _make_screen(clean_dir, "10", "com.train.clean")
    s11_img, s11_json = _make_screen(clean_dir, "11", "com.train.null", text="Account Balance Overview")
    s20_img, _ = _make_screen(clean_dir, "20", "com.pool.hardneg")
    s21_img, _ = _make_screen(clean_dir, "21", "com.pool.unflagged")
    s30_img, _ = _make_screen(clean_dir, "30", "com.eval.heldout")

    # Fake existing v3 null mutation + meta pointing to s11
    v3_null_img = mut_v3_dir / "11_v3_null.jpg"
    Image.new("RGB", (540, 960), (200, 200, 200)).save(v3_null_img)
    v3_null_img.with_suffix(".meta.json").write_text(
        json.dumps({"source_screen": "11", "source_image": str(s11_img), "source_hierarchy": str(s11_json)}),
        encoding="utf-8",
    )

    v3_train_rows = [
        {
            "messages": [{"role": "user", "content": "<image>" + TRAINING_PROMPT}, {"role": "assistant", "content": CLEAN_ANSWER}],
            "images": [s10_img.as_posix()],
        },
        {
            "messages": [
                {"role": "user", "content": "<image>" + TRAINING_PROMPT},
                {"role": "assistant", "content": json.dumps({"has_defect": True, "defect_type": "data_binding_null", "bounding_box": [60, 30, 140, 830]})},
            ],
            "images": [v3_null_img.as_posix()],
        },
    ]
    v3_train_path = data_dir / "c3v3_vision_train.json"
    v3_train_path.write_text(json.dumps(v3_train_rows), encoding="utf-8")

    prov_path = tmp_path / "v3_prov.json"
    prov_path.write_text(json.dumps([
        {"split": "train", "source": "rico_clean", "image": s10_img.as_posix(), "label": {"defect_type": "none"}},
        {"split": "train", "source": "rico_mutated", "image": v3_null_img.as_posix(), "label": {"defect_type": "data_binding_null"}},
        {"split": "val", "source": "rico_clean", "image": s30_img.as_posix(), "label": {"defect_type": "none"}},
    ]), encoding="utf-8")

    pool_path = tmp_path / "pool.json"
    pool_path.write_text(json.dumps([
        {"images": [s20_img.as_posix()], "app": "com.pool.hardneg"},
        {"images": [s21_img.as_posix()], "app": "com.pool.unflagged"},
        {"images": [s30_img.as_posix()], "app": "com.eval.heldout"},
    ]), encoding="utf-8")

    scores_path = tmp_path / "scores.json"
    scores_path.write_text(json.dumps({"records": [
        {"image": s20_img.as_posix(), "gold_has": False, "p_defect": 0.92},
        {"image": s21_img.as_posix(), "gold_has": False, "p_defect": 0.10},
        {"image": s30_img.as_posix(), "gold_has": False, "p_defect": 0.05},
    ]}), encoding="utf-8")

    labels_path = tmp_path / "candidate_labels.json"
    labels_path.write_text(json.dumps({
        "20.jpg": {"status": "no_visible_defect", "human_verified": True, "v3_p_defect": 0.92},
        "30.jpg": {"status": "no_visible_defect", "human_verified": True, "v3_p_defect": 0.98},
    }), encoding="utf-8")

    out_dir = tmp_path / "out_v4"
    report = build_v4(
        v3_train_manifest=v3_train_path,
        v3_provenance_path=prov_path,
        pool_manifest_path=pool_path,
        pool_scores_path=scores_path,
        candidate_labels_path=labels_path,
        exclude_manifests=[],
        data_dir=data_dir,
        out_dir=out_dir,
        clean_dir_fallback=clean_dir,
        rico_pool_dir=clean_dir,
        allow_model_assisted=False,
        hard_negative_weight=2,
        unflagged_clean_count=5,
        seed=42,
    )

    assert report["null_mutation_regeneration"]["null_regenerated"] == 1
    assert report["hard_negatives"]["unique_added"] == 1
    assert report["hard_negatives"]["rows_added"] == 2
    assert report["unflagged_clean_pool"]["chosen"] == 1
    assert report["total_train_rows"] == 5  # 1 clean + 1 v4 null + 2x hard neg + 1 unflagged
    assert report["n_defects"] == 1
    assert report["n_clean"] == 4
    assert report["leakage_checks"]["eval_leakage_count"] == 0

    meta_v4 = json.loads((out_dir / "mutated_v4" / "train" / "11_v4_null.meta.json").read_text(encoding="utf-8"))
    assert "None" not in meta_v4["null_strings"]
    assert meta_v4["null_strings"] == list(SyntheticMutator.NULL_STRINGS_V4)

    info = json.loads((data_dir / "dataset_info.json").read_text(encoding="utf-8"))
    assert "c3v4_vision_train" in info
    assert (data_dir / "c3v4_vision_train.json").exists()


def test_remap_image_path_handles_moved_owleye_root():
    assert (
        remap_image_path(
            "C:/Games/OwlEye/Dataset/bug-aug/bug-aug/bug.4001.jpg",
            {"C:/Games/OwlEye": "D:/Dataset/OwlEye"},
        )
        == "D:/Dataset/OwlEye/Dataset/bug-aug/bug-aug/bug.4001.jpg"
    )
    assert (
        remap_image_path("D:/Dataset/rico_selected_dataset/100.jpg", {"C:/Games/OwlEye": "D:/Dataset/OwlEye"})
        == "D:/Dataset/rico_selected_dataset/100.jpg"
    )
