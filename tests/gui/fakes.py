from pathlib import Path

from call_transcriber.core.engine import TranscriptionResult
from call_transcriber.core.transcript import Segment


class FakeTranscriber:
    model_name = "fake.en"

    def __init__(self, cpu_threads=4):
        self.cpu_threads = cpu_threads
        self.threads_used = []

    def set_cpu_threads(self, n):
        self.cpu_threads = n

    def transcribe(self, path, should_stop):
        self.threads_used.append(self.cpu_threads)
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


from call_transcriber.core.models import MODELS, ModelFile, ModelSpec

# Same keys, labels and model names as the real catalogue, but tiny files.
TINY_MODELS = {
    key: ModelSpec(key, spec.label, spec.model_name, spec.repo, spec.revision,
                   (ModelFile("config.json", 2), ModelFile("model.bin", 10)), bundled=spec.bundled)
    for key, spec in MODELS.items()
}


def write_model(folder: Path, spec: ModelSpec) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for f in spec.files:
        (folder / f.name).write_bytes(b"x" * f.size)
    return folder


def make_bundled_models(root: Path) -> Path:
    """A folder that looks like the app's bundled models."""
    for spec in TINY_MODELS.values():
        if spec.bundled:
            write_model(root / "bundled" / spec.model_name, spec)
    return root / "bundled"
