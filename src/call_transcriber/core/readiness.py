"""Decide when a recording has finished being written and is safe to transcribe."""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

SETTLE_SECONDS = 10.0


def can_open_for_reading(path: str | Path) -> bool:
    """True if the file opens and a byte can be read.

    On Windows a file still being written is often locked by the recorder, which shows up
    here as a PermissionError: that means "not ready yet", not "failed".
    """
    try:
        with open(path, "rb") as handle:
            handle.read(1)
        return True
    except OSError:
        return False


@dataclass
class _Sighting:
    size: int
    mtime_ns: int
    since: float


class ReadinessChecker:
    """A file is ready once its size and modified time have not changed for `settle_seconds`
    and it can be opened."""

    def __init__(
        self,
        settle_seconds: float = SETTLE_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        can_open: Callable[[str], bool] = can_open_for_reading,
    ):
        self._settle = settle_seconds
        self._clock = clock
        self._can_open = can_open
        self._seen: dict[str, _Sighting] = {}

    def is_ready(self, path: str, size: int, mtime_ns: int) -> bool:
        now = self._clock()
        sighting = self._seen.get(path)
        if sighting is None or sighting.size != size or sighting.mtime_ns != mtime_ns:
            self._seen[path] = _Sighting(size, mtime_ns, now)
            return self._settle <= 0 and self._can_open(path)
        if now - sighting.since < self._settle:
            return False
        return self._can_open(path)

    def forget(self, path: str) -> None:
        self._seen.pop(path, None)
