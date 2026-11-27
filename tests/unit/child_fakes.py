"""Fake engine processes for SubprocessTranscriber tests (must be importable by a spawned child)."""

import os
import time
from pathlib import Path

from call_transcriber.core.engine import RecordingError, TranscriptionResult, serve_requests
from call_transcriber.core.transcript import Segment


class _FakeEngine:
    def transcribe(self, path, should_stop):
        name = Path(path).name
        if name.startswith("slow"):
            time.sleep(60)
        if name.startswith("crash"):
            os._exit(3)  # like a native crash inside the decoder
        if name.startswith("bad"):
            raise RecordingError("Not a valid audio file")
        if name.startswith("locked"):
            raise PermissionError(13, "Permission denied")
        if not Path(path).exists():
            raise FileNotFoundError(path)
        return TranscriptionResult(12.5, [Segment(0.0, 2.0, f"Hello from {name}.")])


def fake_child(conn, model_dir, model_name, offline):
    conn.send(("ready", os.getpid()))
    serve_requests(conn, _FakeEngine())


def broken_child(conn, model_dir, model_name, offline):
    conn.send(("error", "model.bin is damaged"))
