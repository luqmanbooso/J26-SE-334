"""The frame-statistics probe.

Replaces hierarchy-change timing, which real hardware showed to be unusable:
a uiautomator dump costs ~2.4 s on a mid-range phone against ~44 ms for
dumpsys gfxinfo, so the old instrument was twenty times coarser than the
latency it was trying to measure.
"""
import math

import pytest

from bridge.fault_monitor import ANR, CRASH, Fault
from bridge.frame_probe import (FROZEN, JANK, MISSED, QUIET, SLOW_FRAMES,
                                SLOW_RESPONSE, SMOOTH, FrameObservation,
                                FrameProbe, FrameStats, HealthBaseline)
from simulation.fake_phone import (ENDLESS, HEALTHY, NOTHING_THERE,
                                   FakePhone, Reaction)

GFXINFO = """
Applications Graphics Acceleration Info:
Total frames rendered: 1162
Janky frames: 57 (4.91%)
Janky frames (legacy): 50 (4.30%)
50th percentile: 11ms
90th percentile: 14ms
95th percentile: 17ms
99th percentile: 73ms
Number Missed Vsync: 20
Number High input latency: 780
Number Slow UI thread: 26
"""


def on(reaction, landed=True, **kw):
    """One tap on an app that reacts as told. Returns (probe, observation)."""
    phone = FakePhone(reaction)
    probe = FrameProbe(phone, "com.example", clock=phone.clock, sleep=phone.sleep, **kw)
    return probe, act(probe, phone, landed)


def act(probe, phone, landed=True):
    probe.read_signature()
    start = phone.now
    phone.tap(100, 100)
    probe.note_action(landed=landed, input_s=phone.now - start)
    return probe.observe()


def seen(**kw):
    """An observation as if measured, healthy unless told otherwise."""
    base = dict(frames=40, janky=0, jank_pct=0.0, p95_ms=16.0, high_input_delta=0,
                elapsed_s=0.4, read_cost_s=0.05, stalled=False, p99_ms=16.0,
                first_frame_s=0.1, response_s=0.4)
    return FrameObservation(**{**base, **kw})


def judge(**kw):
    probe = FrameProbe(FakePhone(), "com.example")
    return probe.provocation(seen(**kw)), probe.last_signal


# --- parsing ----------------------------------------------------------------

def test_parses_the_platform_counters():
    s = FrameStats.parse(GFXINFO)
    assert (s.total_frames, s.janky_frames, s.high_input_latency) == (1162, 57, 780)
    assert (s.p50_ms, s.p90_ms, s.p95_ms, s.p99_ms) == (11.0, 14.0, 17.0, 73.0)


@pytest.mark.parametrize("text", ["", None, "no counters here"])
def test_unparseable_output_yields_zeros_rather_than_raising(text):
    assert FrameStats.parse(text).total_frames == 0


# --- one window -------------------------------------------------------------

def test_the_window_covers_the_whole_reaction_not_one_read():
    """The app draws for 0.3 s, which takes several reads to see."""
    _, o = on(HEALTHY)
    assert 15 <= o.frames <= 18 and o.settled
    assert o.response_s == pytest.approx(0.3, abs=0.2)


def test_frames_drawn_before_the_tap_are_not_counted():
    phone = FakePhone(HEALTHY)
    probe = FrameProbe(phone, "com.example", clock=phone.clock, sleep=phone.sleep)
    phone.tap(1, 1)
    phone.sleep(5.0)
    phone.reaction = NOTHING_THERE
    assert act(probe, phone).frames == 0


def test_a_jank_ratio_from_too_few_frames_is_not_trusted():
    """One janky frame out of two is not a 50% jank rate; it is no sample."""
    _, o = on(Reaction(draws_s=0.05, jank=0.5))
    assert 0 < o.frames < FrameProbe.MIN_FRAMES_FOR_JANK
    assert o.jank_pct == 0.0


def test_a_late_first_frame_is_timed_as_a_late_response():
    _, o = on(Reaction(blocked_s=2.0))
    assert o.first_frame_s == pytest.approx(2.0, abs=0.25)
    assert o.response_s >= 2.0


def test_a_spinner_counts_until_it_stops():
    _, o = on(Reaction(draws_s=3.0))
    assert o.first_frame_s < 0.3
    assert o.response_s == pytest.approx(3.0, abs=0.25)


def test_a_block_inside_the_tap_itself_is_still_seen():
    """`input tap` returns only after the app handled the event, so by the time
    the window is read the frames are already there."""
    phone = FakePhone(HEALTHY)
    probe = FrameProbe(phone, "com.example", clock=phone.clock, sleep=phone.sleep)
    act(probe, phone)                                    # learns the usual cost
    phone.reaction = Reaction(blocked_s=2.0, waits_for_input=True)
    assert act(probe, phone).response_s >= 2.0


def test_the_empty_histogram_sentinel_is_not_reported_as_a_latency():
    """With no frames rendered, gfxinfo fills every percentile with 4950 ms.
    That is an empty-set marker, not something anyone measured."""
    _, o = on(NOTHING_THERE)
    assert o.stalled and o.ui_delay_ms is None and o.worst_frame_ms == 0.0
    assert o.p95_ms == 4950.0          # raw reading preserved


def test_the_read_cost_is_recorded():
    assert on(HEALTHY)[1].read_cost_s > 0


# --- what counts as evidence -------------------------------------------------

def test_a_healthy_reaction_does_not_provoke():
    probe, o = on(HEALTHY)
    assert probe.provocation(o) == 0.0 and probe.last_signal == SMOOTH


def test_a_control_that_shows_nothing_is_not_a_frozen_app():
    probe, o = on(NOTHING_THERE)
    assert o.stalled and o.alive_s is not None
    assert probe.provocation(o) is None and probe.last_signal == QUIET


def test_ten_such_controls_in_a_row_are_still_not_a_frozen_app():
    """The longest run of them in a recorded crawl of a healthy app."""
    phone = FakePhone(NOTHING_THERE)
    probe = FrameProbe(phone, "com.example", clock=phone.clock, sleep=phone.sleep)
    assert [probe.provocation(act(probe, phone)) for _ in range(10)] == [None] * 10


def test_a_missed_tap_says_nothing_about_the_app():
    probe, o = on(NOTHING_THERE, landed=False)
    assert probe.provocation(o) is None and probe.last_signal == MISSED
    assert o.elapsed_s < 1.0                    # and is not waited on for long


def test_a_frozen_app_is_seen_even_through_a_missed_tap():
    probe, o = on(Reaction(blocked_s=3.0, draws_s=0.0), landed=False)
    assert probe.provocation(o) > 0.5 and probe.last_signal == FROZEN


def test_a_blocked_app_that_draws_nothing_is_frozen():
    probe, o = on(Reaction(blocked_s=4.0, draws_s=0.0))
    assert o.stalled and o.response_s >= 4.0
    assert probe.provocation(o) > 0.8 and probe.last_signal == FROZEN


@pytest.mark.parametrize("stops_process", [False, True])
@pytest.mark.parametrize("blocked_s", [1.5, 2.0, 2.5, 3.0, 4.0, 8.0])
def test_a_block_is_seen_whatever_its_length(blocked_s, stops_process):
    """Including one that ends just as the probe stops waiting, and one that
    hangs the frame read itself, as a stopped process did on the emulator."""
    for draws_s in (0.0, 0.3):
        probe, o = on(Reaction(blocked_s=blocked_s, draws_s=draws_s,
                               stops_process=stops_process))
        assert o.response_s == pytest.approx(blocked_s, abs=0.45)
        assert probe.provocation(o) > 0.35


def test_freezing_again_is_fully_provoking():
    phone = FakePhone(Reaction(blocked_s=3.0, draws_s=0.0))
    probe = FrameProbe(phone, "com.example", clock=phone.clock, sleep=phone.sleep)
    first, second = (probe.provocation(act(probe, phone)) for _ in range(2))
    assert 0.0 < first < 1.0 and second == 1.0


@pytest.mark.parametrize("kind", [CRASH, ANR])
def test_a_logged_fault_is_fully_provoking_even_after_a_miss(kind):
    fault = Fault(kind, "com.example", "detail", 1.0)

    class Log:
        started = True
        def poll(self): return [fault]

    probe, o = on(NOTHING_THERE, landed=False, faults=Log())
    assert o.faults == (fault,)
    assert probe.provocation(o) == 1.0 and probe.last_signal == kind


# --- how much it provokes ----------------------------------------------------

def test_provocation_follows_the_published_curve():
    """0 at the shortest delay Yu et al. tested, 1 at the edge of tolerance,
    logarithmic between them."""
    assert judge(response_s=0.5)[0] == 0.0
    assert judge(response_s=5.5)[0] == pytest.approx(1.0)
    assert judge(response_s=9.0)[0] == 1.0
    middle = math.sqrt(0.5 * 5.5)
    assert judge(response_s=middle)[0] == pytest.approx(0.5)
    assert judge(response_s=middle)[1] == SLOW_RESPONSE


def test_slow_frames_provoke_up_to_androids_frozen_frame():
    rising = [judge(p99_ms=ms)[0] for ms in (100, 200, 400, 700, 900)]
    assert rising == sorted(rising)
    assert rising[0] == 0.0 and rising[-2:] == [1.0, 1.0]
    assert judge(p99_ms=400)[1] == SLOW_FRAMES


def test_one_very_slow_frame_is_seen_even_when_p95_is_fine():
    assert judge(p95_ms=16.0, p99_ms=650.0)[0] > 0.9


def test_jank_provokes_only_above_what_is_healthy():
    assert judge(jank_pct=0.30)[0] == 0.0
    assert judge(jank_pct=0.65) == (pytest.approx(0.5), JANK)
    assert judge(jank_pct=1.0)[0] == 1.0


@pytest.mark.parametrize("ms,jank,wait", [(16.0, 0.0, 0.1), (100.0, 0.05, 2.0),
                                          (5000.0, 0.9, 60.0)])
def test_provocation_is_always_a_valid_stress_input(ms, jank, wait):
    v, _ = judge(p95_ms=ms, p99_ms=ms, jank_pct=jank, response_s=wait)
    assert 0.0 <= v <= 1.0


# --- the healthy floor -------------------------------------------------------

def healthy_run(reaction, n=20, **kw):
    phone = FakePhone(reaction)
    probe = FrameProbe(phone, "com.example", clock=phone.clock, sleep=phone.sleep, **kw)
    return [act(probe, phone) for _ in range(n)]


def test_an_app_judged_by_its_own_baseline_does_not_provoke():
    """A slow phone: every tap takes 0.9 s to settle and 45% of frames are late."""
    slow_phone = Reaction(draws_s=0.9, jank=0.45, worst_ms=180.0)
    baseline = HealthBaseline.from_observations(healthy_run(slow_phone))
    probe, o = on(slow_phone)
    assert probe.provocation(o) > 0.0                    # default floors: unfair
    probe, o = on(slow_phone, baseline=baseline)
    assert probe.provocation(o) == 0.0                   # its own floors: healthy


def test_an_endlessly_animated_app_is_not_slow_by_design():
    carousel = Reaction(draws_s=ENDLESS)
    baseline = HealthBaseline.from_observations(healthy_run(carousel))
    assert baseline.settles is False
    probe, o = on(carousel, baseline=baseline)
    assert probe.provocation(o) == 0.0
    assert o.elapsed_s < 1.0                             # and it is not waited for


def test_a_screen_that_never_settles_is_fully_provoking_when_the_app_normally_does():
    probe, o = on(Reaction(draws_s=ENDLESS))
    assert not o.settled and probe.provocation(o) == 1.0


def test_a_baseline_needs_enough_reactions():
    with pytest.raises(ValueError, match="only 0 windows"):
        HealthBaseline.from_observations(healthy_run(NOTHING_THERE))


def test_a_baseline_survives_being_saved(tmp_path):
    baseline = HealthBaseline.from_observations(healthy_run(HEALTHY))
    path = baseline.write_json(tmp_path / "b.json", package="com.example")
    assert HealthBaseline.read_json(path) == baseline
