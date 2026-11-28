"""Fake engine processes for SubprocessTranscriber tests (must be importable by a spawned child)."""

import os
import time
from pathlib import Path

from call_transcriber.core.engine import RecordingError, TranscriptionResult, serve_requests
from call_transcriber.core.transcript import Segment


class _FakeEngine:
    def __init__(self, cpu_threads=4):
        self.cpu_threads = cpu_threads

    def transcribe(self, path, should_stop):
        name = Path(path).name
        if name.startswith("slow"):
            time.sleep(60)
        if name.startswith("pause"):
            time.sleep(1.0)
        if name.startswith("crash"):
            os._exit(3)  # like a native crash inside the decoder
        if name.startswith("bad"):
            raise RecordingError("Not a valid audio file")
        if name.startswith("locked"):
            raise PermissionError(13, "Permission denied")
        if not Path(path).exists():
            raise FileNotFoundError(path)
        if name.startswith("threads"):
            return TranscriptionResult(1.0, [Segment(0.0, 1.0, f"{self.cpu_threads} threads")])
        return TranscriptionResult(12.5, [Segment(0.0, 2.0, f"Hello from {name}.")])


def fake_child(conn, model_dir, model_name, offline, cpu_threads):
    conn.send(("ready", os.getpid()))
    serve_requests(conn, _FakeEngine(cpu_threads))


def broken_child(conn, model_dir, model_name, offline, cpu_threads):
    conn.send(("error", "model.bin is damaged"))
