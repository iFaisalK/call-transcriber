"""The real model in its child process: Stop must be quick even on a long call."""

import threading
import time
import wave
from pathlib import Path

import pytest

from call_transcriber.core.engine import StopRequested, SubprocessTranscriber

MODEL_DIR = Path(__file__).resolve().parents[2] / "build" / "models" / "small.en"
SAMPLE = Path(__file__).resolve().parents[2] / "src" / "call_transcriber" / "resources" / "selftest" / "sample.wav"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not (MODEL_DIR / "model.bin").exists(), reason="run packaging/fetch_model.py first"),
]


@pytest.fixture(scope="module")
def engine():
    t = SubprocessTranscriber(MODEL_DIR, "small.en", offline=True)
    yield t
    t.close()


def test_transcribes_a_sample(engine):
    text = " ".join(s.text for s in engine.transcribe(SAMPLE, lambda: False).segments).lower()
    assert "thank you for calling" in text


@pytest.mark.parametrize("press_after", [0.5, 3.0, 8.0])
def test_stop_on_an_hour_long_call_takes_under_a_second(tmp_path, press_after):
    with wave.open(str(SAMPLE)) as w:
        params, frames = w.getparams(), w.readframes(w.getnframes())
    long_call = tmp_path / "hour.wav"
    with wave.open(str(long_call), "wb") as w:
        w.setparams(params)
        w.writeframes(frames * (3600 * 8000 * 2 // len(frames)))
    engine = SubprocessTranscriber(MODEL_DIR, "small.en")
    stop = threading.Event()
    stopped = {}

    def work():
        try:
            engine.transcribe(long_call, stop.is_set)
        except StopRequested:
            stopped["at"] = time.monotonic()

    thread = threading.Thread(target=work)
    thread.start()
    time.sleep(press_after)
    pressed = time.monotonic()
    stop.set()
    thread.join(10)
    assert stopped["at"] - pressed < 1.0
    assert not engine.is_alive()
