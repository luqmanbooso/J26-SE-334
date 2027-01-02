"""A failed `uiautomator dump` must not hand back the previous screen's layout."""

from types import SimpleNamespace

import pytest

import common.adb as adb

OLD = '<hierarchy><node text="previous screen"/></hierarchy>'
NEW = '<hierarchy><node text="screen in front"/></hierarchy>'


class Phone:
    """Keeps the dump file as a phone does: only a successful dump writes it."""

    def __init__(self, failures):
        self.failures = failures
        self.file = OLD

    def run(self, argv, **_):
        command = " ".join(argv)
        if "rm -f" in command:
            self.file = ""
        if "uiautomator dump" in command:
            if self.failures:
                self.failures -= 1
                return SimpleNamespace(stdout="", stderr="ERROR: null root node", returncode=0)
            self.file = NEW
        return SimpleNamespace(stdout=self.file if " cat " in command else "", stderr="", returncode=0)


def device(monkeypatch, failures):
    monkeypatch.setattr(adb.subprocess, "run", Phone(failures).run)
    return adb.AdbDevice(serial="test-stale-dump", verify=False)


def test_a_failed_dump_is_retried(monkeypatch):
    assert device(monkeypatch, failures=7).dump_hierarchy(backoff_s=0) == NEW


def test_a_dump_that_keeps_failing_is_an_error(monkeypatch):
    with pytest.raises(adb.NoDeviceError):
        device(monkeypatch, failures=99).dump_hierarchy(backoff_s=0)
