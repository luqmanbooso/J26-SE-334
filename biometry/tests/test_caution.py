"""C2 must not press what deletes data or spends money."""
import xml.etree.ElementTree as ET
from types import SimpleNamespace

import pytest

from bridge.hierarchy import parse_hierarchy, tappable_targets
from engine.caution import is_risky, leave_alone
from engine.explorer import AppExplorer
from engine.replay import ReplayEngine


@pytest.mark.parametrize("label", [
    "Reset All Progress", "DELETE", "Remove from cart", "Clear history", "Pay now",
    "com.app:id/btn_delete_account", "com.app:id/resetButton", "Buy", "Confirm booking"])
def test_words_that_destroy_data_or_spend_money(label):
    assert is_risky(label)


@pytest.mark.parametrize("label", [
    "Cancel", "Get Started", "C", "Clear", "Payment methods", "Buyer guide", "Presets",
    "Display", "Transferred", "", None, "com.app:id/paypal_logo", "Next"])
def test_words_that_only_look_alike(label):
    assert not is_risky(label)


def _screen(*buttons):
    """The dialog as the toolkit app showed it: (text, x1, y1, x2, y2)."""
    nodes = "".join(
        f'<node clickable="true" enabled="true" text="{t}" class="android.widget.Button"'
        f' bounds="[{a},{b}][{c},{d}]"/>' for t, a, b, c, d in buttons)
    return ET.fromstring(
        f'<hierarchy><node bounds="[0,0][1080,2408]" class="android.widget.FrameLayout">'
        f"{nodes}</node></hierarchy>")


DIALOG = (("Cancel", 260, 1560, 440, 1670), ("Reset All Progress", 470, 1560, 940, 1670))


def test_a_button_next_to_it_is_left_alone_too_and_one_far_away_is_not():
    targets = tappable_targets(parse_hierarchy(_screen(*DIALOG, ("Help", 60, 200, 300, 300))))
    kept, left = leave_alone(targets)
    assert [t.text for t in kept] == ["Help"]
    assert {t.text for t in left} == {"Cancel", "Reset All Progress"}


def _explore(**kw):
    tapped = []
    timeline = SimpleNamespace(records=[], conditions={})

    def act(target):
        tapped.append(target["id"])
        return SimpleNamespace(hit_flag=True, cognitive_state="calm", stress_s=0.0,
                               ui_delay_ms=1.0, signal="smooth")
    explorer = AppExplorer(controller=SimpleNamespace(act=act, timeline=timeline),
                           dump=lambda: _screen(*DIALOG, ("Help", 60, 200, 300, 300)),
                           press_back=lambda: None, sleep=lambda s: None,
                           max_scroll_pages=0, **kw)
    return explorer.run(), tapped


def test_the_explorer_does_not_press_it_and_says_so():
    result, tapped = _explore()
    assert tapped == ["Help"]
    assert set(result.left_alone) == {"Cancel", "Reset All Progress"}
    assert result.to_dict()["left_alone"] == result.left_alone
    assert "Reset All Progress" in _explore(allow_risky=True)[1]


@pytest.mark.parametrize("allow, taps", [(False, 1), (True, 3)])
def test_a_replay_of_an_older_map_stops_before_it(allow, taps):
    done = []
    timeline = SimpleNamespace(records=[], conditions={})
    controller = SimpleNamespace(
        timeline=timeline, act=lambda t: done.append(t) or SimpleNamespace(hit_flag=True))
    steps = [{"n": i, "kind": "tap", "label": label, "target": {
        "id": label, "x": 5, "y": 5, "width": 40, "height": 40}}
        for i, label in enumerate(("Settings", "Reset All Progress", "Home"))]
    result = ReplayEngine({"steps": steps}, controller, press_back=lambda: None,
                          verify=False, verify_activity=False, app_guard=False,
                          sleep=lambda s: None, allow_risky=allow).run()
    assert len(done) == taps and ("Reset All" in result.stop_reason) is not allow
