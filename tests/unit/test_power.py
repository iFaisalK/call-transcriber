import os
import subprocess
import sys

import pytest

from call_transcriber.core.power import make_keep_awake


def assertions():
    """This process's power assertions only (a running copy of the app holds its own)."""
    out = subprocess.run(["pmset", "-g", "assertions"], capture_output=True, text=True).stdout
    return "\n".join(line for line in out.splitlines() if f"pid {os.getpid()}(" in line)


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS power assertions")
def test_macos_holds_a_sleep_assertion_only_while_busy():
    keep_awake = make_keep_awake()
    try:
        keep_awake(True)
        assert "Call Transcriber is transcribing recordings" in assertions()
        keep_awake(True)  # repeated calls do not stack up
        assert assertions().count("Call Transcriber is transcribing recordings") == 1
    finally:
        keep_awake(False)
    assert "Call Transcriber is transcribing recordings" not in assertions()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows execution state")
def test_windows_sets_and_clears_the_execution_state():
    keep_awake = make_keep_awake()
    keep_awake(True)
    keep_awake(False)


def test_unknown_platforms_get_a_harmless_no_op():
    keep_awake = make_keep_awake(platform="sunos5")
    keep_awake(True)
    keep_awake(False)
