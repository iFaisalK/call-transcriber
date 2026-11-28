"""Several real engine processes side by side: every call transcribed once and correctly; Stop ends them all at once."""

import time
from pathlib import Path

import pytest

from call_transcriber.core.combined import COMBINED_TXT
from call_transcriber.core.engine import SubprocessTranscriber
from call_transcriber.core.failures import FailureStore
from call_transcriber.core.service import Service
from call_transcriber.core.stats import DailyCounter
from tests.audio_tools import can_synthesise_speech, say_to_wav

MODEL_DIR = Path(__file__).resolve().parents[2] / "build" / "models" / "base.en"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not can_synthesise_speech(), reason="needs macOS say and afconvert"),
    pytest.mark.skipif(not (MODEL_DIR / "model.bin").exists(), reason="run packaging/fetch_model.py first"),
]

CALLS = {
    "call-1.wav": ("Thank you for calling. Your account has been updated.", "account"),
    "call-2.wav": ("Good morning. I would like to cancel my policy today.", "policy"),
    "call-3.wav": ("Can you confirm your date of birth please.", "birth"),
    "call-4.wav": ("The payment will leave your account on Friday.", "payment"),
}


def wait_for(condition, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.1)
    return False


def make_service(rec, out, data, workers):
    service = Service(rec, out, lambda: SubprocessTranscriber(MODEL_DIR, "base.en", cpu_threads=1),
                      FailureStore(data / "failures.json"), DailyCounter(data / "stats.json"),
                      scan_interval=0.5, settle_seconds=1, workers=workers)
    return service


def test_four_calls_with_three_engines_are_each_transcribed_once(tmp_path):
    rec, out, data = tmp_path / "rec", tmp_path / "out", tmp_path / "data"
    for name, (text, _) in CALLS.items():
        say_to_wav(text, rec / name)
    service = make_service(rec, out, data, workers=3)
    service.start()
    seen_at_once = []
    try:
        assert wait_for(lambda: seen_at_once.append(service.status.others) or
                        all((out / n.replace(".wav", ".txt")).exists() for n in CALLS), 120)
    finally:
        assert service.stop(timeout=30)
    assert max(seen_at_once) >= 1  # more than one call was in progress at some point
    for name, (_, word) in CALLS.items():
        assert word in (out / name.replace(".wav", ".txt")).read_text(encoding="utf-8").lower()
    combined = (out / COMBINED_TXT).read_text(encoding="utf-8")
    assert sorted(line for line in combined.splitlines() if line.startswith("Recording: ")) == [
        f"Recording: {n}" for n in sorted(CALLS)]
    assert service.status.failed == 0


def test_stop_ends_every_engine_at_once_and_saves_nothing_half_done(tmp_path):
    rec, out, data = tmp_path / "rec", tmp_path / "out", tmp_path / "data"
    long_call = " ".join(["Thank you for calling the billing department, how can I help you today."] * 25)
    for i in range(2):
        say_to_wav(long_call, rec / f"long-{i}.wav")
    service = make_service(rec, out, data, workers=2)
    service.start()
    try:
        assert wait_for(lambda: service.status.others == 1, 60)  # both long calls in progress
    finally:
        pressed = time.monotonic()
        assert service.stop(timeout=30)
    assert time.monotonic() - pressed < 3
    assert not [p for p in out.rglob("*") if p.name.startswith("long-")]
