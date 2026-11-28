import pytest

from call_transcriber.core.engine import StopRequested, TranscriptionResult
from call_transcriber.core.speedcheck import (
    SpeedCheckCancelled,
    SpeedResult,
    candidate_threads,
    recommend,
    run_speed_check,
)


# --- which core counts to try -------------------------------------------------------------------

@pytest.mark.parametrize("cpus, expected", [
    (10, [2, 4, 5, 8, 10]),
    (16, [2, 4, 8, 14, 16]),
    (8, [2, 4, 6, 8]),
    (6, [2, 3, 4, 6]),
    (4, [2, 4]),
    (3, [1, 2, 3]),
    (2, [1, 2]),
    (1, [1]),
])
def test_tries_a_few_core_counts_up_to_all_of_them(cpus, expected):
    assert candidate_threads(cpus) == expected


def test_an_unknown_core_count_is_treated_as_four():
    assert candidate_threads(None) == [2, 4]


# --- the recommendation -------------------------------------------------------------------------

def r(threads, seconds):
    return SpeedResult(threads=threads, seconds=seconds, audio_seconds=60.0)


def test_recommends_the_fastest():
    assert recommend([r(2, 30), r(4, 18), r(6, 13), r(8, 10)]) == 8
    assert recommend([r(2, 14), r(4, 8.2), r(6, 7.9), r(8, 8.4)]) == 6


def test_a_tie_goes_to_fewer_cores():
    assert recommend([r(2, 10.0), r(4, 10.0)]) == 2


def test_speed_figures_for_staff():
    result = SpeedResult(threads=4, seconds=7.5, audio_seconds=60.0)
    assert result.times_real_time == pytest.approx(8.0)
    assert result.seconds_per_five_minutes == pytest.approx(37.5)


# --- running the check --------------------------------------------------------------------------

class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class FakeEngine:
    """Takes a set time per thread count; counts its runs and whether it was closed."""

    seconds = {2: 20.0, 4: 10.0, 6: 9.8, 8: 10.5}

    def __init__(self, clock, threads, log):
        self.clock, self.threads, self.log = clock, threads, log
        self.runs = 0
        log.append(self)

    def transcribe(self, path, should_stop):
        if should_stop():
            raise StopRequested()
        self.runs += 1
        if self.runs == 2:  # the first run is the warm-up and is not timed
            self.clock.now += self.seconds[self.threads]
        return TranscriptionResult(60.0, [])

    def close(self):
        self.closed = True


def factory(clock, log):
    return lambda model_dir, model_name, cpu_threads: FakeEngine(clock, cpu_threads, log)


def test_measures_each_core_count_after_a_warm_up(tmp_path):
    clock, engines = FakeClock(), []
    results = run_speed_check(tmp_path, "small.en", [2, 4, 6, 8], engine_factory=factory(clock, engines), clock=clock)
    assert [x.threads for x in results] == [2, 4, 6, 8]
    assert [x.seconds for x in results] == pytest.approx([20.0, 10.0, 9.8, 10.5])
    assert {x.audio_seconds for x in results} == {60.0}
    assert [e.runs for e in engines] == [2, 2, 2, 2]
    assert all(getattr(e, "closed", False) for e in engines)


def test_reports_progress_before_each_core_count(tmp_path):
    clock, seen = FakeClock(), []
    run_speed_check(tmp_path, "small.en", [2, 4], engine_factory=factory(clock, []), clock=clock,
                    progress=lambda i, n, threads: seen.append((i, n, threads)))
    assert seen == [(1, 2, 2), (2, 2, 4)]


def test_cancel_stops_the_check_and_closes_the_engine(tmp_path):
    clock, engines = FakeClock(), []
    calls = {"n": 0}

    def cancel_during_the_second_count():
        calls["n"] += 1
        return len(engines) == 2

    with pytest.raises(SpeedCheckCancelled):
        run_speed_check(tmp_path, "small.en", [2, 4, 6, 8], engine_factory=factory(clock, engines),
                        clock=clock, should_cancel=cancel_during_the_second_count)
    assert len(engines) == 2
    assert all(getattr(e, "closed", False) for e in engines)


@pytest.mark.parametrize("seconds, text", [(37.5, "38 s"), (89, "89 s"), (90, "1 min 30 s"), (150, "2 min 30 s")])
def test_durations_read_naturally(seconds, text):
    from call_transcriber.core.speedcheck import format_duration

    assert format_duration(seconds) == text


def test_several_recordings_at_once_are_timed_together(tmp_path):
    clock, engines = FakeClock(), []
    results = run_speed_check(tmp_path, "small.en", [4, 8], engine_factory=factory(clock, engines), clock=clock,
                              split=lambda cores: (cores // 2, 2))
    assert [e.threads for e in engines] == [2, 2, 2, 2, 2, 2]
    assert all(e.runs == 2 for e in engines) and all(e.closed for e in engines)
    # The fake engines run one after another on the fake clock, 20 s each, so the time per
    # recording comes out at 20 s; real ones overlap, which is what makes it faster.
    assert [x.seconds for x in results] == pytest.approx([20.0, 20.0])
    assert [x.threads for x in results] == [4, 8]
