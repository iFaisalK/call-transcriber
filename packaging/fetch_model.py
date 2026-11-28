"""Download the bundled models (Fast: base.en, Standard: small.en) into build/models, checksum-verified.

Run from the repository root before building:  python packaging/fetch_model.py
Skips any model that is already complete there.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from call_transcriber.core.models import MODELS, download_model, find_model  # noqa: E402

DEST = ROOT / "build" / "models"


def fetch(spec) -> None:
    if find_model(spec, DEST, None):
        print(f"{spec.model_name} already present in {DEST}")
        return
    last = [-1]

    def progress(done, total):
        pct = done * 100 // total
        if pct != last[0] and pct % 10 == 0:
            last[0] = pct
            print(f"  {pct}%", flush=True)

    print(f"Downloading {spec.model_name} ({spec.download_size / 1e6:.0f} MB) from {spec.repo}@{spec.revision[:8]}")
    download_model(spec, DEST, progress=progress)
    print(f"Saved to {DEST / spec.model_name}")


def main() -> int:
    for spec in MODELS.values():
        if spec.bundled:
            fetch(spec)
    return 0


if __name__ == "__main__":
    sys.exit(main())
