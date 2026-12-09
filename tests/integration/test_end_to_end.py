"""The real thing: speech -> faster-whisper small.en -> transcripts on disk, plus a corrupt file."""

import os
import time
from pathlib import Path

import pytest

from call_transcriber.core.engine import Transcriber, load_whisper_model
from call_transcriber.core.failures import FailureStore
from call_transcriber.core.service import Service
from call_transcriber.core.stats import DailyCounter
from tests.audio_tools import can_synthesise_speech, say_to_wav, transcode

MODEL_DIR = Path(__file__).resolve().parents[2] / "build" / "models" / "small.en"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not can_synthesise_speech(), reason="needs macOS say and afconvert"),
    pytest.mark.skipif(not (MODEL_DIR / "model.bin").exists(), reason="run packaging/fetch_model.py first"),
]

CALL_1 = "Thank you for calling the billing department. Your account balance is forty pounds."
CALL_2 = "Good morning. I would like to cancel my insurance policy today, please."


def words(text: str) -> str:
    return " ".join(text.lower().replace(",", " ").replace(".", " ").split())


def wait_for(condition, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.2)
    return False


@pytest.fixture(scope="module")
def model():
    return load_whisper_model(MODEL_DIR)


def run_service(rec, out, data, model, until, timeout=180):
    service = Service(rec, out, lambda: Transcriber(model, "small.en"),
                      FailureStore(data / "failures.json"), DailyCounter(data / "stats.json"),
                      scan_interval=0.5, settle_seconds=1)
    service.start()
    try:
        assert wait_for(lambda: until(service), timeout), service.status
    finally:
        assert service.stop(timeout=30)
    return service


def test_transcribes_real_speech_and_lists_the_corrupt_file(tmp_path, model):
    rec, out, data = tmp_path / "rec", tmp_path / "out", tmp_path / "data"
    say_to_wav(CALL_1, rec / "call-1.wav")
    transcode(say_to_wav(CALL_2, tmp_path / "src.wav"), rec / "team-a" / "call-2.m4a")
    (rec / "broken.wav").write_bytes(os.urandom(30_000))

    service = run_service(rec, out, data, model,
                          until=lambda s: (out / "team-a" / "call-2.txt").exists() and s.status.failed == 1
                          and (out / "call-1.txt").exists())

    t1 = (out / "call-1.txt").read_text(encoding="utf-8")
    t2 = (out / "team-a" / "call-2.txt").read_text(encoding="utf-8")
    assert t1.startswith("Recording: call-1.wav\nLength: 00:0")
    assert "Model: small.en" in t1
    # small.en hears the synthetic 8 kHz "billing" as "Billig" or "Billy", so it is not checked.
    for word in ["thank you for calling", "department", "account balance"]:
        assert word in words(t1), t1
    for word in ["good morning", "cancel", "insurance policy"]:
        assert word in words(t2), t2
    body = t1.split("\n\n", 1)[1].splitlines()  # every line after the header is a timed line
    assert body and all(line.startswith("[") for line in body), t1

    (failure,) = service.failures()
    assert failure.name == "broken.wav"
    assert "not a valid audio file" in failure.reason.lower()
    assert not (out / "broken.txt").exists()
    assert list(out.rglob("*.partial")) == []


@pytest.mark.parametrize("ext", [".mp3", ".ogg", ".flac"])
def test_other_supported_formats_decode_and_transcribe(tmp_path, model, ext):
    rec, out, data = tmp_path / "rec", tmp_path / "out", tmp_path / "data"
    transcode(say_to_wav(CALL_1, tmp_path / "src.wav"), rec / f"call{ext}")
    run_service(rec, out, data, model, until=lambda s: (out / "call.txt").exists())
    text = words((out / "call.txt").read_text(encoding="utf-8"))
    assert "thank you for calling" in text and "account balance" in text, text
