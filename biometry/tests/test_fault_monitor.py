"""Crash and ANR detection from Android's event log.

Both lines are copied from an API-34 emulator: the crash after `am crash`, the
ANR from tapping an app whose process had been stopped (its reason shortened).
"""
from bridge.fault_monitor import ANR, CRASH, FaultMonitor, parse_events

CLOCK = "com.google.android.deskclock"
CRASH_LINE = ("         1798460633.722   561  2128 I am_crash: [4788,0,"
              "com.google.android.deskclock,820756037,"
              "android.app.RemoteServiceException$CrashedByAdbException,"
              "shell-induced crash,ActivityThread.java,2090,0]")
DIED_LINE = ("         1798460634.306   561  1107 I am_proc_died: "
             "[0,4788,com.google.android.deskclock,200,2]")
ANR_LINE = ("         1798460718.430   561  6068 I am_anr  : [0,3462,"
            "com.google.android.dialer,552320581,Input dispatching timed out "
            "(server is not responding. Waited 5001ms for "
            "MotionEvent(deviceId=-1, source=TOUCHSCREEN))]")


class LogDevice:
    def __init__(self, log="", now="1798460600"):
        self.log, self.now, self.commands = log, now, []

    def shell(self, *args):
        self.commands.append(args)
        return self.now if args[0] == "date" else self.log


def started(log="", **kw):
    device = LogDevice(log, **kw)
    monitor = FaultMonitor(device, CLOCK)
    monitor.start()
    return monitor, device


def test_a_crash_is_reported_with_its_exception():
    [fault] = parse_events(CRASH_LINE)
    assert fault.kind == CRASH and fault.process == CLOCK
    assert fault.detail == "android.app.RemoteServiceException$CrashedByAdbException"


def test_an_anr_keeps_its_whole_reason_even_with_commas():
    [fault] = parse_events(ANR_LINE)
    assert fault.kind == ANR and fault.process == "com.google.android.dialer"
    assert fault.detail.startswith("Input dispatching timed out")
    assert fault.detail.endswith("source=TOUCHSCREEN))")


def test_other_log_lines_and_junk_are_ignored():
    assert parse_events("\n".join([DIED_LINE, "--------- beginning of events", ""])) == []
    assert parse_events(None) == []
    assert parse_events("1798460633.722 1 1 I am_crash: [4788,0]") == []


def test_each_fault_is_reported_once():
    monitor, _ = started(CRASH_LINE)
    assert [f.kind for f in monitor.poll()] == [CRASH]
    assert monitor.poll() == []


def test_a_second_fault_in_the_same_millisecond_is_not_lost():
    monitor, device = started(CRASH_LINE)
    monitor.poll()
    device.log = CRASH_LINE + "\n" + CRASH_LINE.replace("4788", "4790").replace(
        "CrashedByAdbException", "OtherException")
    assert len(monitor.poll()) == 1


def test_faults_from_before_the_run_do_not_count():
    monitor, _ = started(CRASH_LINE, now="1798460999")
    assert monitor.poll() == []


def test_other_apps_do_not_count_but_own_subprocesses_do():
    other = CRASH_LINE.replace(CLOCK, "com.example.other")
    lookalike = CRASH_LINE.replace(CLOCK, CLOCK + "2")
    own = CRASH_LINE.replace(CLOCK, CLOCK + ":remote")
    monitor, _ = started("\n".join([other, lookalike, own]))
    assert [f.process for f in monitor.poll()] == [CLOCK + ":remote"]


def test_the_first_poll_only_marks_the_starting_point():
    monitor = FaultMonitor(LogDevice(CRASH_LINE), CLOCK)
    assert monitor.poll() == []


def test_an_unreadable_clock_does_not_break_the_run():
    monitor, _ = started(CRASH_LINE, now="date: not found")
    assert [f.kind for f in monitor.poll()] == [CRASH]
