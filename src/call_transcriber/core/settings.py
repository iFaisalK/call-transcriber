"""Per-user settings and the per-user app data folder."""

from __future__ import annotations

import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Mapping

from .jsonfile import load_json, save_json
from .models import DEFAULT_MODEL, MODELS

APP_FOLDER = "Call Transcriber"


def app_data_dir(platform: str = sys.platform, env: Mapping[str, str] = os.environ,
                 home: Path | None = None) -> Path:
    """Settings, the Failed list, downloaded models and the log live here.

    CALL_TRANSCRIBER_HOME overrides it (used by tests and for support).
    """
    if env.get("CALL_TRANSCRIBER_HOME"):
        return Path(env["CALL_TRANSCRIBER_HOME"])
    home = home or Path.home()
    if platform == "win32":
        return Path(env.get("LOCALAPPDATA") or home / "AppData" / "Local") / APP_FOLDER
    if platform == "darwin":
        return home / "Library" / "Application Support" / APP_FOLDER
    return Path(env.get("XDG_DATA_HOME") or home / ".local" / "share") / "call-transcriber"


@dataclass
class Settings:
    recordings_dir: str | None = None
    transcripts_dir: str | None = None
    accuracy: str = DEFAULT_MODEL
    autostart: bool = False
    was_running: bool = False  # running when the app last quit: resume on next launch
    cpu_threads: int | None = None  # CPU cores in all, chosen by staff at any time; None: all of them
    speed_checked_with: str | None = None  # accuracy the last speed check was run with
    speed_results: dict[int, float] = field(default_factory=dict)  # cores -> seconds for a 5-minute call
    redo_older: bool = False  # redo transcripts made with older settings when there is nothing new

    @classmethod
    def load(cls, path: Path) -> "Settings":
        raw = load_json(path, {})
        s = cls()
        if not isinstance(raw, dict):
            return s
        for name in ("recordings_dir", "transcripts_dir"):
            if isinstance(raw.get(name), str) and raw[name]:
                setattr(s, name, raw[name])
        if raw.get("accuracy") in MODELS:
            s.accuracy = raw["accuracy"]
        for name in ("autostart", "was_running", "redo_older"):
            if isinstance(raw.get(name), bool):
                setattr(s, name, raw[name])
        threads = raw.get("cpu_threads")
        if _valid_threads(threads) and not _from_version_1_1(raw):
            s.cpu_threads = threads
        if raw.get("speed_checked_with") in MODELS:
            s.speed_checked_with = raw["speed_checked_with"]
        results = raw.get("speed_results")
        if isinstance(results, dict):
            for cores, seconds in results.items():
                cores = int(cores) if isinstance(cores, str) and cores.isdigit() else None
                if _valid_threads(cores) and _valid_seconds(seconds):
                    s.speed_results[cores] = float(seconds)
        return s

    def save(self, path: Path) -> None:
        data = asdict(self)
        data["speed_results"] = {str(k): v for k, v in sorted(self.speed_results.items())}
        save_json(path, data)


def _from_version_1_1(raw: dict) -> bool:
    """1.1 saved `seconds_per_five_minutes` in every settings file; later versions never do.

    Its `cpu_threads` meant cores for the one recording at a time (the default 4, or the best
    for one recording), not cores in all, so it is not carried over.
    """
    return "seconds_per_five_minutes" in raw


def _valid_threads(value) -> bool:
    return type(value) is int and 1 <= value <= 64


def _valid_seconds(value) -> bool:
    return type(value) in (int, float) and value > 0
