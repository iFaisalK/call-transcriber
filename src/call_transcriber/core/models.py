"""Accuracy choices, where their model files live, and the one-time download of Best.

Fast (base.en, the default) and Standard (small.en) ship inside the app. Best is downloaded on
first selection from Hugging Face at a pinned revision, checked against known sizes and a SHA-256, and
only moved into place once complete, so a half-downloaded model is never used.
"""

from __future__ import annotations

import hashlib
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

CHUNK = 1024 * 1024


@dataclass(frozen=True)
class ModelFile:
    name: str
    size: int
    sha256: str | None = None


@dataclass(frozen=True)
class ModelSpec:
    key: str  # "fast", "standard", "best"
    label: str  # shown to staff
    model_name: str  # written in each transcript header
    repo: str
    revision: str
    files: tuple[ModelFile, ...]
    bundled: bool = False

    @property
    def download_size(self) -> int:
        return sum(f.size for f in self.files)


_ENGLISH_TOKENIZER = ModelFile("tokenizer.json", 2128466)
_ENGLISH_VOCABULARY = ModelFile("vocabulary.txt", 422309)

MODELS: dict[str, ModelSpec] = {
    "fast": ModelSpec(
        "fast", "Fast", "base.en", "Systran/faster-whisper-base.en",
        "3d3d5dee26484f91867d81cb899cfcf72b96be6c",
        (
            ModelFile("config.json", 2227),
            ModelFile("model.bin", 145216508, "2a166925539a16005f14ff328359f9b9adb9dc4fb631bb3b227526862e93e2ef"),
            _ENGLISH_TOKENIZER,
            _ENGLISH_VOCABULARY,
        ),
        bundled=True,
    ),
    "standard": ModelSpec(
        "standard", "Standard", "small.en", "Systran/faster-whisper-small.en",
        "d1d751a5f8271d482d14ca55d9e2deeebbae577f",
        (
            ModelFile("config.json", 2657),
            ModelFile("model.bin", 483545366, "62b2a45b05ee59acb4a5341b33ee35e041395d378d418a18acfe4c9e768ee37a"),
            _ENGLISH_TOKENIZER,
            _ENGLISH_VOCABULARY,
        ),
        bundled=True,
    ),
    "best": ModelSpec(
        "best", "Best", "large-v3-turbo", "dropbox-dash/faster-whisper-large-v3-turbo",
        "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf",
        (
            ModelFile("config.json", 2263),
            ModelFile("model.bin", 1617884929, "e76620f83d5f5b69efd3d87e3dc180c1bd21df9fbebacfd4335e5e1efcc018da"),
            ModelFile("preprocessor_config.json", 340),
            ModelFile("tokenizer.json", 2710337),
            ModelFile("vocabulary.json", 1068114),
        ),
    ),
}

DEFAULT_MODEL = "fast"


class DownloadError(Exception):
    """Shown to staff as-is."""


class DownloadCancelled(Exception):
    pass


def _complete(folder: Path, spec: ModelSpec) -> bool:
    try:
        return all((folder / f.name).stat().st_size == f.size for f in spec.files)
    except OSError:
        return False


def find_model(spec: ModelSpec, downloads_dir: Path, bundled_dir: Path | None) -> Path | None:
    """Folder holding a complete copy of the model, or None if it still needs downloading."""
    candidates = []
    if bundled_dir is not None:
        candidates.append(Path(bundled_dir) / spec.model_name)
    candidates.append(Path(downloads_dir) / spec.model_name)
    for folder in candidates:
        if _complete(folder, spec):
            return folder
    return None


def file_url(spec: ModelSpec, name: str) -> str:
    return f"https://huggingface.co/{spec.repo}/resolve/{spec.revision}/{name}"


def _default_opener(url: str):
    import ssl
    import urllib.request

    try:
        import truststore  # uses the operating system's certificates (works behind company proxies)

        context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    except Exception:
        context = ssl.create_default_context()
    request = urllib.request.Request(url, headers={"User-Agent": "CallTranscriber"})
    return urllib.request.urlopen(request, context=context, timeout=60)


def download_model(
    spec: ModelSpec,
    downloads_dir: Path,
    progress: Callable[[int, int], None] | None = None,
    should_cancel: Callable[[], bool] = lambda: False,
    opener: Callable[[str], object] = _default_opener,
) -> Path:
    """Download the model into `downloads_dir/<model_name>` and return that folder."""
    downloads_dir = Path(downloads_dir)
    downloads_dir.mkdir(parents=True, exist_ok=True)
    final = downloads_dir / spec.model_name
    temp = downloads_dir / f".download-{spec.model_name}"
    shutil.rmtree(temp, ignore_errors=True)
    temp.mkdir()
    total = spec.download_size
    done = 0
    try:
        for f in spec.files:
            digest = hashlib.sha256()
            written = 0
            try:
                with opener(file_url(spec, f.name)) as response, open(temp / f.name, "wb") as out:
                    while True:
                        if should_cancel():
                            raise DownloadCancelled()
                        chunk = response.read(CHUNK)
                        if not chunk:
                            break
                        out.write(chunk)
                        digest.update(chunk)
                        written += len(chunk)
                        done += len(chunk)
                        if progress:
                            progress(min(done, total), total)
            except OSError as exc:
                raise DownloadError(
                    "Could not download the model. Check the internet connection and try again."
                    f" ({exc})"
                ) from exc
            if written != f.size:
                raise DownloadError("The download was incomplete. Please try again.")
            if f.sha256 and digest.hexdigest() != f.sha256:
                raise DownloadError("The downloaded model failed its integrity check. Please try again.")
        shutil.rmtree(final, ignore_errors=True)
        temp.rename(final)
        return final
    except BaseException:
        shutil.rmtree(temp, ignore_errors=True)
        raise
