"""Where the packaged app keeps its bundled files."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def bundled_models_dir() -> Path:
    """The folder holding the bundled models (base.en and small.en).

    Packaged app: inside the bundle. Development: build/models (see packaging/fetch_model.py).
    """
    if os.environ.get("CALL_TRANSCRIBER_MODELS"):
        return Path(os.environ["CALL_TRANSCRIBER_MODELS"])
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "models"
    return Path(__file__).resolve().parents[3] / "build" / "models"
