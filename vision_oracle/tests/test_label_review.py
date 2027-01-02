import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest
from PIL import Image

from local_vision_oracle.label_review import LabelStore, cohen_kappa, label_key, load_items, make_handler, progress


def _img(path):
    Image.new("RGB", (40, 80), "white").save(path)
    return str(path)


def test_label_key_is_file_name_for_both_separators():
    assert label_key("C:\\a\\b\\bug.1.jpg") == label_key("D:/x/bug.1.jpg") == "bug.1.jpg"


def test_load_items_reads_manifest_and_dedupes(tmp_path):
    m = tmp_path / "m.json"
    m.write_text(json.dumps([{"images": ["a/1.jpg"]}, {"images": ["b/1.jpg"]}, {"images": ["a/2.jpg"]}]))
    assert load_items(str(m)) == ["a/1.jpg", "a/2.jpg"]


def test_store_marks_human_verified_and_keeps_other_entries(tmp_path):
    f = tmp_path / "labels.json"
    f.write_text(json.dumps({"other.jpg": {"status": "unclear"},
                             "x.jpg": {"status": "labelled", "labeller": "model-assisted:m", "human_verified": False,
                                       "split": "test"}}))
    s = LabelStore(str(f))
    lab = s.put("x.jpg", {"status": "labelled", "defect_type": "text_truncation", "bounding_box": [10, 20, 30, 40]}, "ann")
    saved = json.loads(f.read_text())
    assert lab["human_verified"] is True and lab["labeller"] == "human:ann"
    assert saved["x.jpg"]["split"] == "test" and saved["other.jpg"] == {"status": "unclear"}


def test_clean_verdict_clears_type_and_box(tmp_path):
    s = LabelStore(str(tmp_path / "l.json"))
    lab = s.put("x.jpg", {"status": "no_visible_defect", "defect_type": "text_truncation",
                          "bounding_box": [1, 2, 3, 4]}, "ann")
    assert lab["defect_type"] is None and lab["bounding_box"] is None


def test_invalid_box_is_rejected_and_not_saved(tmp_path):
    f = tmp_path / "l.json"
    s = LabelStore(str(f))
    with pytest.raises(ValueError):
        s.put("x.jpg", {"status": "labelled", "defect_type": "text_truncation", "bounding_box": [30, 20, 10, 40]}, "a")
    assert not f.exists()


def test_kappa_perfect_and_chance():
    a = {k: {"status": s, "human_verified": True} for k, s in
         [("1", "labelled"), ("2", "no_visible_defect"), ("3", "labelled"), ("4", "no_visible_defect")]}
    assert cohen_kappa(a, a)["kappa"] == 1.0
    b = {k: dict(v, status="labelled" if v["status"] == "no_visible_defect" else "no_visible_defect") for k, v in a.items()}
    assert cohen_kappa(a, b)["kappa"] == -1.0


def test_kappa_ignores_unverified_and_unclear():
    a = {"1": {"status": "labelled", "human_verified": True}, "2": {"status": "unclear", "human_verified": True},
         "3": {"status": "labelled", "human_verified": False}}
    assert cohen_kappa(a, a)["n"] == 1


def test_progress_counts_reviewed(tmp_path):
    s = LabelStore(str(tmp_path / "l.json"))
    s.put("1.jpg", {"status": "unclear"}, "a")
    assert progress(["x/1.jpg", "x/2.jpg"], s) == {"total": 2, "reviewed": 1, "by_status": {"unclear": 1}}


def test_server_round_trip_and_no_path_escape(tmp_path):
    items = [_img(tmp_path / "1.jpg"), _img(tmp_path / "2.jpg")]
    store = LabelStore(str(tmp_path / "l.json"))
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(items, store, "ann"))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        state = json.loads(urllib.request.urlopen(base + "/api/state").read())
        assert [x["name"] for x in state["items"]] == ["1.jpg", "2.jpg"]
        assert urllib.request.urlopen(base + "/img/1").read()[:2] == b"\xff\xd8"
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(base + "/img/..%2F..%2Fsecret")
        body = json.dumps({"i": 0, "status": "labelled", "defect_type": "component_overlap",
                           "bounding_box": [100, 100, 200, 300]}).encode()
        r = json.loads(urllib.request.urlopen(urllib.request.Request(base + "/api/label", data=body, method="POST")).read())
        assert r["progress"]["reviewed"] == 1 and store.get("1.jpg")["defect_type"] == "component_overlap"
        bad = json.dumps({"i": 0, "status": "nonsense"}).encode()
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(urllib.request.Request(base + "/api/label", data=bad, method="POST"))
    finally:
        srv.shutdown()
