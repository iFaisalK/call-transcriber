"""Regenerate the recordings bundled in the app (macOS only: uses `say`):
the short --self-test samples, and the 60-second two-voice call used by "Check speed".

Run from the repository root:  python packaging/make_selftest_samples.py
"""

import json
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests.audio_tools import say_to_wav, transcode  # noqa: E402

PHRASE = "Thank you for calling. Your account has been updated."
EXPECTED = ["thank you for calling", "account"]
OUT = ROOT / "src" / "call_transcriber" / "resources" / "selftest"
SPEED_OUT = ROOT / "src" / "call_transcriber" / "resources" / "speedcheck" / "call-60s.flac"
DIALOGUE = [
    ("Daniel", "Good afternoon, you are through to Northfield Home Insurance, my name is James, "
               "can I start by taking your policy number please?"),
    ("Samantha", "Yes of course, it is N F H four four seven two nine one eight."),
    ("Daniel", "Thank you. And can you confirm your full name, your date of birth and the first line "
               "of your address for security?"),
    ("Samantha", "It is Margaret Ellen Hughes, born on the fourteenth of March nineteen seventy six, "
                 "and I live at twenty two Willow Crescent."),
    ("Daniel", "Lovely, thank you Mrs Hughes, you have passed security. How can I help you today?"),
    ("Samantha", "I need to make a claim. We had a burst pipe in the upstairs bathroom on Sunday night "
                 "and the water came through the kitchen ceiling."),
    ("Daniel", "I am very sorry to hear that. Is everyone safe, and has the water supply been turned off "
               "at the stopcock?"),
    ("Samantha", "Yes, everyone is fine. My husband turned the water off straight away and a plumber came "
                 "out on Monday morning to repair the pipe."),
]


def make_speed_sample(seconds: int = 60) -> None:
    """Two voices taking turns, 8 kHz mono like telephony, trimmed to exactly `seconds`."""
    frames, params = [], None
    with tempfile.TemporaryDirectory() as tmp:
        for i, (voice, text) in enumerate(DIALOGUE):
            aiff, wav = Path(tmp) / f"{i}.aiff", Path(tmp) / f"{i}.wav"
            subprocess.run(["say", "-v", voice, "-r", "130", "-o", str(aiff), text], check=True)
            subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@8000", "-c", "1", str(aiff), str(wav)],
                           check=True)
            with wave.open(str(wav)) as w:
                params = w.getparams()
                frames.append(w.readframes(w.getnframes()))
            frames.append(b"\x00\x00" * 8000)  # a second between turns
        audio = b"".join(frames)
        needed = seconds * 8000 * 2
        if len(audio) < needed:
            raise SystemExit(f"Dialogue too short: {len(audio) / 16000:.1f} s")
        full = Path(tmp) / "call.wav"
        with wave.open(str(full), "wb") as w:
            w.setparams(params)
            w.writeframes(audio[:needed])
        SPEED_OUT.parent.mkdir(parents=True, exist_ok=True)
        transcode(full, SPEED_OUT)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    wav = say_to_wav(PHRASE, OUT / "sample.wav")
    with tempfile.TemporaryDirectory():
        for ext in (".m4a", ".mp3", ".ogg", ".flac"):
            transcode(wav, OUT / f"sample{ext}")
    manifest = {p.name: EXPECTED for p in sorted(OUT.iterdir()) if p.name.startswith("sample.")}
    (OUT / "expected.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    make_speed_sample()
    print("\n".join(f"{p.name}: {p.stat().st_size} bytes" for p in [*sorted(OUT.iterdir()), SPEED_OUT]))


if __name__ == "__main__":
    main()
