from pathlib import Path

import pytest

from call_transcriber.core.selftest import run_self_test

MODELS_DIR = Path(__file__).resolve().parents[2] / "build" / "models"

pytestmark = pytest.mark.integration


@pytest.mark.skipif(not (MODELS_DIR / "small.en" / "model.bin").exists(), reason="model not fetched")
def test_self_test_passes_with_the_bundled_model():
    lines = []
    assert run_self_test(MODELS_DIR, report=lines.append) == 0, "\n".join(lines)
    text = "\n".join(lines)
    assert "PASS" in text
    for name in ["sample.wav", "sample.m4a", "sample.mp3", "sample.ogg", "sample.flac", "corrupt.wav",
                 "speed-check sample"]:
        assert name in text


def test_self_test_fails_without_the_bundled_model(tmp_path):
    lines = []
    assert run_self_test(tmp_path / "no-models", report=lines.append) != 0
    assert "model" in "\n".join(lines).lower()
