"""A real speed check with the bundled 60-second call (two core counts to keep it short)."""

from pathlib import Path

import pytest

from call_transcriber.core.speedcheck import SPEED_SAMPLE, recommend, run_speed_check

MODEL_DIR = Path(__file__).resolve().parents[2] / "build" / "models" / "small.en"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not (MODEL_DIR / "model.bin").exists(), reason="run packaging/fetch_model.py first"),
]


def test_real_speed_check_measures_the_bundled_call():
    seen = []
    results = run_speed_check(MODEL_DIR, "small.en", [2, 4], progress=lambda i, n, t: seen.append(t))
    assert seen == [2, 4]
    assert [r.threads for r in results] == [2, 4]
    for r in results:
        assert r.audio_seconds == pytest.approx(60.0, abs=0.5)
        assert r.times_real_time > 1  # small.en is faster than real time on any supported computer
    assert recommend(results) in (2, 4)


def test_the_bundled_call_is_real_speech():
    from call_transcriber.core.engine import SubprocessTranscriber

    engine = SubprocessTranscriber(MODEL_DIR, "small.en")
    try:
        text = " ".join(s.text for s in engine.transcribe(SPEED_SAMPLE, lambda: False).segments).lower()
    finally:
        engine.close()
    assert "northfield home insurance" in text and "burst pipe" in text, text
