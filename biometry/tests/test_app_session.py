"""The engine as the group's desktop app uses it, one step at a time."""
import json

import pytest

from bridge.checked_device import PhoneGone
from engine import app_session
from engine.app_session import on_phone, practice
from simulation.fake_phone import FakePhone, Reaction

APP = "com.shop"
SCREEN = """<hierarchy>
  <node bounds="[0,300][1080,2100]" scrollable="true" resource-id="list"/>
  <node bounds="[100,400][500,520]" clickable="true" text="Offers"/>
  <node bounds="[100,600][500,720]" clickable="true" content-desc="Share"/>
  <node bounds="[100,1500][500,1620]" clickable="true" text="Delete account"/>
</hierarchy>"""


class Bridge:
    """A phone showing one page of the shop. The probe's commands go to FakePhone."""

    def __init__(self, screen=SCREEN, density="Physical density: 420"):
        self.phone, self.device, self.device_id = FakePhone(), self, "S1"
        self.screen, self.density, self.zen = screen, density, "1"
        self.page, self.launched, self.swipes, self.gone = f"{APP}/{APP}.Main", 0, [], False

    def shell(self, *args):
        if self.gone:
            raise PhoneGone("adb shell")
        if args == ("wm", "density"):
            return self.density
        if args[:2] == ("dumpsys", "window"):
            return f"mCurrentFocus=Window{{1 u0 {self.page}}}"
        if args[0] == "settings":
            return self.zen
        if args[0] in ("date", "logcat"):
            return ""
        return self.phone.shell(*args)

    def dump_ui_hierarchy(self):
        import xml.etree.ElementTree as ET
        return ET.fromstring(self.screen)

    def press_back(self):
        pass

    def launch_package(self, package):
        self.launched += 1
        self.page = f"{package}/{package}.Main"

    def execute_tap(self, x, y, pre_delay=0.0, touch_s=None):
        self.phone.tap(x, y, pre_delay)

    def execute_swipe(self, path, duration_s, pre_delay=0.0):
        self.swipes.append(path)
        return "curve"


@pytest.fixture
def bridge(monkeypatch):
    bridge = Bridge()
    real = app_session.frame_probe

    def in_virtual_time(device, package, baseline=None):
        probe = real(device, package, baseline)
        probe.clock, probe.sleep = bridge.phone.clock, bridge.phone.sleep
        return probe
    monkeypatch.setattr(app_session, "frame_probe", in_virtual_time)
    return bridge


def session_on(bridge, **kw):
    return on_phone(APP, bridge=bridge, sleep=lambda s: None, **kw)


def test_the_stress_follows_the_app_and_is_not_given_by_the_caller(bridge):
    session = session_on(bridge)
    for _ in range(4):
        calm = session.tap(session.next_target())
    assert session.live and calm.cognitive_state == "calm"
    bridge.phone.reaction = Reaction(blocked_s=3.0)
    for _ in range(8):
        slow = session.tap(session.next_target())
    assert slow.stress_s > calm.stress_s + 0.2 and session.stress >= slow.stress_s - 0.3
    assert slow.signal in ("slow", "frozen") and session.state != "calm"


def test_risky_buttons_are_never_offered(bridge):
    session = session_on(bridge)
    assert {session.next_target().element_id for _ in range(6)} == {"Offers", "Share"}


def test_a_scroll_is_a_real_swipe_and_the_count_goes_on(bridge):
    session = session_on(bridge)
    assert session.next_target().element_id == "Offers"
    record = session.scroll()
    assert record.gesture == "swipe" and len(bridge.swipes) == 1 and len(bridge.swipes[0]) > 2
    assert bridge.swipes[0][0][1] > bridge.swipes[0][-1][1]         # the finger goes up
    assert session.next_target().element_id == "Share"


def test_a_page_without_a_list_is_not_swiped(bridge):
    bridge.screen = SCREEN.replace('scrollable="true"', "")
    assert session_on(bridge).scroll() is None and bridge.swipes == []


def test_the_app_is_brought_to_the_front_if_another_one_is_there(bridge, monkeypatch):
    monkeypatch.setattr(app_session, "wait_until_usable", lambda *a: True)
    bridge.page = "com.launcher/com.launcher.Home"
    session_on(bridge)
    assert bridge.launched == 1


def test_the_app_is_told_when_messages_can_pop_up(bridge):
    assert not session_on(bridge).disturbed
    bridge.zen = "0"
    assert session_on(bridge).disturbed


def test_a_lost_phone_is_an_ordinary_error_for_the_app(bridge):
    session = session_on(bridge)
    target = session.next_target()
    bridge.gone = True
    for step in (session.next_target, lambda: session.tap(target)):
        with pytest.raises(ConnectionError, match="disconnected"):
            step()
    with pytest.raises(ConnectionError, match="disconnected"):
        session_on(bridge)


def test_a_phone_that_hides_its_density_is_refused():
    with pytest.raises(ConnectionError, match="dense"):
        on_phone(APP, bridge=Bridge(density=""))


def test_the_run_is_saved_with_the_trace_for_c4(bridge, tmp_path):
    session = session_on(bridge, profile="rushed", seed=5, run_id="e2e_7")
    session.tap(session.next_target())
    assert (session.actions, session.strength) == (1, "exaggerated")
    session.scroll()
    assert session.actions == 2             # the next tap is the third record
    session.save(tmp_path / "runs" / "e2e")
    timeline = json.loads((tmp_path / "runs" / "e2e_timeline.json").read_text())
    trace = json.loads((tmp_path / "runs" / "e2e_trace.json").read_text())
    assert timeline["persona_id"] == "rushed" and timeline["conditions"]["seed"] == 5
    assert trace["app_package"] == APP and trace["trace_id"] == "e2e_7"
    assert [s["action"] for s in trace["steps"]] == ["tap", "swipe"]


def test_practice_sends_nothing_and_never_reports_a_reaction():
    buttons = [(n, 300.0, 300.0, 200.0, 90.0) for n in ("one", "two")]
    session = practice(buttons, APP, sleep=lambda s: None)
    records = [session.tap(session.next_target()) for _ in range(30)]
    assert not session.live and session.scroll() is None and len(session.buttons()) == 2
    assert {r.target_element_id for r in records} == {"one", "two"}
    assert {(r.provocation, r.signal, r.cognitive_state) for r in records} == {(None, "no phone", "calm")}
    assert "practice" in session.controller.timeline.conditions


def test_a_closed_dialog_is_not_tapped_again(bridge):
    """The dialog and the page behind it have one activity, so only reading the screen tells."""
    page, bridge.screen = bridge.screen, '<hierarchy><node bounds="[700,1000][900,1100]" clickable="true" text="OK"/></hierarchy>'
    session = session_on(bridge)
    ok = session.next_target()
    assert ok.element_id == "OK"
    session.tap(ok)
    bridge.screen = page
    assert {session.next_target().element_id for _ in range(2)} == {"Offers", "Share"}


def test_after_leaving_the_app_the_other_apps_buttons_are_not_taken(bridge, monkeypatch):
    monkeypatch.setattr(app_session, "wait_until_usable", lambda *a: True)
    session, shop = session_on(bridge), bridge.screen
    session.tap(session.next_target())
    bridge.page = "com.browser/com.browser.Main"
    bridge.screen = '<hierarchy><node bounds="[0,0][900,900]" clickable="true" text="Search"/></hierarchy>'
    back = bridge.launch_package

    def launch(package):
        back(package)
        bridge.screen = shop
    bridge.launch_package = launch
    assert session.next_target().element_id == "Share"


def test_a_page_with_nothing_to_tap_is_left_with_back_and_c4_is_told(bridge, tmp_path):
    page = bridge.screen

    def back():
        bridge.screen = page
    bridge.press_back = back
    session = session_on(bridge)
    session.tap(session.next_target())
    bridge.screen = '<hierarchy><node bounds="[500,0][1080,200]" text="Read me"/></hierarchy>'
    session.tap(session.next_target())
    session.save(tmp_path / "run")
    steps = json.loads((tmp_path / "run_trace.json").read_text())["steps"]
    assert [s["action"] for s in steps] == ["tap", "back", "tap"]
    assert "x" not in steps[1] and steps[2]["content_desc"] == "Share"


def test_a_page_that_stays_empty_is_not_waited_for(bridge):
    pressed = []
    bridge.press_back = lambda: pressed.append(1)
    bridge.screen = '<hierarchy><node bounds="[0,0][1080,200]" text="Loading"/></hierarchy>'
    assert session_on(bridge).next_target() is None and pressed == [1]


def test_a_permission_dialog_is_answered_without_restarting_the_app(bridge):
    session, launched = session_on(bridge), bridge.launched
    bridge.page = "com.google.android.permissioncontroller/com.android.permissioncontroller.GrantPermissionsActivity"
    bridge.screen = '<hierarchy><node bounds="[100,900][900,1000]" clickable="true" text="Deny"/></hierarchy>'
    assert session.next_target().element_id == "Deny" and bridge.launched == launched
