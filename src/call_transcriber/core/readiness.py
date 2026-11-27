"""Decide when a recording has finished being written and is safe to transcribe."""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

SETTLE_SECONDS = 10.0
UNREADABLE_AFTER = 600.0  # stable but impossible to open for this long: report it as unreadable

READY, WAIT, UNREADABLE = "ready", "wait", "unreadable"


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
    and it can be opened. If it stays unchanged but cannot be opened for `unreadable_after`
    seconds more, it is reported as unreadable."""

    def __init__(
        self,
        settle_seconds: float = SETTLE_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        can_open: Callable[[str], bool] = can_open_for_reading,
        unreadable_after: float = UNREADABLE_AFTER,
    ):
        self._settle = settle_seconds
        self._clock = clock
        self._can_open = can_open
        self._unreadable_after = unreadable_after
        self._seen: dict[str, _Sighting] = {}

    def observe(self, path: str, size: int, mtime_ns: int) -> None:
        """Note a sighting (from a folder scan) without opening the file."""
        sighting = self._seen.get(path)
        if sighting is None or sighting.size != size or sighting.mtime_ns != mtime_ns:
            self._seen[path] = _Sighting(size, mtime_ns, self._clock())

    def too_soon(self, path: str) -> bool:
        """True while a file seen unchanged cannot be ready yet, so there is no need to look at it."""
        sighting = self._seen.get(path)
        return sighting is not None and self._clock() - sighting.since < self._settle

    def check(self, path: str, size: int, mtime_ns: int) -> str:
        now = self._clock()
        sighting = self._seen.get(path)
        if sighting is None or sighting.size != size or sighting.mtime_ns != mtime_ns:
            self._seen[path] = sighting = _Sighting(size, mtime_ns, now)
        if now - sighting.since < self._settle:
            return WAIT
        if self._can_open(path):
            return READY
        if now - sighting.since >= self._settle + self._unreadable_after:
            return UNREADABLE
        return WAIT

    def is_ready(self, path: str, size: int, mtime_ns: int) -> bool:
        return self.check(path, size, mtime_ns) == READY

    def forget(self, path: str) -> None:
        self._seen.pop(path, None)
