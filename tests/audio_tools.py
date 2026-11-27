"""Make real test recordings: macOS speech synthesis, converted like telephony audio."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ENCODERS = {".mp3": "libmp3lame", ".ogg": "libopus", ".flac": "flac", ".m4a": "aac"}


def can_synthesise_speech() -> bool:
    return sys.platform == "darwin" and bool(shutil.which("say")) and bool(shutil.which("afconvert"))


def say_to_wav(text: str, dest: Path) -> Path:
    """Speak `text` into an 8 kHz mono 16-bit WAV, as the brief specifies."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        aiff = Path(tmp) / "speech.aiff"
        subprocess.run(["say", "-o", str(aiff), text], check=True)
        subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@8000", "-c", "1", str(aiff), str(dest)], check=True)
    return dest


def transcode(src: Path, dest: Path) -> Path:
    """Re-encode a WAV as .mp3, .ogg (Opus), .flac or .m4a (AAC) with PyAV."""
    import av

    codec = ENCODERS[dest.suffix.lower()]
    dest.parent.mkdir(parents=True, exist_ok=True)
    with av.open(str(src)) as inp, av.open(str(dest), "w") as out:
        rate = 8000 if codec != "aac" else 16000
        stream = out.add_stream(codec, rate=rate, layout="mono")
        resampler = av.AudioResampler(format=stream.codec_context.format, layout="mono", rate=rate)
        for frame in inp.decode(audio=0):
            for f in resampler.resample(frame):
                out.mux(stream.encode(f))
        for f in resampler.resample(None):
            out.mux(stream.encode(f))
        out.mux(stream.encode(None))
    return dest
