"""Temporal self-consistency veto (EXP-21): rules, sessions, accounting, pixel check."""

import json
import random
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from local_vision_oracle import temporal_consistency as tc
from local_vision_oracle.synthetic_mutator import SyntheticMutator

T = 0.3


def _screen(color=(240, 240, 240)):
    return Image.new("RGB", (540, 960), color)


def _with_block(base, box, color=(200, 30, 30)):
    """Paint a block at a 0-1000 box (ymin, xmin, ymax, xmax)."""
    img = base.copy()
    w, h = img.size
    y0, x0, y1, x1 = box
    ImageDraw.Draw(img).rectangle([x0 / 1000 * w, y0 / 1000 * h, x1 / 1000 * w, y1 / 1000 * h], fill=color)
    return img


# ---- fingerprint -----------------------------------------------------------

def test_fingerprint_is_stable_and_distinguishes_screens():
    a = _screen()
    b = _with_block(a, [100, 100, 600, 900], (10, 10, 10))
    assert tc.fingerprint_distance(tc.screen_fingerprint(a), tc.screen_fingerprint(a.copy())) == 0
    assert tc.fingerprint_distance(tc.screen_fingerprint(a), tc.screen_fingerprint(b)) > tc.DEFAULT_D
    assert tc.fingerprint_distance("", "ab") >= 10 ** 9


# ---- region change ---------------------------------------------------------

def test_region_change_is_zero_for_identical_and_high_for_a_changed_region():
    a = _screen()
    box = [400, 100, 500, 900]
    assert tc.region_change(a, a.copy(), box) == 0.0
    changed = _with_block(a, box)
    assert tc.region_change(a, changed, box, pad=0.0) > 0.9
    # With the default 2% padding the unpainted margin dilutes the share (about 0.69 here).
    assert 0.6 < tc.region_change(a, changed, box) < 0.8


def test_region_change_ignores_changes_outside_the_region():
    a = _screen()
    changed_elsewhere = _with_block(a, [50, 50, 150, 950])
    assert tc.region_change(a, changed_elsewhere, [700, 100, 800, 900]) == 0.0


def test_region_change_handles_missing_box_and_different_sizes():
    a = _screen()
    assert tc.region_change(a, a, None) is None
    assert tc.region_change(a, a.resize((270, 480)), [100, 100, 200, 200]) == 0.0


# ---- decision rules --------------------------------------------------------

def test_clean_post_frame_is_clean():
    assert tc.decide(0.1, T, 0.9, 0, 0.0).verdict == "clean"


def test_first_frame_has_nothing_to_check_against():
    d = tc.decide(0.9, T, None)
    assert d.verdict == "keep" and "no previous" in d.reason


def test_flip_from_clean_on_an_unchanged_screen_is_vetoed_by_s1():
    d = tc.decide(0.9, T, pre_score=0.1, distance=2, region=None)
    assert d.verdict == "veto" and d.rule == "S1"


def test_flip_from_clean_with_unchanged_region_is_vetoed_by_s2():
    d = tc.decide(0.9, T, pre_score=0.1, distance=60, region=0.0)
    assert d.verdict == "veto" and d.rule == "S2"


def test_changed_region_on_a_changed_screen_is_kept():
    d = tc.decide(0.9, T, pre_score=0.1, distance=60, region=0.4)
    assert d.verdict == "keep"


def test_repeat_of_an_earlier_flag_with_no_change_is_merged_not_vetoed():
    d = tc.decide(0.9, T, pre_score=0.8, distance=1, region=0.0)
    assert d.verdict == "merge"


def test_rules_can_be_switched_off_independently():
    assert tc.decide(0.9, T, 0.1, distance=2, region=0.0, use_screen=False).rule == "S2"
    assert tc.decide(0.9, T, 0.1, distance=2, region=0.0, use_region=False).rule == "S1"
    assert tc.decide(0.9, T, 0.1, distance=2, region=0.0, use_screen=False, use_region=False).verdict == "keep"


def test_unknown_region_never_triggers_s2():
    assert tc.decide(0.9, T, 0.1, distance=60, region=None).verdict == "keep"


# ---- sessions --------------------------------------------------------------

def test_session_vetoes_noise_keeps_real_defect_and_merges_the_repeat():
    base = _screen()
    broken = _with_block(base, [400, 100, 500, 900])
    other = _with_block(base, [50, 50, 100, 400], (30, 30, 200))
    box = [400, 100, 500, 900]
    frames = [
        {"action_id": "a1", "score": 0.1, "image": base},
        {"action_id": "a2", "score": 0.8, "image": base.copy(), "box": box},      # flip on identical pixels
        {"action_id": "a3", "score": 0.9, "image": broken, "box": box},           # real change under the box
        {"action_id": "a4", "score": 0.9, "image": broken.copy(), "box": box},    # same finding again
        {"action_id": "a5", "score": 0.1, "image": other},
    ]
    res = tc.run_session(frames, T)
    assert [r["decision"].verdict for r in res] == ["clean", "veto", "keep", "merge", "clean"]
    assert res[2]["first_action_id"] == "a3" and res[3]["first_action_id"] == "a3"
    assert res[1]["first_action_id"] is None


def test_session_without_images_keeps_flagged_frames():
    res = tc.run_session([{"action_id": "a1", "score": 0.1}, {"action_id": "a2", "score": 0.9}], T)
    assert res[1]["decision"].verdict == "keep"


# ---- accounting ------------------------------------------------------------

def test_veto_effect_counts_false_alarms_and_recall():
    rows = (
        [{"kind": "clean", "score": .9, "verdict": "veto"}] * 3
        + [{"kind": "clean", "score": .9, "verdict": "keep"}]
        + [{"kind": "clean", "score": .1, "verdict": "clean"}] * 6
        + [{"kind": "defect", "score": .9, "verdict": "keep"}] * 7
        + [{"kind": "defect", "score": .9, "verdict": "veto"}]
        + [{"kind": "defect", "score": .1, "verdict": "clean"}] * 2
    )
    eff = tc.veto_effect(rows)
    assert eff["false_alarms_before"]["rate"] == 0.4 and eff["false_alarms_after"]["rate"] == 0.1
    assert eff["recall_before"]["rate"] == 0.8 and eff["recall_after"]["rate"] == 0.7
    assert eff["vetoed_clean"] == 3 and eff["vetoed_defect"] == 1


def test_select_params_respects_the_recall_budget():
    def eff(fa, rb, ra):
        return {"false_alarms_after": {"rate": fa}, "recall_before": {"rate": rb}, "recall_after": {"rate": ra}}
    grid = {(5, .01): eff(.30, .9, .89), (10, .02): eff(.20, .9, .84), (20, .05): eff(.10, .9, .70)}
    assert tc.select_params(grid, 0.05) == {"d": 5, "e": .01, "false_alarm_rate": .30, "recall_loss": .01}
    assert tc.select_params({(20, .05): eff(.1, .9, .7)}, 0.05) is None


# ---- control box and pixel check ------------------------------------------

def test_control_box_has_the_same_size_and_does_not_touch_the_original():
    rng = random.Random(1)
    box = [400, 300, 500, 700]
    for _ in range(25):
        c = tc.control_box(box, rng)
        assert (c[2] - c[0], c[3] - c[1]) == (box[2] - box[0], box[3] - box[1])
        assert c[2] < box[0] - 30 or c[0] > box[2] + 30 or c[3] < box[1] - 30 or c[1] > box[3] + 30


def test_control_box_is_none_when_the_defect_covers_most_of_the_screen():
    assert tc.control_box([33, 0, 934, 1000], random.Random(1)) is None


def test_shift_box_keeps_size_and_stays_on_screen():
    b = [100, 100, 300, 500]
    s = tc.shift_box(b, 50, -30)
    assert (s[2] - s[0], s[3] - s[1]) == (200, 400) and s == [150, 70, 350, 470]
    edge = tc.shift_box([900, 800, 1000, 1000], 80, 80)
    assert edge == [900, 800, 1000, 1000]


def test_pixel_check_on_a_constructed_pair(tmp_path):
    src = _screen()
    box = [400, 100, 500, 900]
    src_path = tmp_path / "src.jpg"
    src.save(src_path, quality=100)
    _with_block(src, box).save(tmp_path / "1_v3_overlap.jpg", quality=100)
    (tmp_path / "1_v3_overlap.meta.json").write_text(json.dumps({
        "source_image": str(src_path), "defect_type": "component_overlap", "bounding_box": box}), encoding="utf-8")
    res = tc.pixel_check(str(tmp_path), seed=3)
    assert res["n_pairs"] == 1
    assert res["rows"][0]["defect_change"] > 0.6
    assert res["rows"][0]["control_change"] < 0.01
    assert res["by_e"]["0.01"]["defects_kept"] == 1.0 and res["by_e"]["0.01"]["controls_vetoed"] == 1.0


# ---- mutator: "None" shortcut ---------------------------------------------

def test_v3_null_strings_are_unchanged_and_v4_drops_none():
    assert "None" in SyntheticMutator.NULL_STRINGS_V3 and len(SyntheticMutator.NULL_STRINGS_V3) == 9
    assert "None" not in SyntheticMutator.NULL_STRINGS_V4
    assert SyntheticMutator(seed=1).null_strings == list(SyntheticMutator.NULL_STRINGS_V3)
    assert "None" not in SyntheticMutator(seed=1, null_strings=SyntheticMutator.NULL_STRINGS_V4).null_strings


# ---- OracleService S2 temporal veto wiring --------------------------------

def _make_service_verdict(capture, has_defect: bool, p_defect: float, box_xyxy=None, prev_first_action=None):
    from vision_oracle.contracts.v2 import (
        AnalysisDecision,
        AnalysisStatus,
        Coverage,
        Finding,
        ScreenshotRef,
        VerdictEnvelopeV2,
    )

    findings = []
    if has_defect:
        findings.append(
            Finding(
                finding_id=f"f_{capture.capture_id}",
                type="component_overlap",
                bbox_xyxy=box_xyxy or [36, 160, 324, 240],
                explanation="overlap",
            )
        )
    meta = {"defect_probability": p_defect, "decision_threshold": 0.5}
    if prev_first_action is not None:
        meta["temporal_consistency"] = {"enabled": True, "verdict": "keep", "first_action_id": prev_first_action}
    return VerdictEnvelopeV2(
        job_id=f"job_{capture.capture_id}",
        verdict_id=f"ver_{capture.capture_id}",
        session_id=capture.session_id,
        action_id=capture.action_id,
        capture_id=capture.capture_id,
        analysis_status=AnalysisStatus.COMPLETE,
        decision=AnalysisDecision.DEFECT_DETECTED if has_defect else AnalysisDecision.NO_DEFECT_DETECTED,
        coverage=Coverage(policy="global_only", planned_views=1, completed_views=1),
        screenshot=ScreenshotRef(
            artifact_id=f"art_{capture.capture_id}",
            width=capture.width,
            height=capture.height,
            sha256=capture.image_sha256,
            storage_path=capture.artifact_path,
        ),
        primary_finding=findings[0] if findings else None,
        findings=findings,
        model_run_id="test",
        metadata=meta,
    )


def _make_oracle_service(tmp_path, enable_temporal_veto: bool = True):
    from vision_oracle.persistence.db import DatabaseManager
    from vision_oracle.persistence.repository import OracleRepository
    from vision_oracle.services.oracle_service import OracleService

    db = DatabaseManager(db_path=tmp_path / "oracle.db")
    repo = OracleRepository(db_manager=db, artifacts_dir=tmp_path / "artifacts")

    class _DummyEngine:
        backend = None
        engine_descriptor = "dummy"

    svc = OracleService(
        engine=_DummyEngine(),
        repository=repo,
        enable_temporal_veto=enable_temporal_veto,
        temporal_veto_e=0.005,
    )
    return svc, repo


def test_oracle_service_s2_veto_suppresses_unchanged_region_flip(tmp_path):
    from vision_oracle.contracts.v2 import AnalysisDecision, CaptureBundle

    svc, repo = _make_oracle_service(tmp_path, enable_temporal_veto=True)
    try:
        base = _screen()
        p1, p2 = tmp_path / "f1.png", tmp_path / "f2.png"
        base.save(p1)
        base.save(p2)  # identical pixels in the flagged region

        c1 = CaptureBundle(
            capture_id="cap_1", session_id="s1", action_id="act_1",
            width=base.width, height=base.height, image_sha256="a", artifact_path=str(p1),
        )
        c2 = CaptureBundle(
            capture_id="cap_2", session_id="s1", action_id="act_2", previous_capture_id="cap_1",
            width=base.width, height=base.height, image_sha256="b", artifact_path=str(p2),
        )
        repo.save_capture(c1)
        repo.save_capture(c2)
        repo.save_verdict(_make_service_verdict(c1, has_defect=False, p_defect=0.10))

        v2 = _make_service_verdict(c2, has_defect=True, p_defect=0.80)
        out = svc._apply_temporal_veto(c2, base, v2)

        assert out.decision == AnalysisDecision.NO_DEFECT_DETECTED
        assert out.primary_finding is None and out.findings == []
        tc_meta = out.metadata["temporal_consistency"]
        assert tc_meta["verdict"] == "veto" and tc_meta["rule"] == "S2"
        assert tc_meta["region_change"] == 0.0
        assert len(tc_meta["vetoed_findings"]) == 1
    finally:
        svc.close()


def test_oracle_service_s2_keeps_real_changed_region_and_merges_persistent_defect(tmp_path):
    from vision_oracle.contracts.v2 import AnalysisDecision, CaptureBundle

    svc, repo = _make_oracle_service(tmp_path, enable_temporal_veto=True)
    try:
        base = _screen()
        # Mutated block at normalized [250, 100, 375, 900] -> xyxy [36, 160, 324, 240] on 360x640
        mutated = _with_block(base, [250, 100, 375, 900])
        p1, p2, p3 = tmp_path / "f1.png", tmp_path / "f2.png", tmp_path / "f3.png"
        base.save(p1)
        mutated.save(p2)
        mutated.save(p3)

        c1 = CaptureBundle(
            capture_id="cap_1", session_id="s2", action_id="act_1",
            width=base.width, height=base.height, image_sha256="a", artifact_path=str(p1),
        )
        c2 = CaptureBundle(
            capture_id="cap_2", session_id="s2", action_id="act_2", previous_capture_id="cap_1",
            width=base.width, height=base.height, image_sha256="b", artifact_path=str(p2),
        )
        c3 = CaptureBundle(
            capture_id="cap_3", session_id="s2", action_id="act_3", previous_capture_id="cap_2",
            width=base.width, height=base.height, image_sha256="c", artifact_path=str(p3),
        )
        for c in (c1, c2, c3):
            repo.save_capture(c)
        repo.save_verdict(_make_service_verdict(c1, has_defect=False, p_defect=0.10))

        # Frame 2: region actually changed -> KEEP and blame act_2
        v2 = _make_service_verdict(c2, has_defect=True, p_defect=0.90, box_xyxy=[36, 160, 324, 240])
        out2 = svc._apply_temporal_veto(c2, mutated, v2)
        assert out2.decision == AnalysisDecision.DEFECT_DETECTED
        assert out2.metadata["temporal_consistency"]["verdict"] == "keep"
        assert out2.metadata["temporal_consistency"]["first_action_id"] == "act_2"
        repo.save_verdict(out2)

        # Frame 3: same persistent defect, unchanged region -> MERGE and blame act_2
        v3 = _make_service_verdict(c3, has_defect=True, p_defect=0.90, box_xyxy=[36, 160, 324, 240])
        out3 = svc._apply_temporal_veto(c3, mutated, v3)
        assert out3.decision == AnalysisDecision.DEFECT_DETECTED
        tc3 = out3.metadata["temporal_consistency"]
        assert tc3["verdict"] == "merge" and tc3["rule"] == "S2"
        assert tc3["merged_with_capture_id"] == "cap_2"
        assert tc3["first_action_id"] == "act_2"
    finally:
        svc.close()


def test_oracle_service_temporal_veto_can_be_disabled(tmp_path):
    from vision_oracle.contracts.v2 import AnalysisDecision, CaptureBundle

    svc, repo = _make_oracle_service(tmp_path, enable_temporal_veto=False)
    try:
        base = _screen()
        p1, p2 = tmp_path / "f1.png", tmp_path / "f2.png"
        base.save(p1)
        base.save(p2)
        c1 = CaptureBundle(
            capture_id="cap_1", session_id="s3", action_id="act_1",
            width=base.width, height=base.height, image_sha256="a", artifact_path=str(p1),
        )
        c2 = CaptureBundle(
            capture_id="cap_2", session_id="s3", action_id="act_2", previous_capture_id="cap_1",
            width=base.width, height=base.height, image_sha256="b", artifact_path=str(p2),
        )
        repo.save_capture(c1)
        repo.save_capture(c2)
        repo.save_verdict(_make_service_verdict(c1, has_defect=False, p_defect=0.10))

        v2 = _make_service_verdict(c2, has_defect=True, p_defect=0.80)
        out = svc._apply_temporal_veto(c2, base, v2)
        assert out.decision == AnalysisDecision.DEFECT_DETECTED
        assert "temporal_consistency" not in out.metadata
    finally:
        svc.close()

