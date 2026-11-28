"""Find recordings under the recordings folder and decide which already have a transcript."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .combined import is_combined_file
from .paths import alternate_transcript_path, is_audio_file, primary_transcript_path
from .transcript import transcript_owner

log = logging.getLogger(__name__)

# Hidden folders, plus the recycle bins and snapshot folders of Windows and common NAS boxes.
_SKIPPED_FOLDERS = {"$recycle.bin", "recycler", "system volume information", "@eadir", "#recycle",
                    "@recycle", "#snapshot", "~snapshot"}


@dataclass(frozen=True)
class Recording:
    path: Path
    rel: str  # relative to the recordings folder, with forward slashes
    size: int
    mtime_ns: int
    clash: bool = False  # another recording in the same folder has the same base name


@dataclass(frozen=True)
class TranscriptStatus:
    done: bool
    target: Path


def _skip_folder(name: str) -> bool:
    return name.startswith(".") or name.casefold() in _SKIPPED_FOLDERS


def scan_recordings(root: Path, problems: list[Path] | None = None) -> list[Recording]:
    """Every recording under `root`, oldest first. Raises OSError if `root` cannot be listed.

    Subfolders that cannot be listed are skipped and appended to `problems`.
    """
    root = Path(root)
    found: list[Recording] = []
    _scan_folder(root, root, found, top=True, problems=problems if problems is not None else [])
    found.sort(key=lambda r: (r.mtime_ns, r.rel))
    return found


def _scan_folder(root: Path, folder: Path, found: list[Recording], top: bool, problems: list[Path]) -> None:
    try:
        entries = list(os.scandir(folder))
    except OSError as exc:
        if top:
            raise
        log.warning("Cannot list folder %s: %s", folder, exc)
        problems.append(folder)
        return

    here: list[Recording] = []
    for entry in entries:
        try:
            if entry.is_dir(follow_symlinks=False):
                if not _skip_folder(entry.name):
                    _scan_folder(root, Path(entry.path), found, top=False, problems=problems)
            elif is_audio_file(entry.name) and entry.is_file():
                st = entry.stat()
                rel = Path(entry.path).relative_to(root).as_posix()
                here.append(Recording(Path(entry.path), rel, st.st_size, st.st_mtime_ns))
        except OSError as exc:
            log.warning("Cannot read %s: %s", entry.path, exc)

    stems: dict[str, int] = {}
    for r in here:
        key = os.path.splitext(r.path.name)[0].casefold()
        stems[key] = stems.get(key, 0) + 1
    for r in here:
        clash = stems[os.path.splitext(r.path.name)[0].casefold()] > 1
        found.append(Recording(r.path, r.rel, r.size, r.mtime_ns, clash) if clash else r)


def transcript_status(
    recordings_root: Path,
    transcripts_root: Path,
    recording: Recording,
    exists: Callable[[Path], bool] = os.path.exists,
) -> TranscriptStatus:
    """Is this recording already transcribed, and where does (or would) its transcript live?

    Normally sub/call.wav -> sub/call.txt. When two recordings in one folder share a base name
    (call.wav and call.mp3), whichever was transcribed first keeps call.txt (its header names it)
    and the other uses call.mp3.txt, so neither is ever skipped.
    """
    primary = primary_transcript_path(recordings_root, transcripts_root, recording.path)
    if is_combined_file(primary, transcripts_root):  # "All transcripts.wav" must not look done
        alternate = alternate_transcript_path(recordings_root, transcripts_root, recording.path)
        return TranscriptStatus(exists(alternate), alternate)
    if not recording.clash:
        return TranscriptStatus(exists(primary), primary)

    alternate = alternate_transcript_path(recordings_root, transcripts_root, recording.path)
    if exists(primary):
        owner = transcript_owner(primary)
        if owner is not None and owner.casefold() == recording.rel.casefold():
            return TranscriptStatus(True, primary)
        return TranscriptStatus(exists(alternate), alternate)
    if exists(alternate):
        return TranscriptStatus(True, alternate)
    return TranscriptStatus(False, primary)


class ListingCache:
    """Answers "does this file exist?" from one directory listing per folder.

    Much cheaper than one stat per transcript on a network share. Names are compared
    without regard to case, as on Windows and macOS volumes. Build a new one for each scan.
    """

    def __init__(self) -> None:
        self._folders: dict[str, set[str]] = {}

    def exists(self, path: Path) -> bool:
        folder = str(Path(path).parent)
        names = self._folders.get(folder)
        if names is None:
            try:
                names = {n.casefold() for n in os.listdir(folder)}
            except OSError:
                names = set()
            self._folders[folder] = names
        return Path(path).name.casefold() in names
