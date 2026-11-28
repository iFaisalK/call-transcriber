import time

import pytest

from call_transcriber.core.engine import RecordingError, StopRequested, SubprocessTranscriber
from call_transcriber.core.transcript import Segment
from tests.unit.child_fakes import broken_child, fake_child


@pytest.fixture
def engine(tmp_path):
    t = SubprocessTranscriber(tmp_path, "fake.en", child=fake_child)
    yield t
    t.close()


def never():
    return False


def test_transcribes_in_a_separate_process(engine, tmp_path):
    f = tmp_path / "call.wav"
    f.write_bytes(b"x")
    result = engine.transcribe(f, never)
    assert result.duration == 12.5
    assert result.segments == [Segment(0.0, 2.0, "Hello from call.wav.")]
    assert engine.model_name == "fake.en"


def test_stop_kills_the_engine_within_a_second(engine, tmp_path):
    f = tmp_path / "slow.wav"
    f.write_bytes(b"x")
    pressed = []

    def stop_after_half_a_second():
        if not pressed:
            pressed.append(time.monotonic() + 0.5)
        return time.monotonic() > pressed[0]

    with pytest.raises(StopRequested):
        engine.transcribe(f, stop_after_half_a_second)
    assert time.monotonic() - pressed[0] < 1.0
    assert not engine.is_alive()


def test_recording_errors_come_back_as_recording_errors(engine, tmp_path):
    f = tmp_path / "bad.wav"
    f.write_bytes(b"x")
    with pytest.raises(RecordingError, match="Not a valid audio file"):
        engine.transcribe(f, never)


def test_file_system_errors_come_back_as_the_same_kind(engine, tmp_path):
    with pytest.raises(FileNotFoundError):
        engine.transcribe(tmp_path / "missing.wav", never)
    f = tmp_path / "locked.wav"
    f.write_bytes(b"x")
    with pytest.raises(PermissionError):
        engine.transcribe(f, never)


def test_an_engine_crash_fails_that_file_and_the_next_file_still_works(engine, tmp_path):
    crash, good = tmp_path / "crash.wav", tmp_path / "good.wav"
    crash.write_bytes(b"x")
    good.write_bytes(b"x")
    with pytest.raises(RecordingError, match="crashed"):
        engine.transcribe(crash, never)
    assert engine.transcribe(good, never).segments[0].text == "Hello from good.wav."


def test_close_ends_the_engine_process(tmp_path):
    t = SubprocessTranscriber(tmp_path, "fake.en", child=fake_child)
    assert t.is_alive()
    t.close()
    assert not t.is_alive()


def test_a_model_that_fails_to_load_raises_at_start(tmp_path):
    with pytest.raises(RuntimeError, match="model.bin is damaged"):
        SubprocessTranscriber(tmp_path, "fake.en", child=broken_child)


def test_close_when_idle_lets_the_engine_exit_by_itself(tmp_path):
    t = SubprocessTranscriber(tmp_path, "fake.en", child=fake_child)
    proc = t._proc
    t.close()
    assert proc.exitcode == 0  # ended normally, not killed (a kill leaves a negative code)


def test_the_chosen_number_of_cores_reaches_the_engine(tmp_path):
    f = tmp_path / "threads.wav"
    f.write_bytes(b"x")
    t = SubprocessTranscriber(tmp_path, "fake.en", child=fake_child, cpu_threads=6)
    try:
        assert t.transcribe(f, never).segments[0].text == "6 threads"
    finally:
        t.close()


def test_a_new_core_count_reloads_the_engine_before_the_next_file(engine, tmp_path):
    f = tmp_path / "threads.wav"
    f.write_bytes(b"x")
    assert engine.transcribe(f, never).segments[0].text == "4 threads"
    engine.set_cpu_threads(6)
    assert engine.transcribe(f, never).segments[0].text == "6 threads"
    assert engine.cpu_threads == 6


def test_a_core_change_waits_for_the_next_file(engine):
    before = engine._proc.pid
    engine.set_cpu_threads(6)
    assert engine.is_alive() and engine._proc.pid == before


def test_the_same_core_count_keeps_the_running_engine(engine, tmp_path):
    f = tmp_path / "threads.wav"
    f.write_bytes(b"x")
    before = engine._proc.pid
    engine.set_cpu_threads(4)
    engine.transcribe(f, never)
    assert engine._proc.pid == before


# --- start a file and check back later (several engines side by side) ---------------------------------

def finish(engine, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = engine.poll()
        if result is not None:
            return result
        time.sleep(0.02)
    raise AssertionError("no result")


def test_begin_returns_at_once_and_poll_gives_the_result(engine, tmp_path):
    f = tmp_path / "pause-call.wav"
    f.write_bytes(b"x")
    started = time.monotonic()
    engine.begin(f)
    assert time.monotonic() - started < 0.5
    assert engine.busy and engine.poll() is None
    result = finish(engine)
    assert result.segments == [Segment(0.0, 2.0, "Hello from pause-call.wav.")]
    assert not engine.busy


def test_two_engines_work_at_the_same_time(tmp_path):
    engines = [SubprocessTranscriber(tmp_path, "fake.en", child=fake_child) for _ in range(2)]
    try:
        files = []
        for i in range(2):
            files.append(tmp_path / f"pause-{i}.wav")
            files[-1].write_bytes(b"x")
        started = time.monotonic()
        for e, f in zip(engines, files):
            e.begin(f)
        for e in engines:
            finish(e)
        assert time.monotonic() - started < 1.8  # one after the other would take 2 s or more
    finally:
        for e in engines:
            e.close()


def test_poll_raises_the_same_errors_as_transcribe(engine, tmp_path):
    f = tmp_path / "bad.wav"
    f.write_bytes(b"x")
    engine.begin(f)
    with pytest.raises(RecordingError, match="Not a valid audio file"):
        finish(engine)
    engine.begin(tmp_path / "missing.wav")
    with pytest.raises(FileNotFoundError):
        finish(engine)


def test_a_crash_seen_by_poll_fails_the_file_and_the_next_one_works(engine, tmp_path):
    crash, good = tmp_path / "crash.wav", tmp_path / "good.wav"
    crash.write_bytes(b"x")
    good.write_bytes(b"x")
    engine.begin(crash)
    with pytest.raises(RecordingError):
        finish(engine)
    engine.begin(good)
    assert finish(engine).duration == 12.5


def test_cancel_ends_a_file_in_progress_at_once(engine, tmp_path):
    f = tmp_path / "slow.wav"
    f.write_bytes(b"x")
    engine.begin(f)
    started = time.monotonic()
    engine.cancel()
    assert time.monotonic() - started < 1.0
    assert not engine.busy and not engine.is_alive()
    good = tmp_path / "good.wav"
    good.write_bytes(b"x")
    engine.begin(good)  # starts a fresh engine
    assert finish(engine).duration == 12.5
