"""Transcript text, and writing it so that a half-written transcript never exists."""

from __future__ import annotations

import errno
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable

from .. import __version__

PARTIAL_SUFFIX = ".partial"
_OWNER_PREFIX = "Recording: "


class TranscriptExists(FileExistsError):
    """The transcript is already there (it is never overwritten)."""


@dataclass(frozen=True)
class Segment:
    start: float
    end: float
    text: str


def format_timestamp(seconds: float) -> str:
    """Whole minutes and seconds, e.g. 65.4 -> '01:05'. Minutes are not capped at 59."""
    total = int(seconds)
    return f"{total // 60:02d}:{total % 60:02d}"


def format_transcript(
    recording_name: str,
    duration: float,
    transcribed_at: datetime,
    model: str,
    segments: Iterable[Segment],
    app_version: str = __version__,
) -> str:
    lines = [
        _OWNER_PREFIX + recording_name.replace("\\", "/"),
        f"Length: {format_timestamp(duration)}",
        f"Transcribed: {transcribed_at:%Y-%m-%d %H:%M:%S}",
        f"Model: {model}",
        f"App version: {app_version}",  # which transcription settings made it (see redo.py)
        "",
    ]
    body = [f"[{format_timestamp(s.start)}] {s.text.strip()}" for s in segments if s.text.strip()]
    lines.extend(body or ["(No speech detected.)"])
    return "\n".join(lines) + "\n"


def transcript_owner(path: Path) -> str | None:
    """The recording named in a transcript's first line, or None if it is not one of ours."""
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            first = handle.readline().rstrip("\r\n")
    except OSError:
        return None
    if first.startswith(_OWNER_PREFIX):
        return first[len(_OWNER_PREFIX):]
    return None


def read_header(path: Path) -> dict[str, str] | None:
    """The header fields above the first blank line, or None if this app did not write the file
    (or it cannot be read)."""
    fields: dict[str, str] = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            for number, raw in enumerate(handle):
                line = raw.rstrip("\r\n")
                if number == 0 and not line.startswith(_OWNER_PREFIX):
                    return None
                if not line or number > 20:
                    break
                name, _, value = line.partition(": ")
                fields.setdefault(name, value)
    except OSError:
        return None
    return fields or None


def replace_transcript_atomically(target: Path, text: str) -> None:
    """Swap in a redone transcript: write '<name>.partial', then replace the old one in a single
    step, so readers see either the old transcript or the whole new one. On failure the old one
    stays and no temporary file is left."""
    target = Path(target)
    temp = target.with_name(target.name + PARTIAL_SUFFIX)
    try:
        with open(temp, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, target)
    except BaseException:
        try:
            os.remove(temp)
        except OSError:
            pass
        raise


def write_transcript_atomically(target: Path, text: str) -> None:
    """Write to '<name>.partial' then rename, so readers only ever see a complete transcript.

    Never replaces an existing transcript (raises TranscriptExists).
    Raises NotADirectoryError if a file is in the way of the transcript's folder.
    """
    target = Path(target)
    if target.exists():
        raise TranscriptExists(str(target))
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except (FileExistsError, NotADirectoryError):
        raise NotADirectoryError(errno.ENOTDIR, "A file is in the way of the transcript folder",
                                 str(target.parent)) from None
    temp = target.with_name(target.name + PARTIAL_SUFFIX)
    try:
        with open(temp, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        if target.exists():
            raise TranscriptExists(str(target))
        os.rename(temp, target)
    except BaseException:
        try:
            os.remove(temp)
        except OSError:
            pass
        raise


def cleanup_partial_files(transcripts_root: Path) -> int:
    """Delete '*.txt.partial' leftovers (from a crash or power cut) anywhere under the folder."""
    removed = 0
    for folder, _dirs, files in os.walk(transcripts_root):
        for name in files:
            if name.endswith(".txt" + PARTIAL_SUFFIX):
                try:
                    os.remove(os.path.join(folder, name))
                    removed += 1
                except OSError:
                    pass
    return removed
