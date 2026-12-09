from types import SimpleNamespace

import numpy as np
import pytest

from call_transcriber.core import engine
from call_transcriber.core.engine import RecordingError, StopRequested, Transcriber
from call_transcriber.core.transcript import Segment


class FakeModel:
    def __init__(self, texts=("Hello.", "Goodbye.")):
        self.texts = texts
        self.kwargs = None

    def transcribe(self, audio, **kwargs):
        self.kwargs = kwargs
        segments = (SimpleNamespace(start=i * 5.0, end=i * 5.0 + 4, text=t) for i, t in enumerate(self.texts))
        return segments, SimpleNamespace(duration=len(audio) / 16000)


def decoder(samples=16000 * 3):
    return lambda path: np.zeros(samples, dtype=np.float32)


def audio_file(tmp_path, data=b"RIFF....WAVE"):
    f = tmp_path / "call.wav"
    f.write_bytes(data)
    return f


def never():
    return False


def test_returns_the_segments_and_the_audio_length(tmp_path):
    t = Transcriber(FakeModel(), "small.en", decode=decoder(16000 * 3))
    result = t.transcribe(audio_file(tmp_path), never)
    assert result.duration == pytest.approx(3.0)
    assert result.segments == [Segment(0.0, 4.0, "Hello."), Segment(5.0, 9.0, "Goodbye.")]


def test_uses_the_measured_whisper_settings(tmp_path):
    # Measured on real 8 kHz call recordings: the voice detector's default threshold (0.5) cut
    # out much of the customer's side of the line, and carrying each sentence into the next fed
    # invented loops ("Bye. Bye. Bye."). See WHISPER_SETTINGS.
    model = FakeModel()
    Transcriber(model, "small.en", decode=decoder()).transcribe(audio_file(tmp_path), never)
    assert model.kwargs == {"language": "en", "beam_size": 5, "vad_filter": True,
                            "vad_parameters": {"threshold": 0.1}, "condition_on_previous_text": False}


def test_an_empty_file_is_a_recording_error(tmp_path):
    t = Transcriber(FakeModel(), "small.en", decode=decoder())
    with pytest.raises(RecordingError, match="empty"):
        t.transcribe(audio_file(tmp_path, data=b""), never)


def test_undecodable_audio_is_a_recording_error(tmp_path):
    def broken(path):
        raise ValueError("Invalid data found when processing input")

    t = Transcriber(FakeModel(), "small.en", decode=broken)
    with pytest.raises(RecordingError, match="(?i)not a valid audio file"):
        t.transcribe(audio_file(tmp_path), never)


def test_a_file_with_no_audio_samples_is_a_recording_error(tmp_path):
    t = Transcriber(FakeModel(), "small.en", decode=decoder(0))
    with pytest.raises(RecordingError, match="no audio"):
        t.transcribe(audio_file(tmp_path), never)


def test_file_system_errors_are_passed_on_for_the_caller_to_judge(tmp_path):
    # A vanished file or a dropped network share is not proof the recording is bad.
    def gone(path):
        raise FileNotFoundError(path)

    t = Transcriber(FakeModel(), "small.en", decode=gone)
    with pytest.raises(FileNotFoundError):
        t.transcribe(audio_file(tmp_path), never)


def test_stop_between_segments_abandons_the_file(tmp_path):
    calls = {"n": 0}

    def stop_after_first_segment():
        calls["n"] += 1
        return calls["n"] > 2

    t = Transcriber(FakeModel(texts=("a", "b", "c")), "small.en", decode=decoder())
    with pytest.raises(StopRequested):
        t.transcribe(audio_file(tmp_path), stop_after_first_segment)


def test_stop_before_starting_does_no_work(tmp_path):
    model = FakeModel()
    t = Transcriber(model, "small.en", decode=decoder())
    with pytest.raises(StopRequested):
        t.transcribe(audio_file(tmp_path), lambda: True)
    assert model.kwargs is None


def test_model_is_loaded_with_the_measured_cpu_settings(monkeypatch, tmp_path):
    seen = {}

    class FakeWhisperModel:
        def __init__(self, path, **kwargs):
            seen.update(path=path, **kwargs)

    monkeypatch.setattr(engine, "_whisper_model_class", lambda: FakeWhisperModel)
    engine.load_whisper_model(tmp_path / "small.en")
    assert seen == {
        "path": str(tmp_path / "small.en"),
        "device": "cpu",
        "compute_type": "int8",
        "cpu_threads": 4,
        "local_files_only": True,
    }


def test_onnxruntime_telemetry_is_switched_off_before_loading(monkeypatch, tmp_path):
    import sys
    import types

    calls = []
    fake_ort = types.ModuleType("onnxruntime")
    fake_ort.disable_telemetry_events = lambda: calls.append("off")
    monkeypatch.setitem(sys.modules, "onnxruntime", fake_ort)
    monkeypatch.setattr(engine, "_whisper_model_class", lambda: (lambda path, **kw: None))
    engine.load_whisper_model(tmp_path)
    assert calls == ["off"]


def test_the_reason_shown_to_staff_has_no_error_codes_or_paths(tmp_path):
    def pyav_style(path):
        raise ValueError(f"[Errno 1094995529] Invalid data found when processing input: '{path}'")

    t = Transcriber(FakeModel(), "small.en", decode=pyav_style)
    with pytest.raises(RecordingError) as caught:
        t.transcribe(audio_file(tmp_path), never)
    assert str(caught.value) == "Not a valid audio file (damaged or incomplete): Invalid data found when processing input"
