"""Scrolling: the explorer reaches what is below the fold, and replay repeats it.

A fake app with a list longer than the screen stands behind the real explorer,
controller, parser and signature. The list moves by what the finger moved, less
the few pixels Android ignores at the start of a drag, as a phone's does.
"""
import xml.etree.ElementTree as ET

import pytest

from bridge.hierarchy import parse_hierarchy, scroll_view
from engine.controller import AdaptiveFeedbackController
from engine.explorer import AppExplorer
from engine.replay import ReplayEngine
from engine.scrolling import ScrollMemory
from models.cognitive import StaticStress
from simulation.simulator import BiometricSimulator

PKG, TOP, BOTTOM, ROW, SLOP = "com.fake.app", 300, 2100, 200, 21


def _node(label, rid, box, clickable=True, cls="android.widget.Button", inner="", scroll=False):
    return ('<node class="{}" package="{}" resource-id="{}" text="{}" content-desc="" '
            'clickable="{}" scrollable="{}" bounds="[{},{}][{},{}]">{}</node>').format(
        cls, PKG, rid, label, str(clickable).lower(), str(scroll).lower(), *box, inner)


class ListApp:
    """A title button, a list of `rows`, and a bottom bar. Rows in `opens` lead
    to a small detail screen; `forgets` puts the list back on top after Back."""

    def __init__(self, rows=20, opens=(), forgets=False, cls="android.widget.ScrollView",
                 moves=True, endless=False):
        self.rows, self.opens, self.forgets = rows, set(opens), forgets
        self.cls, self.moves, self.endless = cls, moves, endless
        self.offset, self.detail, self.out = 0, None, False
        self.tapped, self.swiped, self.relaunches = [], 0, 0
        self.swipe_hook = None
        self.nested = False      # reports an inner scroll area once it has moved
        self.slack = 0           # px this app's list moves less than the last one's

    def _boxes(self):
        for i in range(self.rows if not self.endless else self.offset // ROW + 12):
            y = TOP + i * ROW - self.offset
            y1, y2 = max(TOP, y), min(BOTTOM, y + ROW)
            if y2 > y1:
                yield "Row {}".format(i), (0, y1, 1080, y2)

    def _controls(self):
        if self.detail:
            return [("Detail of " + self.detail, (300, 900, 700, 1050))]
        return ([("Title", (300, 100, 700, 250))] + list(self._boxes())
                + [("Tab", (300, 2200, 700, 2350))])

    def dump(self):
        if self.detail:
            inner = _node(*self._detail_node())
        else:
            rows = "".join(_node(n, "row", b) for n, b in self._boxes())
            inner = (_node("Title", "title", (300, 100, 700, 250))
                     + _node("", "inner" if self.nested and self.offset else "list",
                             (0, TOP, 1080, BOTTOM), False, self.cls, rows, True)
                     + _node("Tab", "tab", (300, 2200, 700, 2350)))
        return ET.fromstring('<hierarchy>' + _node(
            "", "", (0, 0, 1080, 2400), False, "android.widget.FrameLayout", inner)
            + '</hierarchy>')

    def _detail_node(self):
        (label, box), = self._controls()
        return label, "detail", box

    def __call__(self, x, y, pre_delay=0.0):
        hits = [n for n, (x1, y1, x2, y2) in self._controls() if x1 <= x < x2 and y1 <= y < y2]
        name = hits[0] if hits else None
        self.tapped.append(name)
        if name in self.opens:
            self.detail = name

    def swipe(self, path, duration_s, pre_delay=0.0):
        self.swiped += 1
        if self.swipe_hook and self.swipe_hook(self):
            return "curve"
        travel = path[0][1] - path[-1][1]
        travel = max(0, abs(travel) - SLOP - self.slack) * (1 if travel > 0 else -1)
        if self.moves and not self.detail:
            end = 10 ** 9 if self.endless else max(0, self.rows * ROW - (BOTTOM - TOP))
            self.offset = int(min(end, max(0, self.offset + travel)))
        return "curve"

    def back(self):
        if self.detail:
            self.detail = None
            if self.forgets:
                self.offset = 0
        else:
            self.out = True

    def relaunch(self):
        self.offset, self.detail, self.out = 0, None, False
        self.relaunches += 1

    def package(self):
        return "launcher" if self.out else PKG


class Probe:
    class Seen:
        ui_delay_ms, changed, contended = 12.0, True, False

    def read_signature(self): return None
    def observe(self, before=None): return self.Seen()
    def provocation(self, observation): return 0.0


def controller(app, stress=0.0, seed=7):
    return AdaptiveFeedbackController(BiometricSimulator(seed=seed), StaticStress(stress),
                                      Probe(), app, land_taps=True)


def explorer(app, stress=0.0, seed=7, **kw):
    kw = {"max_actions": 300, **kw}
    return AppExplorer(controller(app, stress, seed), app.dump, app.back,
                       current_package=app.package, app_package=PKG, relaunch=app.relaunch,
                       settle_s=0.0, sleep=lambda s: None, **kw)


def names(n):
    return ["Row {}".format(i) for i in range(n)]


def test_every_row_below_the_fold_is_tapped_exactly_once():
    app = ListApp(rows=20)
    result = explorer(app).run()
    assert sorted(app.tapped) == sorted(names(20) + ["Title", "Tab"])
    assert result.screens_discovered == 1 and result.screens_exhausted == 1
    assert result.swipes == app.swiped > 0
    assert result.actions == 22 + result.swipes
    assert result.stop_reason.startswith("exhausted")


@pytest.mark.parametrize("seed", range(6))
def test_a_stressed_hand_still_covers_the_list(seed):
    """Short, early-released and overshooting swipes move it unevenly."""
    app = ListApp(rows=20)
    result = explorer(app, stress=0.9, seed=seed).run()
    chosen = [r.target_element_id for r in result.timeline.records if r.gesture == "tap"]
    assert sorted(chosen) == sorted(names(20) + ["Title", "Tab"])   # rage taps aside


@pytest.mark.parametrize("forgets", [False, True])
def test_a_screen_opened_from_a_low_row_is_explored_and_returned_from(forgets):
    app = ListApp(rows=20, opens=["Row 2", "Row 15"], forgets=forgets)
    result = explorer(app).run()
    # The two detail screens look alike, so the second is not explored again.
    assert sorted(app.tapped) == sorted(names(20) + ["Title", "Tab", "Detail of Row 2"])
    assert app.relaunches == 0 and result.screens_exhausted == result.screens_discovered
    assert [t for t in app.tapped if t in names(20)] == names(20)     # still once each


def test_a_list_is_known_by_its_rows_when_its_frame_changes():
    app = ListApp(rows=20)
    app.nested = True
    result = explorer(app).run()
    assert sorted(app.tapped) == sorted(names(20) + ["Title", "Tab"])
    assert not any("something else" in line for line in result.log_lines)


def test_an_endless_feed_stops_at_the_page_limit():
    app = ListApp(endless=True)
    result = explorer(app, max_scroll_pages=2).run()
    assert result.stop_reason.startswith("exhausted")
    assert 2 * (BOTTOM - TOP) <= app.offset <= 3 * (BOTTOM - TOP)


def test_an_area_that_does_not_move_costs_one_swipe():
    app = ListApp(rows=6, moves=False)
    result = explorer(app).run()
    assert app.swiped == 1 and result.screens_exhausted == 1


def test_a_busy_app_gets_a_second_swipe_before_the_list_is_called_finished():
    app = ListApp(rows=20)
    app.swipe_hook = lambda a: a.swiped == 1          # the first one is dropped
    explorer(app, confirm_stay=True, stay_grace_s=0.0).run()
    assert set(names(20)) <= set(app.tapped)


def test_a_list_thrown_too_far_is_brought_back():
    app = ListApp(rows=60)

    def thrown(a):
        if a.swiped == 1:
            a.offset = 3 * (BOTTOM - TOP)
            return True

    app.swipe_hook = thrown
    explorer(app, max_scroll_pages=8).run()
    assert set(names(60)) <= set(app.tapped)


class BouncyApp(ListApp):
    """Its list goes 23 px past the end, and comes back on the next swipe with
    every other row one pixel taller, as on a Galaxy A22 on 2026-12-30."""

    settled = False

    def _boxes(self):
        for name, (x1, y1, x2, y2) in super()._boxes():
            taller = self.settled and y2 < BOTTOM and int(name.split()[1]) % 2
            yield name, (x1, y1, x2, y2 + (1 if taller else 0))

    def swipe(self, path, duration_s, pre_delay=0.0):
        end = self.rows * ROW - (BOTTOM - TOP)
        if self.offset > end:
            self.offset, self.settled = end, True
            self.swiped += 1
            return "curve"
        super().swipe(path, duration_s, pre_delay)
        if self.offset == end:
            self.offset = end + 23
        return "curve"


def test_a_list_that_bounces_at_its_end_is_finished_and_not_tapped_again():
    app = BouncyApp(rows=20)
    result = explorer(app).run()
    assert app.settled
    assert sorted(app.tapped) == sorted(names(20) + ["Title", "Tab"])
    assert result.stop_reason.startswith("exhausted")
    assert "bounced back 23 px" in "\n".join(result.log_lines)
    assert result.swipes == explorer(ListApp(rows=20)).run().swipes      # no extra one


def test_a_list_that_is_replaced_while_scrolling_does_not_keep_the_walk_going():
    app = ListApp(rows=20)

    def refreshed(a):
        if a.swiped == 1:
            a._boxes = lambda: iter([("New {}".format(i), (0, TOP + i * ROW, 1080, TOP + i * ROW + ROW))
                                     for i in range(9)])
            return True

    app.swipe_hook = refreshed
    result = explorer(app).run()
    assert result.stop_reason.startswith("exhausted") and app.swiped <= 3
    assert "New 8" in app.tapped


def test_a_swipe_that_opens_something_else_is_backed_out_of():
    app = ListApp(rows=20)

    def opens(a):
        if a.swiped == 1:
            a.detail = "swipe"
            return True

    app.swipe_hook = opens
    result = explorer(app).run()
    assert app.detail is None and "Row 0" in app.tapped
    assert any("opened something else" in line for line in result.log_lines)


def test_no_scrolling_when_it_is_off_or_the_dispatcher_cannot():
    app = ListApp(rows=20)
    explorer(app, max_scroll_pages=0).run()
    assert app.swiped == 0
    app = ListApp(rows=20)
    e = explorer(app)
    e.controller.dispatch = lambda x, y, d=0.0: app(x, y, d)
    e.run()
    assert app.swiped == 0


def test_the_walk_stops_within_its_budget_of_taps_and_swipes():
    app = ListApp(rows=40)
    assert explorer(app, max_actions=15).run().actions == 15


# --- what counts as a list ----------------------------------------------------

def test_sideways_and_small_areas_are_not_lists():
    assert scroll_view(ListApp().dump()) is not None
    assert scroll_view(ListApp(cls="androidx.viewpager.widget.ViewPager").dump()) is None
    assert scroll_view(ListApp(cls="android.widget.HorizontalScrollView").dump()) is None
    app = ListApp()
    app.detail = "x"
    assert scroll_view(app.dump()) is None


def test_only_what_is_inside_moves_with_the_list():
    root = ListApp().dump()
    inside = {e.element_id for e in scroll_view(root).inside}
    every = {e.element_id for e in parse_hierarchy(root)}
    assert "Row 0" in inside and {"Title", "Tab"} <= every - inside


def test_the_offset_is_read_from_the_screen_not_from_the_finger():
    app, memory = ListApp(rows=30), ScrollMemory()
    assert memory.locate(scroll_view(app.dump())) and memory.offset == 0
    for app.offset in (437, 1311, 902, 0):
        assert memory.locate(scroll_view(app.dump())) and memory.offset == app.offset
    app.offset = 3900
    assert not memory.locate(scroll_view(app.dump()))      # nothing familiar on show


# --- replay ---------------------------------------------------------------------

def _replay(app, plan, stress=0.0, seed=99, **kw):
    c = controller(app, stress, seed)
    return ReplayEngine({"steps": plan}, c, press_back=app.back, relaunch=app.relaunch,
                        raw_tap=app, current_package=app.package, app_package=PKG,
                        settle_s=0.0, sleep=lambda s: None, **kw).run()


def first_touches(app, result):
    """What each tap hit; a rage burst touches the same spot again."""
    touches = iter(app.tapped)
    return [[next(touches) for _ in range(1 + r.rage_taps)][0]
            for r in result.timeline.records if r.gesture == "tap"]


def test_replay_repeats_the_route_with_another_persona():
    mapped = ListApp(rows=20, opens=["Row 15"])
    plan = explorer(mapped).run().plan
    again = ListApp(rows=20, opens=["Row 15"])
    result = _replay(again, plan, stress=0.9)
    assert again.offset == mapped.offset
    assert first_touches(again, result) == mapped.tapped
    assert result.swipes == mapped.swiped and result.taps == len(mapped.tapped)
    assert {r.gesture for r in result.timeline.records} == {"tap", "swipe"}


@pytest.mark.parametrize("slack", [-60, 45, 130])
def test_taps_follow_a_list_that_did_not_scroll_the_same_distance(slack):
    mapped = ListApp(rows=45)
    plan = explorer(mapped).run().plan
    blind, app = ListApp(rows=45), ListApp(rows=45)
    blind.slack = app.slack = slack
    without = _replay(blind, plan)
    result = _replay(app, plan, dump=app.dump)
    assert first_touches(blind, without) != mapped.tapped     # the errors add up
    assert first_touches(app, result) == mapped.tapped and result.drifts == 0


def test_a_row_that_scrolled_out_of_sight_is_skipped_not_guessed():
    target = {"id": "r", "x": 5.0, "y": 2000.0, "width": 10.0, "height": 100.0}
    engine = ReplayEngine({"steps": []}, None, press_back=None)
    step = {"n": 0, "screen_sig": "s", "in_list": True, "target": target}
    engine._list_edges["s"] = (300, 2100)
    engine._shift["s"] = 40
    assert engine._target(step)["y"] == 2040
    engine._shift["s"] = 120                      # only its top 30 px still show
    assert engine._target(step)["y"] == 2085
    engine._shift["s"] = 145
    assert engine._target(step) is None
    assert engine._target({**step, "in_list": False}) is target


def test_replay_stops_rather_than_tap_on_a_list_it_does_not_know():
    plan = explorer(ListApp(rows=20)).run().plan
    app = ListApp(rows=20)
    app._boxes = lambda: iter([("Other {}".format(i), (0, TOP + i * ROW, 1080, TOP + i * ROW + ROW))
                               for i in range(9)])
    before = sum(s["kind"] == "tap" for s in plan[:next(
        i for i, s in enumerate(plan) if s["kind"] == "swipe")])
    result = _replay(app, plan, dump=app.dump)
    assert result.stop_reason.startswith("stopped: the list") and result.taps == before


def test_recovery_scrolls_back_to_where_it_was():
    mapped = ListApp(rows=20)
    plan = explorer(mapped).run().plan
    app = ListApp(rows=20)
    last = max(i for i, s in enumerate(plan) if s["kind"] == "swipe")
    engine = ReplayEngine({"steps": plan}, controller(app), press_back=app.back,
                          relaunch=app.relaunch, raw_tap=app,
                          raw_swipe=lambda path: app.swipe(path, 0.4),
                          settle_s=0.0, sleep=lambda s: None)
    app.offset = 555
    assert engine._fast_forward(last + 1) and app.offset == mapped.offset
    engine.raw_swipe = None
    assert not engine._fast_forward(last + 1)       # never tap on a list left on top


def test_unreadable_screens_are_logged_and_the_walk_goes_on():
    app = ListApp(rows=20)
    good, calls = app.dump, []

    def dump():
        calls.append(1)
        if 12 <= len(calls) < 18:
            raise ValueError("no <hierarchy> element")
        return good()

    app.dump = dump
    result = explorer(app, dump_retries=3).run()
    bad = [r for r in result.timeline.records if r.signal == "inconclusive"]
    assert bad and all("could not be read" in r.note for r in bad)
    assert set(names(20)) <= set(app.tapped)
