"""faster-whisper, with the settings measured for this project.

The model is loaded once (when the user presses Start) and reused for every file.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .transcript import Segment

SAMPLE_RATE = 16000  # Whisper's rate; 8 kHz telephony is resampled while decoding
CPU_THREADS = 4  # measured: 8 threads gave no gain on an M5
WHISPER_SETTINGS = {"language": "en", "beam_size": 5, "vad_filter": True}


class RecordingError(Exception):
    """The recording itself cannot be transcribed. The message is shown to staff."""


class StopRequested(Exception):
    """The user pressed Stop; the current file is abandoned without output."""


@dataclass(frozen=True)
class TranscriptionResult:
    duration: float
    segments: list[Segment]


def _whisper_model_class():
    from faster_whisper import WhisperModel

    return WhisperModel


def _switch_off_onnxruntime_telemetry() -> None:
    """onnxruntime (used by the VAD filter) can emit telemetry events on Windows; turn them off."""
    try:
        import onnxruntime

        onnxruntime.disable_telemetry_events()
    except Exception:
        pass


def load_whisper_model(model_dir: Path, cpu_threads: int = CPU_THREADS):
    _switch_off_onnxruntime_telemetry()
    return _whisper_model_class()(
        str(model_dir),
        device="cpu",
        compute_type="int8",
        cpu_threads=cpu_threads,
        local_files_only=True,
    )


def _decode_with_pyav(path: str):
    from faster_whisper import decode_audio

    return decode_audio(path, sampling_rate=SAMPLE_RATE)


class Transcriber:
    def __init__(self, model, model_name: str, decode: Callable[[str], object] = _decode_with_pyav):
        self._model = model
        self.model_name = model_name
        self._decode = decode

    def transcribe(self, path: Path, should_stop: Callable[[], bool]) -> TranscriptionResult:
        if should_stop():
            raise StopRequested()
        if Path(path).stat().st_size == 0:
            raise RecordingError("The file is empty.")
        try:
            audio = self._decode(str(path))
        except OSError:
            raise  # missing, locked or unreachable: the caller decides
        except Exception as exc:
            raise RecordingError(f"Not a valid audio file (damaged or incomplete): {_short(exc)}") from exc
        if len(audio) == 0:
            raise RecordingError("The file contains no audio.")
        if should_stop():
            raise StopRequested()

        segments, info = self._model.transcribe(audio, **WHISPER_SETTINGS)
        collected: list[Segment] = []
        for seg in segments:
            if should_stop():
                raise StopRequested()
            collected.append(Segment(float(seg.start), float(seg.end), seg.text))
        if should_stop():
            raise StopRequested()
        return TranscriptionResult(float(info.duration), collected)


def _short(exc: Exception) -> str:
    """PyAV's message without its numeric error code or the file path it appends."""
    text = re.sub(r"^\[Errno -?\d+\]\s*", "", str(exc))
    return text.split(": '", 1)[0][:200]
