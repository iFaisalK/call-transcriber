"""The "Done today" counter, kept across restarts and reset at midnight."""

from __future__ import annotations

import logging
import threading
from datetime import date
from pathlib import Path
from typing import Callable

from .jsonfile import load_json, save_json

log = logging.getLogger(__name__)


class DailyCounter:
    def __init__(self, file: Path, today: Callable[[], date] = date.today):
        self._file = Path(file)
        self._today = today
        self._lock = threading.Lock()
        raw = load_json(self._file, {})
        if isinstance(raw, dict) and isinstance(raw.get("count"), int):
            self._date, self._count = str(raw.get("date")), raw["count"]
        else:
            self._date, self._count = "", 0

    @property
    def value(self) -> int:
        with self._lock:
            return self._count if self._date == self._today().isoformat() else 0

    def increment(self) -> None:
        with self._lock:
            today = self._today().isoformat()
            if self._date != today:
                self._date, self._count = today, 0
            self._count += 1
            try:
                save_json(self._file, {"date": self._date, "count": self._count})
            except OSError as exc:
                log.warning("Could not save the Done today count: %s", exc)
