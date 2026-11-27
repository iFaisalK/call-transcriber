"""Which files are recordings, where their transcripts go, and which folder pairs are safe."""

from __future__ import annotations

import os
from pathlib import Path

AUDIO_EXTENSIONS = (".wav", ".mp3", ".m4a", ".ogg", ".flac")
TRANSCRIPT_SUFFIX = ".txt"


def is_audio_file(name: str) -> bool:
    """True for a supported recording; false for hidden and helper files such as '._x.wav'."""
    if name.startswith((".", "~$")):
        return False
    return os.path.splitext(name)[1].lower() in AUDIO_EXTENSIONS


def _relative(recordings_root: Path, recording: Path) -> Path:
    try:
        return Path(recording).relative_to(recordings_root)
    except ValueError:
        raise ValueError(f"{recording} is not inside {recordings_root}") from None


def primary_transcript_path(recordings_root: Path, transcripts_root: Path, recording: Path) -> Path:
    """Mirror the recording's place under the transcripts folder: sub/call.wav -> sub/call.txt."""
    rel = _relative(recordings_root, recording)
    return Path(transcripts_root) / rel.parent / (rel.stem + TRANSCRIPT_SUFFIX)


def alternate_transcript_path(recordings_root: Path, transcripts_root: Path, recording: Path) -> Path:
    """Name used when another recording in the same folder already owns the primary name.

    sub/call.mp3 -> sub/call.mp3.txt
    """
    rel = _relative(recordings_root, recording)
    return Path(transcripts_root) / rel.parent / (rel.name + TRANSCRIPT_SUFFIX)


def _comparable(path: Path) -> str:
    """Resolved, case-folded form for nesting checks.

    Folding case can only cause a harmless false refusal on a case-sensitive volume,
    never a missed nesting on the case-insensitive volumes Windows and macOS use by default.
    """
    resolved = os.path.realpath(os.path.abspath(path))
    return os.path.normcase(resolved).casefold()


def _is_same_or_inside(inner: str, outer: str) -> bool:
    if inner == outer:
        return True
    outer_with_sep = outer if outer.endswith(os.sep) else outer + os.sep
    return inner.startswith(outer_with_sep)


def folder_problem(recordings: Path | None, transcripts: Path | None, must_exist: bool = True) -> str | None:
    """Return a message for staff if the folder pair is unusable, or None if it is fine.

    must_exist=False skips the existence check (resuming before a network drive is connected).
    """
    if not recordings:
        return "Choose a recordings folder."
    if not transcripts:
        return "Choose a transcripts folder."
    if must_exist and not Path(recordings).is_dir():
        return f"The recordings folder cannot be found: {recordings}"
    rec, out = _comparable(Path(recordings)), _comparable(Path(transcripts))
    if rec == out:
        return "The recordings and transcripts folders must be different folders."
    if _is_same_or_inside(out, rec):
        return "The transcripts folder must not be inside the recordings folder."
    if _is_same_or_inside(rec, out):
        return "The recordings folder must not be inside the transcripts folder."
    return None

