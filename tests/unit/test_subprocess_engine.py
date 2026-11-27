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
