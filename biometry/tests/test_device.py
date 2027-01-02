"""The two adapters that put a real phone behind the engine's callables."""
from bridge.device import (AdbDispatcher, foreground_activity, live_probe,
                           wait_until_usable, warn_if_disturbed)


class FakeBridge:
    def __init__(self):
        self.taps = []
        self.dumps = 0

    def execute_tap(self, x, y, pre_delay=0.0):
        self.taps.append((x, y, pre_delay))

    def dump_ui_hierarchy(self):
        self.dumps += 1
        import xml.etree.ElementTree as ET
        return ET.fromstring(f'<hierarchy><node bounds="[0,0][{self.dumps},1]"/></hierarchy>')


def test_the_dispatcher_forwards_the_touch_to_the_bridge():
    bridge = FakeBridge()
    AdbDispatcher(bridge)(123.4, 567.8, 0.25)
    assert bridge.taps == [(123.4, 567.8, 0.25)]


def test_the_dispatcher_counts_what_it_sent():
    bridge = FakeBridge()
    dispatch = AdbDispatcher(bridge)
    for _ in range(4):
        dispatch(1.0, 2.0)
    assert dispatch.dispatched == 4


def test_a_live_probe_reads_the_screen_through_the_bridge():
    bridge = FakeBridge()
    probe = live_probe(bridge, timeout=0.1, poll_interval=0.01)
    first = probe.read_signature()
    assert bridge.dumps == 1
    assert first != probe.read_signature()  # the fake screen changes every dump


def test_a_signature_is_a_stable_digest_of_the_screen():
    """Two reads of an unchanged screen must agree, or everything reads as a change."""
    import xml.etree.ElementTree as ET

    from bridge.latency_probe import hierarchy_signature

    class StillBridge:
        def dump_ui_hierarchy(self):
            return ET.fromstring('<hierarchy><node bounds="[0,0][10,10]"/></hierarchy>')

    bridge = StillBridge()
    assert hierarchy_signature(bridge) == hierarchy_signature(bridge)


class StartingApp:
    """An app coming up: each look at the screen shows the next (page, buttons)."""

    def __init__(self, *looks):
        self.looks, self.now, self.device = list(looks), None, self

    def shell(self, *args):
        self.now = self.looks.pop(0) if len(self.looks) > 1 else self.looks[0]
        return f"  mCurrentFocus=Window{{1 u0 {self.now[0]}}}\n"

    def dump_ui_hierarchy(self):
        import xml.etree.ElementTree as ET
        button = ('<node clickable="true" enabled="true" text="Go" class="android.widget.Button"'
                  ' bounds="[100,100][400,220]"/>')
        return ET.fromstring(f"<hierarchy>{button * self.now[1]}</hierarchy>")


def _wait(app, timeout_s=30.0):
    now = [0.0]
    ok = wait_until_usable(app, "com.app", timeout_s, clock=lambda: now[0],
                           sleep=lambda s: now.__setitem__(0, now[0] + s))
    return ok, now[0]


def test_waiting_ends_on_the_first_page_with_a_button_not_on_the_splash_screen():
    app = StartingApp(("com.home/com.home.Launcher", 1), ("com.app/com.app.Splash", 0),
                      ("com.app/com.app.Splash", 1), ("com.app/com.app.Main", 1),
                      ("com.app/com.app.Main", 1), ("com.app/com.app.Late", 1))
    assert _wait(app)[0] and app.now[0] == "com.app/com.app.Main"


def test_waiting_gives_up_when_the_app_never_shows_a_button():
    assert _wait(StartingApp(("com.app/com.app.Splash", 0)), 5.0) == (False, 5.0)


def test_a_page_has_one_name_however_android_writes_it():
    short, long = StartingApp(("com.app/.Main", 1)), StartingApp(("com.app/com.app.Main", 1))
    assert foreground_activity(short) == foreground_activity(long) == "com.app/com.app.Main"


def test_messages_that_can_pop_up_are_announced(capsys):
    class Phone:
        def __init__(self, zen): self.zen = zen
        def shell(self, *_): return self.zen

    assert warn_if_disturbed(Phone("0\n")) is True
    assert "Do Not Disturb is off" in capsys.readouterr().out
    assert not any(warn_if_disturbed(Phone(z)) for z in ("1\n", "2", "null", "", None))
    assert capsys.readouterr().out == ""
