"""Finding transcripts made with older transcription settings, so they can be redone.

Each transcript's header names the app version that made it ("App version: 1.2.1"); transcripts
from before that line existed have none. Anything older than SETTINGS_SINCE was made with older
settings. Knowing that means opening the transcript, which is slow over a network share for
thousands of files, so each scan reads at most `budget` headers and remembers the answers.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

from .engine import SETTINGS_SINCE
from .scanner import Recording
from .transcript import read_header

BUDGET = 2000  # headers read per scan (one scan every 30 s)


def version_tuple(version: str) -> tuple[int, ...] | None:
    """'1.10.2' -> (1, 10, 2); None if it is not a version number."""
    if not re.fullmatch(r"\d+(\.\d+)*", version.strip()):
        return None
    return tuple(int(part) for part in version.strip().split("."))


def made_with_older_settings(path: Path, since: str = SETTINGS_SINCE) -> bool | None:
    """True if older settings made this transcript, False if current ones did, None if it is not
    a transcript this app wrote (or cannot be read, or its version is not a version): leave it."""
    header = read_header(path)
    if header is None:
        return None
    if "App version" not in header:
        return True  # written before transcripts had a version line
    made = version_tuple(header["App version"])
    if made is None:
        return None
    return made < version_tuple(since)


@dataclass(frozen=True)
class Found:
    older: list[tuple[Recording, Path]]  # to redo, in the order given (oldest first)
    unchecked: int  # transcripts not looked at yet


class RedoFinder:
    def __init__(self, budget: int = BUDGET, since: str = SETTINGS_SINCE,
                 check: Callable[[Path, str], bool | None] = made_with_older_settings):
        self._budget = budget
        self._since = since
        self._check = check
        self._older: dict[str, bool] = {}  # transcript path -> made with older settings

    @property
    def known(self) -> int:
        return len(self._older)

    def update(self, done: Sequence[tuple[Recording, Path]]) -> Found:
        """Look at up to `budget` more transcripts, then list those known to need redoing."""
        known: dict[str, bool] = {}
        older: list[tuple[Recording, Path]] = []
        reads = unchecked = 0
        for rec, target in done:
            key = str(target)
            answer = self._older.get(key)
            if answer is None:
                if reads >= self._budget:
                    unchecked += 1
                    continue
                reads += 1
                answer = self._check(Path(target), self._since) is True
            known[key] = answer
            if answer:
                older.append((rec, target))
        self._older = known  # forget transcripts that are no longer there
        return Found(older, unchecked)

    def mark_current(self, target: Path) -> None:
        """This transcript was just written with the current settings."""
        self._older[str(target)] = False
