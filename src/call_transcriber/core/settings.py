"""Per-user settings and the per-user app data folder."""

from __future__ import annotations

import os
import sys
from dataclasses import asdict, dataclass, fields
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

    @classmethod
    def load(cls, path: Path) -> "Settings":
        raw = load_json(path, {})
        settings = cls()
        if not isinstance(raw, dict):
            return settings
        for f in fields(cls):
            value = raw.get(f.name)
            default = getattr(settings, f.name)
            if f.name.endswith("_dir"):
                if isinstance(value, str) and value:
                    setattr(settings, f.name, value)
            elif isinstance(value, type(default)):
                setattr(settings, f.name, value)
        if settings.accuracy not in MODELS:
            settings.accuracy = DEFAULT_MODEL
        return settings

    def save(self, path: Path) -> None:
        save_json(path, asdict(self))
