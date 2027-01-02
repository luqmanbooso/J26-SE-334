"""A phone that has gone must end a run, never look like a quiet app."""
import subprocess

import pytest

from bridge import checked_device as cd
from bridge.adb_bridge import ADBBridge
from bridge.device import AdbDispatcher, frame_probe
from engine.controller import AdaptiveFeedbackController
from engine.explorer import AppExplorer
from models.profiles import build_engine

GONE = (1, "", "adb: no devices/emulators found")
CUT = (255, "", "")


@pytest.mark.parametrize("result, gone", [
    (GONE, True), (CUT, True), ((1, "", "error: device 'X1' not found"), True),
    ((1, "", "adb: device offline"), True), ((255, "", "error: closed"), True),
    ((0, "", ""), False), ((0, "", "Warning: device offline once"), False),
    ((1, "", "Error: Activity not started"), False), ((1, "", ""), False),
    ((255, "** Error: bad script", ""), False)])
def test_only_a_lost_connection_counts_as_gone(result, gone):
    assert cd.is_gone(*result) is gone


class Phone(cd.CheckedDevice):
    """Answers every command until `left` runs out, then the cable is out."""

    def __init__(self, monkeypatch, left, then=GONE):
        self.serial, self.adb, self._lock_timeout, self.left, self.then = "X1", "adb", 5, left, then
        self._cache, self._dumps, self.sent = None, 0, []
        monkeypatch.setattr(cd.AdbDevice, "run", lambda _, *a, **k: self._answer(a))
        monkeypatch.setattr(self, "is_connected", lambda: self.left > 0)

    def _answer(self, args):
        self.left -= 1
        self.sent.append(args)
        code, out, err = (0, "", "") if self.left >= 0 else self.then
        return subprocess.CompletedProcess(args, code, out, err)


@pytest.mark.parametrize("then", [GONE, CUT])
def test_a_tap_that_went_nowhere_is_not_recorded_as_a_hit(monkeypatch, then):
    """2026-12-29: the cable was out and the run went on, all hits on a quiet app."""
    phone = Phone(monkeypatch, left=40, then=then)
    simulator, cognitive = build_engine("default", seed=1, px_per_mm=17.7)
    controller = AdaptiveFeedbackController(
        simulator=simulator, cognitive=cognitive, probe=frame_probe(phone, "com.app"),
        dispatch=AdbDispatcher(ADBBridge(device=phone)))
    controller.sleep = lambda s: None
    target = {"x": 500, "y": 900, "width": 200, "height": 120}
    with pytest.raises(cd.PhoneGone):
        for _ in range(100):
            controller.act(target)
    recorded = len(controller.timeline.records)
    taps = sum("input" in a for a in phone.sent[:40])
    assert recorded <= taps


def test_the_engine_cannot_forgive_a_lost_phone():
    assert not issubclass(cd.PhoneGone, Exception)


def test_an_unreadable_screen_is_forgiven_only_while_the_phone_is_there(monkeypatch):
    def unreadable(self, *a, **k):
        raise cd.NoDeviceError("no <hierarchy>")
    monkeypatch.setattr(cd.AdbDevice, "dump_hierarchy", unreadable)
    with pytest.raises(cd.NoDeviceError):
        Phone(monkeypatch, left=1).dump_hierarchy()
    with pytest.raises(cd.PhoneGone):
        Phone(monkeypatch, left=0).dump_hierarchy()


def test_the_error_does_not_repeat_typed_text(monkeypatch):
    with pytest.raises(cd.PhoneGone) as gone:
        Phone(monkeypatch, left=0).run("shell", "input", "text", "secret")
    assert "secret" not in str(gone.value)


def test_waiting_for_the_phone(monkeypatch):
    phone, now = Phone(monkeypatch, left=0), [0.0]

    def sleep(s):
        now[0] += s
        if now[0] >= 6:
            phone.left = 1
    assert phone.wait_until_back(60, clock=lambda: now[0], sleep=sleep) and now[0] == 6
    phone.left, now[0] = 0, 100.0
    assert not phone.wait_until_back(4, clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))


def test_exploring_keeps_what_it_did_before_the_phone_went():
    class Timeline:
        conditions = {}

    class Controller:
        timeline = Timeline()

    def dump():
        raise cd.PhoneGone("reading the screen")
    explorer = AppExplorer(controller=Controller(), dump=dump, press_back=lambda: None,
                           sleep=lambda s: None)
    result = explorer.run()
    assert "disconnected" in result.stop_reason
    assert "disconnected" in Controller.timeline.conditions["stopped_early"]
