"""The shared ADB connection, but a phone that has gone ends the run.

`common.adb` returns whatever a command printed and leaves it to the caller to
notice that it failed. C2 did not: with the cable out, a tap that went nowhere
was recorded as a hit and the empty frame statistics as a quiet app, so a run
carried on and wrote down things that never happened.
"""
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from common.adb import AdbDevice, NoDeviceError  # noqa: E402

_GONE = re.compile(r"no devices/emulators found|device '[^']*' not found|device offline"
                   r"|device unauthorized|device still (?:connecting|authorizing)"
                   r"|error: closed|protocol fault", re.I)
CUT_OFF = 255       # adb's exit code when the line drops during a command


class PhoneGone(BaseException):
    """The phone is no longer there, so nothing measured from here on is real.

    Not an `Exception`, for the reason KeyboardInterrupt is not: the engine
    forgives a failed screenshot or an unreadable screen in many places, and
    none of those must forgive this.
    """


def is_gone(code, out, err):
    """Did this command fail because of the connection, not on the phone?"""
    if code == 0:
        return False
    return bool(_GONE.search(err or "")) or (
        code == CUT_OFF and not (out or "").strip() and not (err or "").strip())


class CheckedDevice(AdbDevice):
    """`AdbDevice` whose every command raises `PhoneGone` if the phone is not there."""

    def run(self, *args, **kw):
        try:
            done = super().run(*args, **kw)
        except subprocess.CalledProcessError as exc:        # check=True
            if is_gone(exc.returncode, exc.stdout, exc.stderr):
                raise PhoneGone(self._what(args)) from exc
            raise
        except subprocess.TimeoutExpired as exc:
            if not self.is_connected():
                raise PhoneGone(self._what(args)) from exc
            raise
        if is_gone(done.returncode, done.stdout, done.stderr):
            raise PhoneGone(self._what(args))
        return done

    def dump_hierarchy(self, *args, **kw):
        return self._read(super().dump_hierarchy, *args, **kw)

    def screencap(self, *args, **kw):
        return self._read(super().screencap, *args, **kw)

    def _read(self, read, *args, **kw):
        """These two retry by themselves, and reading twice does no harm, so only
        a phone that is still away after the last try counts as gone."""
        try:
            return read(*args, **kw)
        except NoDeviceError as exc:
            if self.is_connected():
                raise                       # there, but the screen was unreadable
            raise PhoneGone("reading the screen") from exc

    @staticmethod
    def _what(args):
        """The command without its values: they can hold text typed into a form."""
        return "adb " + " ".join(str(a) for a in args[:3])

    def wait_until_back(self, timeout_s=120.0, every_s=2.0, clock=time.monotonic,
                        sleep=time.sleep):
        """Wait for the phone to be attached again; False if it stays away."""
        end = clock() + timeout_s
        while not self.is_connected():
            if clock() >= end:
                return False
            sleep(every_s)
        return True


__all__ = ["CheckedDevice", "NoDeviceError", "PhoneGone", "is_gone"]
