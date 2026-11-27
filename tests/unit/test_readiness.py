import os

import pytest

from call_transcriber.core.readiness import ReadinessChecker, can_open_for_reading


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def make(opens=True):
    clock = FakeClock()
    state = {"opens": opens}
    checker = ReadinessChecker(settle_seconds=10, clock=clock, can_open=lambda path: state["opens"])
    return checker, clock, state


def test_a_file_seen_for_the_first_time_is_not_ready():
    checker, _, _ = make()
    assert not checker.is_ready("a.wav", size=100, mtime_ns=1)


def test_an_unchanged_file_is_not_ready_before_ten_seconds():
    checker, clock, _ = make()
    checker.is_ready("a.wav", 100, 1)
    clock.advance(9.9)
    assert not checker.is_ready("a.wav", 100, 1)


def test_an_unchanged_file_that_opens_is_ready_after_ten_seconds():
    checker, clock, _ = make()
    checker.is_ready("a.wav", 100, 1)
    clock.advance(10)
    assert checker.is_ready("a.wav", 100, 1)


def test_a_growing_file_restarts_the_wait():
    checker, clock, _ = make()
    checker.is_ready("a.wav", 100, 1)
    clock.advance(8)
    assert not checker.is_ready("a.wav", 200, 1)
    clock.advance(8)
    assert not checker.is_ready("a.wav", 200, 1)
    clock.advance(2)
    assert checker.is_ready("a.wav", 200, 1)


def test_a_new_modified_time_restarts_the_wait():
    checker, clock, _ = make()
    checker.is_ready("a.wav", 100, 1)
    clock.advance(10)
    assert not checker.is_ready("a.wav", 100, 2)


def test_a_stable_file_that_cannot_be_opened_is_not_ready_until_it_can():
    # Windows: a recorder still writing the file may hold it locked.
    checker, clock, state = make(opens=False)
    checker.is_ready("a.wav", 100, 1)
    clock.advance(30)
    assert not checker.is_ready("a.wav", 100, 1)
    state["opens"] = True
    assert checker.is_ready("a.wav", 100, 1)


def test_files_are_tracked_independently():
    checker, clock, _ = make()
    checker.is_ready("a.wav", 100, 1)
    clock.advance(10)
    checker.is_ready("b.wav", 100, 1)
    assert checker.is_ready("a.wav", 100, 1)
    assert not checker.is_ready("b.wav", 100, 1)


def test_forget_drops_what_was_seen():
    checker, clock, _ = make()
    checker.is_ready("a.wav", 100, 1)
    clock.advance(10)
    checker.forget("a.wav")
    assert not checker.is_ready("a.wav", 100, 1)


def test_can_open_a_normal_file(tmp_path):
    f = tmp_path / "a.wav"
    f.write_bytes(b"RIFF")
    assert can_open_for_reading(f)


def test_cannot_open_a_missing_file(tmp_path):
    assert not can_open_for_reading(tmp_path / "gone.wav")


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="needs POSIX permissions, not root")
def test_cannot_open_an_unreadable_file(tmp_path):
    f = tmp_path / "locked.wav"
    f.write_bytes(b"RIFF")
    f.chmod(0)
    try:
        assert not can_open_for_reading(f)
    finally:
        f.chmod(0o600)


def test_with_no_settle_time_a_file_that_opens_is_ready_at_once():
    # Used by the self-test, which writes its own samples and need not wait.
    checker = ReadinessChecker(settle_seconds=0, clock=FakeClock(), can_open=lambda p: True)
    assert checker.is_ready("a.wav", 100, 1)


@pytest.mark.skipif(os.name != "nt", reason="Windows share-mode locking")
def test_a_file_locked_by_its_writer_on_windows_cannot_be_opened(tmp_path):
    import ctypes
    from ctypes import wintypes

    f = tmp_path / "recording.wav"
    f.write_bytes(b"RIFF")
    create = ctypes.windll.kernel32.CreateFileW
    create.restype = wintypes.HANDLE
    GENERIC_WRITE, NO_SHARING, OPEN_EXISTING = 0x40000000, 0, 3
    handle = create(str(f), GENERIC_WRITE, NO_SHARING, None, OPEN_EXISTING, 0, None)
    assert handle not in (None, wintypes.HANDLE(-1).value)
    try:
        assert not can_open_for_reading(f)
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)
    assert can_open_for_reading(f)


def test_a_stable_file_that_never_opens_is_reported_unreadable_after_ten_minutes():
    clock = FakeClock()
    checker = ReadinessChecker(settle_seconds=10, clock=clock, can_open=lambda p: False)
    assert checker.check("a.wav", 1, 1) == "wait"
    clock.advance(10 + 599)
    assert checker.check("a.wav", 1, 1) == "wait"
    clock.advance(1)
    assert checker.check("a.wav", 1, 1) == "unreadable"


def test_observing_does_not_open_and_too_soon_covers_the_settle_time():
    opened = []
    clock = FakeClock()
    checker = ReadinessChecker(settle_seconds=10, clock=clock, can_open=lambda p: opened.append(p) or True)
    checker.observe("a.wav", 1, 1)
    assert opened == [] and checker.too_soon("a.wav")
    clock.advance(10)
    assert not checker.too_soon("a.wav")
    assert checker.check("a.wav", 1, 1) == "ready"
