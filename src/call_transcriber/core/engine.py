"""faster-whisper, with the settings measured for this project.

The model is loaded once (when the user presses Start) and reused for every file.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .transcript import Segment

SAMPLE_RATE = 16000  # Whisper's rate; 8 kHz telephony is resampled while decoding
CPU_THREADS = 4  # measured: 8 threads gave no gain on an M5
# Measured on real 8 kHz mono call recordings against a reviewer's corrections:
# - the voice detector's default threshold (0.5) removed much of the customer's side of the line
#   (names, addresses, short answers) as if it were silence; 0.1 keeps it;
# - not carrying each sentence into the next stops invented loops ("Bye. Bye. Bye.") and text
#   after a call ends.
# On the sample call Best then caught 8 of 14 missed phrases instead of 1; over 20 other calls the
# speech removed halved, invented text over silence fell from 18 lines to 5, and it was no slower.
WHISPER_SETTINGS = {
    "language": "en",
    "beam_size": 5,
    "vad_filter": True,
    "vad_parameters": {"threshold": 0.1},
    "condition_on_previous_text": False,
}
# The first app version with these settings. Transcripts from earlier versions can be redone
# (redo.py). Change it whenever WHISPER_SETTINGS change in a way worth redoing transcripts for.
SETTINGS_SINCE = "1.2.1"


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


# --- running the engine in a child process ----------------------------------------------------
#
# faster-whisper cannot be interrupted while it prepares or decodes a stretch of audio (on a
# long call that can take 20 s or more). Running it in a child process lets Stop and Quit take
# effect at once: the child is simply ended. It also means a native crash on a malformed file
# only ends the child; that file goes to the Failed list and the next file gets a fresh child.

POLL_SECONDS = 0.1
CRASHED = "The transcription engine crashed on this file (it may be damaged or unusual)."


def serve_requests(conn, transcriber) -> None:
    """Child side: transcribe each path received until the parent hangs up."""
    while True:
        try:
            path = conn.recv()
        except (EOFError, OSError):
            return
        try:
            result = transcriber.transcribe(Path(path), lambda: False)
            reply = ("ok", result.duration, [(s.start, s.end, s.text) for s in result.segments])
        except RecordingError as exc:
            reply = ("recording", str(exc))
        except FileNotFoundError as exc:
            reply = ("missing", str(exc))
        except OSError as exc:
            reply = ("oserror", exc.errno, exc.strerror or str(exc), type(exc).__name__)
        except Exception as exc:
            reply = ("error", f"{type(exc).__name__}: {exc}")
        conn.send(reply)


def whisper_child(conn, model_dir, model_name, offline, cpu_threads=CPU_THREADS) -> None:
    """Child process entry point: load the model once, then serve requests."""
    if offline:
        from .selftest import offline_guard

        offline_guard().__enter__()  # for the rest of this process's life
    try:
        transcriber = Transcriber(load_whisper_model(Path(model_dir), cpu_threads), model_name)
    except Exception as exc:
        conn.send(("error", str(exc)))
        return
    conn.send(("ready", os.getpid()))
    serve_requests(conn, transcriber)


_OS_ERRORS = {cls.__name__: cls for cls in (PermissionError, IsADirectoryError, NotADirectoryError,
                                             TimeoutError, ConnectionError, InterruptedError)}


class SubprocessTranscriber:
    """Same interface as Transcriber, but the engine runs in a child process that Stop can end."""

    def __init__(self, model_dir: Path, model_name: str, child=whisper_child, offline: bool = False,
                 cpu_threads: int = CPU_THREADS):
        self.model_name = model_name
        self._model_dir = str(model_dir)
        self._child = child
        self._offline = offline
        self.cpu_threads = cpu_threads
        self._wanted_threads = cpu_threads
        self._proc = None
        self._conn = None
        self.busy = False  # a file is in progress (between begin() and its result)
        self._start_child()

    def _start_child(self) -> None:
        import multiprocessing

        context = multiprocessing.get_context("spawn")
        parent_end, child_end = context.Pipe()
        proc = context.Process(target=self._child, name="transcription-engine", daemon=True,
                               args=(child_end, self._model_dir, self.model_name, self._offline,
                                     self.cpu_threads))
        proc.start()
        child_end.close()
        self._proc, self._conn = proc, parent_end
        try:
            reply = parent_end.recv()
        except EOFError:
            reply = ("error", "the transcription engine did not start")
        if reply[0] != "ready":
            self._kill()
            raise RuntimeError(reply[1])

    def set_cpu_threads(self, threads: int) -> None:
        """Use this many CPU cores from the next file on: the engine is reloaded then, so a
        file in progress is never disturbed."""
        self._wanted_threads = threads

    def is_alive(self) -> bool:
        return self._proc is not None and self._proc.is_alive()

    def _kill(self) -> None:
        proc, conn = self._proc, self._conn
        self._proc = self._conn = None
        if conn is not None:
            conn.close()
        if proc is not None:
            proc.kill()
            proc.join(5)

    def close(self) -> None:
        """End the engine. When idle it exits by itself once the pipe closes (cleanly releasing
        its resources); it is only killed if it does not, or if it is in the middle of a file."""
        if self.busy:
            self.cancel()
            return
        proc, conn = self._proc, self._conn
        self._proc = self._conn = None
        if conn is not None:
            conn.close()
        if proc is not None:
            proc.join(5)
            if proc.is_alive():
                proc.kill()
                proc.join(5)

    # --- one file at a time, waiting for it ---------------------------------------------------------

    def transcribe(self, path: Path, should_stop: Callable[[], bool]) -> TranscriptionResult:
        if should_stop():
            raise StopRequested()
        self.begin(path)
        while True:
            result = self.poll(POLL_SECONDS)
            if result is not None:
                return result
            if should_stop():
                self.cancel()
                raise StopRequested()

    # --- start a file and check back later (several engines side by side) -----------------------------

    def begin(self, path: Path) -> None:
        """Start transcribing `path` and return at once; poll() gives the result."""
        if self._wanted_threads != self.cpu_threads:
            self.close()
            self.cpu_threads = self._wanted_threads
        if not self.is_alive():
            self._start_child()  # first file, first after a core change, or after a crash
        try:
            self._conn.send(str(path))
        except (BrokenPipeError, ConnectionResetError, OSError):
            self._kill()
            raise RecordingError(CRASHED) from None
        self.busy = True

    def poll(self, timeout: float = 0) -> TranscriptionResult | None:
        """The result once the file is done, else None. Raises what transcribe() would."""
        if not self.busy:
            return None
        try:
            if not self._conn.poll(timeout):
                if not self._proc.is_alive() and not self._conn.poll(0):
                    raise EOFError
                return None
            reply = self._conn.recv()
        except (EOFError, BrokenPipeError, ConnectionResetError):
            self.busy = False
            self._kill()
            raise RecordingError(CRASHED) from None
        self.busy = False
        kind = reply[0]
        if kind == "ok":
            return TranscriptionResult(reply[1], [Segment(*s) for s in reply[2]])
        if kind == "recording":
            raise RecordingError(reply[1])
        if kind == "missing":
            raise FileNotFoundError(reply[1])
        if kind == "oserror":
            raise _OS_ERRORS.get(reply[3], OSError)(reply[1], reply[2])
        raise RuntimeError(reply[1])

    def cancel(self) -> None:
        """Abandon the file in progress at once (the engine is ended; the next begin() restarts it)."""
        self.busy = False
        self._kill()
