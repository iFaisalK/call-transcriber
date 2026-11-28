from pathlib import Path

import pytest

from call_transcriber.core.selftest import run_self_test

MODELS_DIR = Path(__file__).resolve().parents[2] / "build" / "models"

pytestmark = pytest.mark.integration


BOTH_FETCHED = all((MODELS_DIR / name / "model.bin").exists() for name in ("base.en", "small.en"))


@pytest.mark.skipif(not BOTH_FETCHED, reason="models not fetched")
def test_self_test_passes_with_every_bundled_model():
    lines = []
    assert run_self_test(MODELS_DIR, report=lines.append) == 0, "\n".join(lines)
    text = "\n".join(lines)
    assert "PASS" in text
    for name in ["sample.wav", "sample.m4a", "sample.mp3", "sample.ogg", "sample.flac", "corrupt.wav",
                 "speed-check sample", "base.en", "small.en", "All transcripts.txt", "All transcripts.pdf"]:
        assert name in text


@pytest.mark.skipif(not BOTH_FETCHED, reason="models not fetched")
def test_self_test_fails_if_one_bundled_model_is_missing(tmp_path):
    (tmp_path / "small.en").symlink_to(MODELS_DIR / "small.en", target_is_directory=True)
    lines = []
    assert run_self_test(tmp_path, report=lines.append) != 0
    assert "base.en" in "\n".join(lines)


def test_self_test_fails_without_the_bundled_model(tmp_path):
    lines = []
    assert run_self_test(tmp_path / "no-models", report=lines.append) != 0
    assert "model" in "\n".join(lines).lower()
