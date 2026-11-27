"""The log file, in the per-user app data folder. File names only: transcript text is never logged."""

from __future__ import annotations

import logging
import logging.handlers
from pathlib import Path

LOG_NAME = "call-transcriber.log"
_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"


def setup_logging(app_data: Path | None) -> Path | None:
    """Send log records to <app_data>/logs/call-transcriber.log (5 MB x 4 files).

    Calling it again replaces the handler; None removes it.
    """
    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, "_call_transcriber", False):
            root.removeHandler(handler)
            handler.close()
    if app_data is None:
        return None
    folder = Path(app_data) / "logs"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / LOG_NAME
    handler = logging.handlers.RotatingFileHandler(path, maxBytes=5_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter(_FORMAT))
    handler._call_transcriber = True
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    return path
