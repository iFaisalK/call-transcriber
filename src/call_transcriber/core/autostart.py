"""Start automatically when the user logs in.

Windows: a value under HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run.
macOS: a LaunchAgent plist in ~/Library/LaunchAgents (picked up at the next login).
Both launch the app with --autostart, which starts it hidden in the tray / menu bar.
"""

from __future__ import annotations

import plistlib
import sys
from pathlib import Path

AUTOSTART_FLAG = "--autostart"
VALUE_NAME = "Call Transcriber"
AGENT_LABEL = "com.calltranscriber.app"
_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def default_launch_command() -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable]
    return [sys.executable, "-m", "call_transcriber"]


class _WindowsRunKey:
    def __init__(self):
        import winreg

        self._winreg = winreg

    def _key(self, write: bool):
        access = self._winreg.KEY_SET_VALUE if write else self._winreg.KEY_READ
        return self._winreg.CreateKeyEx(self._winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, access)

    def get(self, name):
        try:
            with self._key(False) as key:
                return self._winreg.QueryValueEx(key, name)[0]
        except OSError:
            return None

    def set(self, name, value):
        with self._key(True) as key:
            self._winreg.SetValueEx(key, name, 0, self._winreg.REG_SZ, value)

    def delete(self, name):
        try:
            with self._key(True) as key:
                self._winreg.DeleteValue(key, name)
        except FileNotFoundError:
            pass


class Autostart:
    def __init__(self, platform: str = sys.platform, launch_command: list[str] | None = None,
                 launch_agents_dir: Path | None = None, registry=None, value_name: str = VALUE_NAME):
        self._platform = platform
        self._command = list(launch_command or default_launch_command()) + [AUTOSTART_FLAG]
        self._agents = Path(launch_agents_dir or Path.home() / "Library" / "LaunchAgents")
        self._registry = registry
        self._value_name = value_name

    @property
    def _plist(self) -> Path:
        return self._agents / f"{AGENT_LABEL}.plist"

    def _reg(self):
        if self._registry is None:
            self._registry = _WindowsRunKey()
        return self._registry

    def enable(self) -> None:
        if self._platform == "win32":
            self._reg().set(self._value_name, " ".join(f'"{p}"' if i == 0 else p
                                                       for i, p in enumerate(self._command)))
        elif self._platform == "darwin":
            self._agents.mkdir(parents=True, exist_ok=True)
            self._plist.write_bytes(plistlib.dumps({
                "Label": AGENT_LABEL,
                "ProgramArguments": self._command,
                "RunAtLoad": True,
                "ProcessType": "Interactive",
            }))

    def disable(self) -> None:
        if self._platform == "win32":
            self._reg().delete(self._value_name)
        elif self._platform == "darwin":
            self._plist.unlink(missing_ok=True)

    def is_enabled(self) -> bool:
        if self._platform == "win32":
            return self._reg().get(self._value_name) is not None
        if self._platform == "darwin":
            return self._plist.exists()
        return False
