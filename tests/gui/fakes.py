from pathlib import Path

from call_transcriber.core.engine import TranscriptionResult
from call_transcriber.core.transcript import Segment


class FakeTranscriber:
    model_name = "fake.en"

    def transcribe(self, path, should_stop):
        return TranscriptionResult(3.0, [Segment(0, 1, f"Words from {Path(path).name}.")])


class FakeAutostart:
    def __init__(self):
        self.enabled = False
        self.calls = []

    def enable(self):
        self.enabled = True
        self.calls.append("enable")

    def disable(self):
        self.enabled = False
        self.calls.append("disable")

    def is_enabled(self):
        return self.enabled


def make_bundled_models(root: Path) -> Path:
    """A folder that looks like the app's bundled models (sizes match the catalogue)."""
    from call_transcriber.core.models import MODELS

    spec = MODELS["standard"]
    folder = root / "bundled" / spec.model_name
    folder.mkdir(parents=True)
    for f in spec.files:
        with open(folder / f.name, "wb") as handle:
            handle.truncate(f.size)  # sparse: no real disk use
    return root / "bundled"
