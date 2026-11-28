import hashlib
import io

import pytest

from call_transcriber.core.models import (
    DEFAULT_MODEL,
    MODELS,
    DownloadCancelled,
    DownloadError,
    ModelFile,
    ModelSpec,
    download_model,
    find_model,
)


def spec_for(files: dict[str, bytes], key="fast", bundled=False):
    return ModelSpec(
        key=key,
        label="Fast",
        model_name="tiny.en",
        repo="example/tiny",
        revision="abc123",
        files=tuple(
            ModelFile(name, len(data), hashlib.sha256(data).hexdigest() if name == "model.bin" else None)
            for name, data in files.items()
        ),
        bundled=bundled,
    )


class FakeResponse(io.BytesIO):
    def __init__(self, data):
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data))}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def fake_opener(served: dict[str, bytes], requested=None):
    def opener(url):
        if requested is not None:
            requested.append(url)
        name = url.rsplit("/", 1)[-1]
        if name not in served:
            raise OSError("Name or service not known")
        return FakeResponse(served[name])

    return opener


FILES = {"config.json": b"{}", "model.bin": b"weights" * 1000, "tokenizer.json": b"tok"}


# --- the catalogue ------------------------------------------------------------------------------

def test_catalogue_matches_the_agreed_models():
    assert {k: m.model_name for k, m in MODELS.items()} == {
        "fast": "base.en",
        "standard": "small.en",
        "best": "large-v3-turbo",
    }
    assert [k for k, m in MODELS.items() if m.bundled] == ["fast", "standard"]


def test_fast_is_the_default():
    assert DEFAULT_MODEL == "fast"


def test_catalogue_pins_revisions_and_checksums_the_weights():
    for m in MODELS.values():
        assert len(m.revision) == 40
        (weights,) = [f for f in m.files if f.name == "model.bin"]
        assert len(weights.sha256) == 64


# --- finding a model on disk -------------------------------------------------------------------

def test_a_bundled_model_is_found_in_the_app(tmp_path):
    spec = spec_for(FILES, key="standard", bundled=True)
    bundled = tmp_path / "app" / "models"
    (bundled / spec.model_name).mkdir(parents=True)
    for name, data in FILES.items():
        (bundled / spec.model_name / name).write_bytes(data)
    assert find_model(spec, downloads_dir=tmp_path / "data", bundled_dir=bundled) == bundled / "tiny.en"


def test_a_downloaded_model_is_found_in_app_data(tmp_path):
    spec = spec_for(FILES)
    download_model(spec, tmp_path / "data", opener=fake_opener(FILES))
    assert find_model(spec, downloads_dir=tmp_path / "data", bundled_dir=tmp_path / "none") == tmp_path / "data" / "tiny.en"


def test_a_missing_or_incomplete_model_is_not_found(tmp_path):
    spec = spec_for(FILES)
    assert find_model(spec, tmp_path / "data", tmp_path / "none") is None
    (tmp_path / "data" / "tiny.en").mkdir(parents=True)
    (tmp_path / "data" / "tiny.en" / "config.json").write_bytes(b"{}")
    assert find_model(spec, tmp_path / "data", tmp_path / "none") is None


# --- downloading once ----------------------------------------------------------------------------

def test_download_fetches_every_file_at_the_pinned_revision(tmp_path):
    requested = []
    spec = spec_for(FILES)
    path = download_model(spec, tmp_path / "data", opener=fake_opener(FILES, requested))
    assert sorted(p.name for p in path.iterdir()) == sorted(FILES)
    assert requested[0] == "https://huggingface.co/example/tiny/resolve/abc123/config.json"


def test_download_reports_progress_up_to_the_total(tmp_path):
    seen = []
    spec = spec_for(FILES)
    download_model(spec, tmp_path / "data", opener=fake_opener(FILES), progress=lambda done, total: seen.append((done, total)))
    total = sum(len(d) for d in FILES.values())
    assert seen[-1] == (total, total)
    assert all(t == total for _, t in seen)
    assert [d for d, _ in seen] == sorted(d for d, _ in seen)


def test_a_corrupted_download_is_rejected_and_nothing_is_kept(tmp_path):
    spec = spec_for(FILES)
    tampered = dict(FILES, **{"model.bin": b"x" * len(FILES["model.bin"])})
    with pytest.raises(DownloadError, match="(?i)check"):
        download_model(spec, tmp_path / "data", opener=fake_opener(tampered))
    assert find_model(spec, tmp_path / "data", tmp_path / "none") is None
    assert list((tmp_path / "data").iterdir()) == []


def test_a_short_download_is_rejected(tmp_path):
    spec = spec_for(FILES)
    short = dict(FILES, **{"tokenizer.json": b"to"})
    with pytest.raises(DownloadError):
        download_model(spec, tmp_path / "data", opener=fake_opener(short))
    assert list((tmp_path / "data").iterdir()) == []


def test_no_internet_gives_a_clear_error(tmp_path):
    spec = spec_for(FILES)
    with pytest.raises(DownloadError, match="(?i)internet"):
        download_model(spec, tmp_path / "data", opener=fake_opener({}))
    assert list((tmp_path / "data").iterdir()) == []


def test_download_can_be_cancelled(tmp_path):
    spec = spec_for(FILES)
    with pytest.raises(DownloadCancelled):
        download_model(spec, tmp_path / "data", opener=fake_opener(FILES), should_cancel=lambda: True)
    assert list((tmp_path / "data").iterdir()) == []
