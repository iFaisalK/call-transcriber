import plistlib
import sys

import pytest

from call_transcriber.core.autostart import Autostart, default_launch_command


class FakeRegistry:
    def __init__(self):
        self.values = {}

    def get(self, name):
        return self.values.get(name)

    def set(self, name, value):
        self.values[name] = value

    def delete(self, name):
        self.values.pop(name, None)


APP = "/Applications/Call Transcriber.app/Contents/MacOS/Call Transcriber"


# --- macOS: a LaunchAgent in ~/Library/LaunchAgents ---------------------------------------------

def test_macos_enable_writes_a_launch_agent_that_runs_at_login(tmp_path):
    a = Autostart(platform="darwin", launch_command=[APP], launch_agents_dir=tmp_path)
    a.enable()
    (plist,) = tmp_path.iterdir()
    data = plistlib.loads(plist.read_bytes())
    assert data["ProgramArguments"] == [APP, "--autostart"]
    assert data["RunAtLoad"] is True
    assert a.is_enabled()


def test_macos_disable_removes_the_launch_agent(tmp_path):
    a = Autostart(platform="darwin", launch_command=[APP], launch_agents_dir=tmp_path)
    a.enable()
    a.disable()
    assert list(tmp_path.iterdir()) == []
    assert not a.is_enabled()


def test_disable_when_not_enabled_is_harmless(tmp_path):
    Autostart(platform="darwin", launch_command=[APP], launch_agents_dir=tmp_path / "none").disable()
    Autostart(platform="win32", launch_command=["x.exe"], registry=FakeRegistry()).disable()


def test_macos_enable_again_updates_a_moved_app(tmp_path):
    Autostart(platform="darwin", launch_command=["/old/place"], launch_agents_dir=tmp_path).enable()
    Autostart(platform="darwin", launch_command=[APP], launch_agents_dir=tmp_path).enable()
    (plist,) = tmp_path.iterdir()
    assert plistlib.loads(plist.read_bytes())["ProgramArguments"][0] == APP


# --- Windows: the per-user Run key -------------------------------------------------------------

def test_windows_enable_registers_a_quoted_command(tmp_path):
    reg = FakeRegistry()
    a = Autostart(platform="win32", launch_command=[r"C:\Users\amy\AppData\Local\Programs\Call Transcriber\CallTranscriber.exe"], registry=reg)
    a.enable()
    assert reg.values == {
        "Call Transcriber": r'"C:\Users\amy\AppData\Local\Programs\Call Transcriber\CallTranscriber.exe" --autostart'
    }
    assert a.is_enabled()
    a.disable()
    assert reg.values == {} and not a.is_enabled()


@pytest.mark.skipif(sys.platform != "win32", reason="real Windows registry")
def test_windows_real_registry_round_trip():
    a = Autostart(launch_command=[r"C:\Test\CallTranscriber.exe"], value_name="Call Transcriber (test)")
    try:
        a.enable()
        assert a.is_enabled()
    finally:
        a.disable()
    assert not a.is_enabled()


# --- what gets launched -----------------------------------------------------------------------

def test_packaged_app_launches_itself(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert default_launch_command() == [sys.executable]


def test_development_copy_launches_the_module(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert default_launch_command() == [sys.executable, "-m", "call_transcriber"]
