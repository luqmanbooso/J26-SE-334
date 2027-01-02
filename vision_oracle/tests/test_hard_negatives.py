"""Hard-negative mining (EXP-13 arm C): pool selection must never leak evaluation apps."""

import json
from pathlib import Path

import pytest

from local_vision_oracle import hard_negatives as hn


def _screen(folder: Path, rid: int, app: str):
    (folder / f"{rid}.jpg").write_bytes(b"\xff\xd8\xff")
    (folder / f"{rid}.json").write_text(json.dumps({"activity_name": f"{app}/{app}.Main"}), encoding="utf-8")


@pytest.fixture
def world(tmp_path):
    pool = tmp_path / "rico"
    pool.mkdir()
    # app.train: used in v3 training; app.test: in v3 test; app.exp20: in EXP-20; others unused
    layout = {"app.train": [1, 2, 3], "app.test": [10, 11], "app.exp20": [20, 21],
              "app.free_a": [30, 31, 32, 33, 34], "app.free_b": [40, 41]}
    for app, ids in layout.items():
        for rid in ids:
            _screen(pool, rid, app)
    (pool / "99.jpg").write_bytes(b"\xff")  # no JSON: ignored
    prov = tmp_path / "prov.json"
    prov.write_text(json.dumps([
        {"split": "train", "source": "rico_clean", "image": "D:\\x\\clean\\1.jpg"},
        {"split": "train", "source": "rico_mutated", "image": "mut\\train\\2_v3_overlap.jpg"},
        {"split": "test", "source": "rico_clean", "image": "D:\\x\\clean\\10.jpg"},
        {"split": "test", "source": "owleye_bug", "image": "C:\\o\\bug.1.jpg"},
    ]), encoding="utf-8")
    exp20 = tmp_path / "exp20.json"
    exp20.write_text(json.dumps([{"images": [str(pool / "20.jpg")], "app": "app.exp20",
                                  "messages": []}]), encoding="utf-8")
    index = hn.index_pool([str(pool)])
    excl = hn.load_exclusions(str(prov), [str(exp20)], index)
    return {"pool": pool, "prov": prov, "exp20": exp20, "index": index, "excl": excl, "tmp": tmp_path}


def test_rico_id_handles_plain_and_mutated_names():
    assert hn.rico_id("D:\\a\\12637.jpg") == "12637"
    assert hn.rico_id("mut/train/11659_v3_overlap.jpg") == "11659"
    assert hn.rico_id("normal.4001.jpg") is None


def test_index_skips_images_without_json(world):
    assert "99" not in world["index"]
    assert world["index"]["30"][1] == "app.free_a"


def test_exclusions_split_eval_and_train_apps(world):
    excl = world["excl"]
    assert {"1", "2", "10", "20"} <= excl["used_ids"]
    assert excl["eval_apps"] == {"app.test", "app.exp20"}
    assert excl["train_apps"] == {"app.train"}


def test_pool_never_contains_eval_apps_or_used_screens(world):
    pool = hn.build_pool(world["index"], world["excl"])
    apps = {r["app"] for r in pool}
    ids = {r["id"] for r in pool}
    assert not apps & {"app.test", "app.exp20"}
    assert not ids & {"1", "2", "10", "11", "20", "21"}
    assert "3" in ids  # unused screen of a training app is allowed by default


def test_strict_mode_drops_training_apps_too(world):
    pool = hn.build_pool(world["index"], world["excl"], exclude_train_apps=True)
    assert {r["app"] for r in pool} == {"app.free_a", "app.free_b"}


def test_select_caps_per_app_and_is_reproducible(world):
    pool = hn.build_pool(world["index"], world["excl"], exclude_train_apps=True)
    a = hn.select(pool, n=100, max_per_app=2, seed=7)
    b = hn.select(pool, n=100, max_per_app=2, seed=7)
    assert a == b
    counts = {}
    for r in a:
        counts[r["app"]] = counts.get(r["app"], 0) + 1
    assert max(counts.values()) <= 2
    assert len(hn.select(pool, n=3, max_per_app=2, seed=7)) == 3


def test_manifest_is_labelled_clean_in_exp20_shape():
    rows = hn.to_manifest([{"id": "5", "image": "D:/r/5.jpg", "app": "x"}])
    assert rows[0]["images"] == ["D:/r/5.jpg"]
    assert rows[0]["messages"][0]["content"].startswith("<image>Inspect this Android screen")
    assert json.loads(rows[0]["messages"][1]["content"]) == {"has_defect": False, "defect_type": "none", "bounding_box": None}


def test_mine_keeps_only_flagged_clean_screens_hardest_first():
    records = [
        {"image": "a.jpg", "gold_has": False, "p_defect": 0.10},
        {"image": "b.jpg", "gold_has": False, "p_defect": 0.90},
        {"image": "c.jpg", "gold_has": False, "p_defect": 0.40},
        {"image": "d.jpg", "gold_has": True, "p_defect": 0.99},
        {"image": "e.jpg", "gold_has": False, "p_defect": None},
    ]
    res = hn.mine(records, threshold=0.30075)
    assert [r["image"] for r in res["candidates"]] == ["b.jpg", "c.jpg"]
    assert res["n_scored_clean"] == 4 and res["n_flagged"] == 2 and res["flag_rate"] == 0.5
    assert res["flag_rate_ci95"][0] < 0.5 < res["flag_rate_ci95"][1]
    assert len(hn.mine(records, 0.30075, top=1)["candidates"]) == 1


def test_cli_select_then_mine_round_trip(world):
    out = world["tmp"] / "ev" / "pool.json"
    summary = hn.main(["select", "--pool-dir", str(world["pool"]), "--provenance", str(world["prov"]),
                       "--exclude-manifest", str(world["exp20"]), "--n", "4", "--max-per-app", "2",
                       "--output", str(out)])
    assert summary["chosen"] == 4 and (out.parent / "pool_summary.json").exists()
    manifest = json.loads(out.read_text(encoding="utf-8"))
    scores = world["tmp"] / "ev" / "scores.json"
    scores.write_text(json.dumps({"records": [
        {"image": row["images"][0], "gold_has": False, "p_defect": 0.2 + 0.2 * i}
        for i, row in enumerate(manifest)]}), encoding="utf-8")
    cand = world["tmp"] / "ev" / "candidates.json"
    report = hn.main(["mine", "--scores", str(scores), "--pool-manifest", str(out), "--output", str(cand)])
    assert report["n_flagged"] == 3
    rows = json.loads(cand.read_text(encoding="utf-8"))
    assert all(r["app"] for r in rows)
