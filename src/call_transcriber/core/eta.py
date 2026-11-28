"""Estimated time left for the queue, from how long recent recordings took for their size.

File size stands in for length (the scan already knows every size, while reading each file's
length would mean opening thousands of files, slow on a network share). Each file type keeps its
own rate, because a second of WAV takes far more bytes than a second of MP3. Only recent
recordings count, so a change of model or CPU cores shows up within a few files.
"""

from __future__ import annotations

from collections import deque
from typing import Iterable

WINDOW = 50  # recent recordings per file type that the rate is worked out from
MIN_FILES = 3  # recordings to finish before giving an estimate


class TimeLeftEstimator:
    def __init__(self, window: int = WINDOW, min_files: int = MIN_FILES):
        self._window = window
        self._min_files = min_files
        self._by_type: dict[str, deque[tuple[int, float]]] = {}
        self._overall: deque[tuple[int, float]] = deque(maxlen=window)

    def record(self, file_type: str, size: int, seconds: float) -> None:
        """One recording finished: its size in bytes and how long it took."""
        sample = (size, seconds)
        self._by_type.setdefault(file_type.lower(), deque(maxlen=self._window)).append(sample)
        self._overall.append(sample)

    def estimate(self, waiting: Iterable[tuple[str, int]]) -> float | None:
        """Seconds to transcribe the waiting (file type, size) pairs, or None if not known yet."""
        if len(self._overall) < self._min_files:
            return None
        overall = _rate(self._overall)
        if overall is None:
            return None
        rates: dict[str, float] = {}
        total = 0.0
        for file_type, size in waiting:
            key = file_type.lower()
            if key not in rates:
                rates[key] = _rate(self._by_type.get(key, ())) or overall
            total += size * rates[key]
        return total


def _rate(samples) -> float | None:
    """Seconds per byte, or None without any bytes to go on."""
    size = sum(s for s, _ in samples)
    return sum(t for _, t in samples) / size if size else None


def format_time_left(seconds: float) -> str:
    """'about 26 hours', 'about 2 hours 30 minutes', 'less than a minute'."""
    if seconds < 60:
        return "less than a minute"
    if seconds < 3600:
        minutes = round(seconds / 60)
        if minutes < 60:
            return f"about {_plural(minutes, 'minute')}"
        return "about 1 hour"
    if seconds < 10 * 3600:
        hours, minutes = divmod(round(seconds / 600) * 10, 60)
        text = f"about {_plural(hours, 'hour')}"
        return f"{text} {_plural(minutes, 'minute')}" if minutes else text
    if seconds < 72 * 3600:
        return f"about {_plural(round(seconds / 3600), 'hour')}"
    return f"about {_plural(round(seconds / 86400), 'day')}"


def _plural(n: int, unit: str) -> str:
    return f"{n} {unit}" if n == 1 else f"{n} {unit}s"
