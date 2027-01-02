"""Interactive report: the reliability banner (no device, no Plotly needed).

The banner's job is that a disrupted replay can never quietly look like a clean
one — so a stuck/relaunched run shows a prominent warning at the top of the report,
while a clean run (or a map run, which writes no verdict) shows none.
"""
import json

from engine.interactive_report import _reliability_banner, build_report

_TL = {"run_id": "r", "persona_id": "rushed", "records": [
    {"t_ms": 1, "target_element_id": "A", "x": 1, "y": 1, "hit_flag": True,
     "error_px": 2.0, "stress_s": 0.1, "cognitive_state": "calm"},
]}


def test_banner_empty_for_ok_or_missing():
    assert _reliability_banner(None) == ""
    assert _reliability_banner({}) == ""
    assert _reliability_banner({"level": "ok", "message": "clean"}) == ""


def test_banner_unreliable_is_prominent_and_carries_counts():
    html = _reliability_banner({
        "level": "unreliable", "message": "stuck at login",
        "taps": 119, "relaunches": 16, "drifts": 0, "verified": 0})
    assert 'class="banner unreliable"' in html
    assert "unreliable" in html.lower()
    assert "16 relaunches" in html
    assert "stuck at login" in html


def test_build_report_autoloads_reliability_sidecar(tmp_path):
    tl = tmp_path / "x_timeline.json"
    tl.write_text(json.dumps(_TL), encoding="utf-8")
    # the sidecar a replay run leaves next to the timeline
    (tmp_path / "x_reliability.json").write_text(json.dumps({
        "level": "unreliable", "message": "blind + relaunched",
        "taps": 119, "relaunches": 16, "drifts": 0, "verified": 0}), encoding="utf-8")

    out = build_report(str(tl))                      # no reliability arg → auto-load
    doc = (tmp_path / "x_report.html").read_text(encoding="utf-8")
    assert out.endswith("x_report.html")
    assert 'class="banner unreliable"' in doc
    assert "blind + relaunched" in doc


def test_build_report_no_banner_without_sidecar(tmp_path):
    tl = tmp_path / "map_timeline.json"
    tl.write_text(json.dumps(_TL), encoding="utf-8")   # a map run: no sidecar
    build_report(str(tl))
    doc = (tmp_path / "map_report.html").read_text(encoding="utf-8")
    assert 'class="banner' not in doc


def _report(tmp_path, **tap):
    tl = tmp_path / "t_timeline.json"
    tl.write_text(json.dumps({**_TL, "records": [{**_TL["records"][0], **tap}]}), encoding="utf-8")
    build_report(str(tl))
    return (tmp_path / "t_report.html").read_text(encoding="utf-8")


def test_a_replay_is_not_said_to_show_where_the_taps_landed(tmp_path):
    """Its taps went to the middle of the button; the report draws the persona's aim."""
    replayed, live = _report(tmp_path, sent_as="centre"), _report(tmp_path)
    assert "Where this user aimed" in replayed and "Aim, not touch" in replayed
    assert "Where taps landed" not in replayed
    assert "Where taps landed" in live and "Aim, not touch" not in live
    assert "__SPATIAL_TAB__" not in replayed + live and "__AIM_NOTE__" not in replayed + live


def _figure(*ids, sent_as="", ui_delay_ms=20.0, response_ms=None):
    import pytest
    pytest.importorskip("matplotlib")
    from engine.controller import ActionRecord, StressTimeline
    from engine.visualise import plot_timeline
    records = [ActionRecord(
        target_element_id=i, x=1.0, y=1.0, hit_flag=False, error_px=9.0, delay_s=0.1,
        hesitation_s=0.0, rage_taps=0, stress_s=0.2, cognitive_state="calm",
        provocation=0.0, ui_delay_ms=ui_delay_ms, responded=True, contended=False, t_ms=1.0,
        response_ms=response_ms, sent_as=sent_as) for i in ids]
    return plot_timeline(StressTimeline("r", records=records),
                         {"x": 50, "y": 50, "width": 20, "height": 20})


def _lower_panel(*ids, **kw):
    return _figure(*ids, **kw).axes[1]


def test_the_figure_of_a_replay_says_the_same():
    def words(sent_as):
        lower = _lower_panel("A", sent_as=sent_as)
        return lower.get_title() + " | " + lower.get_legend().get_texts()[0].get_text()

    assert "went to the middle" in words("centre") and "aimed beside" in words("centre")
    assert words("") == " | missed the target (1)"


def test_the_figure_draws_a_button_only_if_all_taps_were_meant_for_it():
    assert len(_lower_panel("A", "A").patches) == 1
    assert len(_lower_panel("A", "B").patches) == 0


def test_the_figure_has_the_top_of_the_screen_at_the_top():
    assert _lower_panel("A").yaxis_inverted()


def test_a_freeze_is_drawn_and_not_left_as_a_gap():
    """A frozen app has no first response, only the time until it was done."""
    response = _figure("A", ui_delay_ms=None, response_ms=2640.0).axes[2]
    assert [bar.get_height() for bar in response.patches] == [2640.0]
    assert not _figure("A").axes[2].patches          # nothing measured, nothing drawn
