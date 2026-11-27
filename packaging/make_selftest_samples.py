"""Regenerate the short recordings used by --self-test (macOS only: uses `say`).

Run from the repository root:  python packaging/make_selftest_samples.py
"""

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests.audio_tools import say_to_wav, transcode  # noqa: E402

PHRASE = "Thank you for calling. Your account has been updated."
EXPECTED = ["thank you for calling", "account"]
OUT = ROOT / "src" / "call_transcriber" / "resources" / "selftest"


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    wav = say_to_wav(PHRASE, OUT / "sample.wav")
    with tempfile.TemporaryDirectory():
        for ext in (".m4a", ".mp3", ".ogg", ".flac"):
            transcode(wav, OUT / f"sample{ext}")
    manifest = {p.name: EXPECTED for p in sorted(OUT.iterdir()) if p.name.startswith("sample.")}
    (OUT / "expected.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print("\n".join(f"{p.name}: {p.stat().st_size} bytes" for p in sorted(OUT.iterdir())))


if __name__ == "__main__":
    main()
