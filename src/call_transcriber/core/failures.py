"""The Failed list: recordings that could not be transcribed, kept across restarts.

A failed recording is not retried while it stays the same (same size and modified time).
If the file changes, it is tried again.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

from .jsonfile import load_json, save_json

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Failure:
    path: str
    name: str
    reason: str
    size: int
    mtime_ns: int
    failed_at: str


class FailureStore:
    def __init__(self, file: Path):
        self._file = Path(file)
        self._lock = threading.Lock()
        self._items: dict[str, Failure] = {}
        raw = load_json(self._file, {})
        if isinstance(raw, dict):
            for path, item in raw.items():
                try:
                    self._items[path] = Failure(**item)
                except TypeError:
                    continue

    def _save(self) -> None:
        try:
            save_json(self._file, {path: asdict(f) for path, f in self._items.items()})
        except OSError as exc:  # keep working from memory; the next change saves again
            log.warning("Could not save the Failed list to %s: %s", self._file, exc)

    def record(self, path: str, name: str, reason: str, size: int, mtime_ns: int,
               when: datetime | None = None) -> None:
        stamp = (when or datetime.now()).isoformat(timespec="seconds")
        with self._lock:
            self._items[path] = Failure(path, name, reason, size, mtime_ns, stamp)
            self._save()

    def is_failed(self, path: str, size: int, mtime_ns: int) -> bool:
        with self._lock:
            f = self._items.get(path)
            return f is not None and f.size == size and f.mtime_ns == mtime_ns

    def remove(self, path: str) -> None:
        with self._lock:
            if self._items.pop(path, None) is not None:
                self._save()

    def prune(self, keep: Callable[[str], bool]) -> None:
        with self._lock:
            drop = [path for path in self._items if not keep(path)]
            for path in drop:
                del self._items[path]
            if drop:
                self._save()

    def all(self) -> list[Failure]:
        with self._lock:
            return sorted(self._items.values(), key=lambda f: f.failed_at, reverse=True)

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)
