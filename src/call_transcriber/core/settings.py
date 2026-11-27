"""Per-user settings and the per-user app data folder."""

from __future__ import annotations

import os
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Mapping

from .engine import CPU_THREADS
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
    cpu_threads: int = CPU_THREADS  # chosen by staff after "Check speed"
    speed_checked_with: str | None = None  # accuracy the chosen speed was measured with
    seconds_per_five_minutes: float | None = None  # measured time for a 5-minute call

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
        for name in ("autostart", "was_running"):
            if isinstance(raw.get(name), bool):
                setattr(s, name, raw[name])
        threads = raw.get("cpu_threads")
        if type(threads) is int and 1 <= threads <= 64:
            s.cpu_threads = threads
        if raw.get("speed_checked_with") in MODELS:
            s.speed_checked_with = raw["speed_checked_with"]
        seconds = raw.get("seconds_per_five_minutes")
        if type(seconds) in (int, float) and seconds > 0:
            s.seconds_per_five_minutes = float(seconds)
        return s

    def save(self, path: Path) -> None:
        save_json(path, asdict(self))
