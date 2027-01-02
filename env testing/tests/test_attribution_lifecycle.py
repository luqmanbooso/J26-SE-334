"""Attribution of crashes that surface after a lifecycle event (engine v3)."""
from attribution_engine import EnvironmentAttributionEngine
from core.failure_reader import parse_failures, to_attribution_input

T = 1_800_000_000_000
PKG = "org.example.app"


def ev(at_ms, cat, act, **params):
    return {"epoch_ms": T + at_ms, "category": cat, "action": act, "parameters": params, "status": "APPLIED"}


DARK = ev(-40_000, "CONTEXT_THEME", "DARK_MODE_TOGGLED", dark_mode=True)
LEFT = ev(-8_000, "INTERRUPTION_LIFECYCLE", "APP_BACKGROUNDED", duration_sec=0)
BACK = ev(-5_600, "INTERRUPTION_LIFECYCLE", "APP_RESUMED", package=PKG)


def blame(events, **failure):
    f = {"id": "F", "type": "RUNTIMEEXCEPTION", "description": "", "epoch_ms": T, **failure}
    return EnvironmentAttributionEngine("missing.json").correlate([f], events)["attributions"][0]


def test_crash_at_the_step_after_returning_blames_the_lifecycle_event():
    a = blame([DARK, LEFT, BACK], type="ILLEGALSTATEEXCEPTION", description="Fragment X not attached to an activity",
              process_start_ms=T - 30_000)
    assert a["primary_trigger"] == "APP_RESUMED" and a["attribution_basis"] == "latent_lifecycle"
    assert 0.5 < a["confidence"] < 0.89


def test_setting_changed_before_the_process_started_is_ruled_out():
    a = blame([DARK], type="ILLEGALSTATEEXCEPTION", process_start_ms=T - 30_000)
    assert a["primary_trigger"] == EnvironmentAttributionEngine.UNCLASSIFIED


def test_setting_changed_while_the_process_ran_is_kept():
    assert blame([DARK], type="ILLEGALSTATEEXCEPTION", process_start_ms=T - 60_000)["primary_trigger"] == "DARK_MODE_TOGGLED"


def test_generic_exception_is_classified_by_the_stack():
    a = blame([ev(-1_000, "INTERRUPTION_LIFECYCLE", "APP_BACKGROUNDED", duration_sec=0)],
              stack=["android.app.servertransaction.PendingTransactionActions$StopInfo.run(PendingTransactionActions.java:145)"])
    assert a["primary_trigger"] == "APP_BACKGROUNDED"


def test_relaunch_in_the_stack_prefers_the_configuration_change():
    rot = ev(-900, "CONTEXT_ORIENTATION", "ORIENTATION_CHANGED", mode="landscape")
    a = blame([ev(-2_000, "INTERRUPTION_LIFECYCLE", "APP_RESUMED", package=PKG), rot],
              stack=["android.app.ActivityThread.handleRelaunchActivity(ActivityThread.java:5400)"])
    assert a["primary_trigger"] == "ORIENTATION_CHANGED"


def test_latest_event_wins_when_the_stack_does_not_say_which():
    rot = ev(-20_000, "CONTEXT_ORIENTATION", "ORIENTATION_CHANGED", mode="landscape")
    a = blame([rot, LEFT, BACK], description="Fragment X not attached to a context", process_start_ms=T - 60_000)
    assert a["primary_trigger"] == "APP_RESUMED"


def test_generic_exception_without_evidence_stays_unclassified():
    assert blame([LEFT, BACK], stack=["org.example.app.Main.onClick(Main.java:3)"])["primary_trigger"] \
        == EnvironmentAttributionEngine.UNCLASSIFIED


def test_old_lifecycle_event_is_not_blamed_for_a_plain_state_failure():
    old = ev(-30_000, "INTERRUPTION_LIFECYCLE", "APP_RESUMED", package=PKG)
    assert blame([old], type="NULLPOINTEREXCEPTION")["primary_trigger"] == EnvironmentAttributionEngine.UNCLASSIFIED


def test_battery_or_cpu_is_not_blamed_for_a_state_failure():
    cpu = ev(-1_000, "SYSTEM_CPU", "CPU_LOAD_INJECTED", target_cpu_pct=90)
    assert blame([cpu], type="NULLPOINTEREXCEPTION")["primary_trigger"] == EnvironmentAttributionEngine.UNCLASSIFIED


def test_sms_banner_is_not_blamed_for_a_state_failure():
    sms = ev(-1_000, "INTERRUPTION_SMS", "SMS_NOTIFICATION_BANNER", message="hi")
    assert blame([LEFT, BACK, sms], type="ILLEGALSTATEEXCEPTION")["primary_trigger"] == "APP_RESUMED"


def test_network_exception_is_not_read_as_a_lifecycle_failure():
    a = blame([BACK, ev(-500, "NETWORK_DNS", "DNS_RESOLUTION_FAILURE", active=True)], type="UNKNOWNHOSTEXCEPTION",
              stack=["android.app.ActivityThread.handleStopActivity(ActivityThread.java:1)"])
    assert a["primary_trigger"] == "DNS_RESOLUTION_FAILURE"


def test_leaving_is_blamed_when_android_reclaimed_the_app_and_restores_it():
    # The process starts after the user left and crashes before C1 has logged the return.
    a = blame([ev(-4_000, "INTERRUPTION_LIFECYCLE", "APP_BACKGROUNDED", duration_sec=0)],
              stack=["android.app.Activity.performRestoreInstanceState(Activity.java:1)"], process_start_ms=T - 700)
    assert a["primary_trigger"] == "APP_BACKGROUNDED"


def test_reader_collects_stack_causes_and_process_start():
    e = "  1800000000.500  77  77 E AndroidRuntime: "
    crash = "\n".join(e + x for x in (
        "FATAL EXCEPTION: main", f"Process: {PKG}, PID: 77", "java.lang.RuntimeException: Parcelable encountered IOException",
        "\tat android.os.Parcel.writeSerializable(Parcel.java:2113)", "Caused by: java.io.NotSerializableException: a.B",
        "\tat java.io.ObjectOutputStream.writeObject0(ObjectOutputStream.java:1240)"))
    procs = (f"  1799999990.000  500  600 I am_proc_start: [0,77,10161,{PKG},activity,{{x/y}}]\n"
             f"  1799999999.000  500  600 I am_proc_start: [0,78,10161,{PKG},service,{{x/y}}]")
    f = parse_failures(crash, "", PKG, 0, procs)
    assert len(f) == 1 and f[0]["exception"] == "java.lang.RuntimeException"
    assert f[0]["causes"] == ["java.io.NotSerializableException: a.B"] and len(f[0]["stack"]) == 2
    assert f[0]["process_start_ms"] == 1_799_999_990_000
    assert to_attribution_input(f, PKG)[0]["process_start_ms"] == 1_799_999_990_000


RESTORE = ["android.app.Activity.performRestoreInstanceState(Activity.java:1)"]


def test_return_logged_just_before_the_restored_process_starts_is_kept():
    # Amaze #1558: the return was logged 80 ms before Android reported the new process.
    a = blame([DARK, ev(-4_620, "INTERRUPTION_LIFECYCLE", "APP_BACKGROUNDED", duration_sec=0),
               ev(-2_060, "INTERRUPTION_LIFECYCLE", "APP_RESUMED", package=PKG)], stack=RESTORE, process_start_ms=T - 1_980)
    assert a["primary_trigger"] == "APP_RESUMED"


def test_that_return_is_still_kept_when_the_crash_comes_after_the_window():
    a = blame([DARK, LEFT, BACK], stack=RESTORE, process_start_ms=T - 5_500)
    assert a["primary_trigger"] == "APP_RESUMED" and a["attribution_basis"] == "latent_lifecycle"


def test_return_long_before_the_process_started_is_ruled_out():
    a = blame([LEFT, ev(-3_400, "INTERRUPTION_LIFECYCLE", "APP_RESUMED", package=PKG)], stack=RESTORE, process_start_ms=T - 500)
    assert a["primary_trigger"] == EnvironmentAttributionEngine.UNCLASSIFIED


def test_rotation_before_the_restored_process_started_is_still_ruled_out():
    rot = ev(-3_000, "CONTEXT_ORIENTATION", "ORIENTATION_CHANGED", mode="landscape")
    a = blame([rot], stack=RESTORE, process_start_ms=T - 2_900)
    assert a["primary_trigger"] == EnvironmentAttributionEngine.UNCLASSIFIED
