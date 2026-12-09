import os
import threading
import time
from datetime import datetime
from pathlib import Path

import pytest

from call_transcriber import __version__
from call_transcriber.core.combined import COMBINED_TXT
from call_transcriber.core.engine import RecordingError, StopRequested, TranscriptionResult
from call_transcriber.core.failures import FailureStore
from call_transcriber.core.service import Service
from call_transcriber.core.stats import DailyCounter
from call_transcriber.core.transcript import Segment, format_transcript


class FakeClock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class FakeTranscriber:
    """Says the file's name back; raises whatever `errors` maps a file name to."""

    model_name = "fake.en"

    def __init__(self, errors=None, on_call=None):
        self.calls = []
        self.errors = errors or {}
        self.on_call = on_call

    def transcribe(self, path, should_stop):
        path = Path(path)
        self.calls.append(path.name)
        if self.on_call:
            self.on_call(path, should_stop)
        if should_stop():
            raise StopRequested()
        if path.name in self.errors:
            raise self.errors[path.name]
        return TranscriptionResult(65.0, [Segment(0.0, 2.0, f"Words from {path.name}.")])


class Rig:
    def __init__(self, tmp_path, transcriber=None, scan_interval=30, settle=10, redo=False):
        self.redo = redo
        self.rec = tmp_path / "rec"
        self.out = tmp_path / "out"
        self.data = tmp_path / "appdata"
        self.rec.mkdir()
        self.clock = FakeClock()
        self.transcriber = transcriber or FakeTranscriber()
        self.factory_calls = 0
        self.awake = []
        self.statuses = []
        self.scan_interval = scan_interval
        self.settle = settle
        self.service = self.new_service()

    def factory(self):
        self.factory_calls += 1
        return self.transcriber

    def new_service(self):
        return Service(
            self.rec,
            self.out,
            self.factory,
            FailureStore(self.data / "failures.json"),
            DailyCounter(self.data / "stats.json"),
            scan_interval=self.scan_interval,
            settle_seconds=self.settle,
            clock=self.clock,
            now=lambda: datetime(2026, 11, 27, 9, 30, 0),
            keep_awake=self.awake.append,
            on_status=self.statuses.append,
            redo_older=self.redo,
        )

    def add(self, rel, mtime=None, data=b"audio"):
        path = self.rec / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        if mtime is not None:
            os.utime(path, (mtime, mtime))
        return path

    def run_until_idle(self, max_steps=50):
        """Step, letting fake time pass whenever there is nothing ready, until no work remains."""
        for _ in range(max_steps):
            if not self.service.step():
                if self.service.status.waiting == 0:
                    return
                self.clock.advance(self.settle)
        raise AssertionError("did not become idle")


@pytest.fixture
def rig(tmp_path):
    r = Rig(tmp_path)
    r.service.prepare()
    return r


# --- catch-up and ordering ---------------------------------------------------------------

def test_catches_up_on_existing_recordings_oldest_first(rig):
    rig.add("new.wav", mtime=3_000)
    rig.add("sub/old.wav", mtime=1_000)
    rig.add("mid.mp3", mtime=2_000)
    rig.run_until_idle()
    assert rig.transcriber.calls == ["old.wav", "mid.mp3", "new.wav"]


def test_nothing_is_transcribed_until_the_file_has_settled(rig):
    rig.add("a.wav")
    assert rig.service.step() is False
    rig.clock.advance(9)
    assert rig.service.step() is False
    rig.clock.advance(1)
    assert rig.service.step() is True


def test_writes_a_mirrored_transcript_with_header_and_segments(rig):
    rig.add("2026/agent-7/call 1.wav")
    rig.run_until_idle()
    text = (rig.out / "2026" / "agent-7" / "call 1.txt").read_text(encoding="utf-8")
    assert text.splitlines() == [
        "Recording: 2026/agent-7/call 1.wav",
        "Length: 01:05",
        "Transcribed: 2026-11-27 09:30:00",
        "Model: fake.en",
        f"App version: {__version__}",
        "",
        "[00:00] Words from call 1.wav.",
    ]


def test_the_model_is_loaded_once_for_many_files(rig):
    for i in range(3):
        rig.add(f"c{i}.wav")
    rig.run_until_idle()
    assert rig.factory_calls == 1
    assert len(rig.transcriber.calls) == 3


# --- never repeating work ----------------------------------------------------------------

def test_recordings_that_already_have_a_transcript_are_skipped(rig):
    rig.add("sub/done.wav")
    (rig.out / "sub").mkdir(parents=True)
    (rig.out / "sub" / "done.txt").write_text("existing", encoding="utf-8")
    rig.add("todo.wav")
    rig.run_until_idle()
    assert rig.transcriber.calls == ["todo.wav"]
    assert (rig.out / "sub" / "done.txt").read_text(encoding="utf-8") == "existing"


def test_a_second_run_over_the_same_folder_does_nothing(rig):
    rig.add("a.wav")
    rig.add("b.wav")
    rig.run_until_idle()
    rig.transcriber.calls.clear()
    second = rig.new_service()
    second.prepare()
    rig.service = second
    rig.run_until_idle()
    assert rig.transcriber.calls == []


def test_same_named_recordings_both_get_a_transcript(rig):
    rig.add("call.wav", mtime=1_000)
    rig.add("call.mp3", mtime=2_000)
    rig.run_until_idle()
    assert (rig.out / "call.txt").read_text(encoding="utf-8").startswith("Recording: call.wav\n")
    assert (rig.out / "call.mp3.txt").read_text(encoding="utf-8").startswith("Recording: call.mp3\n")


# --- watching for new recordings -------------------------------------------------------------

def test_a_new_recording_is_found_by_the_next_scan(rig):
    rig.add("first.wav")
    rig.run_until_idle()
    rig.clock.advance(30)
    rig.service.step()  # a scan happens here; the next is due 30 s later
    rig.add("later.wav")
    rig.clock.advance(29)
    rig.service.step()
    assert rig.service.status.waiting == 0  # not scanned yet
    rig.clock.advance(1)
    rig.service.step()
    assert rig.service.status.waiting == 1
    rig.run_until_idle()
    assert rig.transcriber.calls == ["first.wav", "later.wav"]


def test_a_file_still_growing_waits_until_it_stops_changing(rig):
    path = rig.add("growing.wav", data=b"a")
    rig.service.step()
    rig.clock.advance(10)
    path.write_bytes(b"aaaa")  # still being written
    assert rig.service.step() is False
    rig.clock.advance(10)
    assert rig.service.step() is True


# --- failures --------------------------------------------------------------------------------

def test_a_bad_recording_is_listed_with_its_reason_and_others_continue(tmp_path):
    rig = Rig(tmp_path, FakeTranscriber(errors={"bad.wav": RecordingError("Not a valid audio file")}))
    rig.service.prepare()
    rig.add("bad.wav", mtime=1_000)
    rig.add("good.wav", mtime=2_000)
    rig.run_until_idle()
    failures = rig.service.failures()
    assert [(f.name, f.reason) for f in failures] == [("bad.wav", "Not a valid audio file")]
    assert (rig.out / "good.txt").exists()
    assert not (rig.out / "bad.txt").exists()
    assert rig.service.status.failed == 1


def test_a_failed_recording_is_not_retried_while_unchanged(tmp_path):
    rig = Rig(tmp_path, FakeTranscriber(errors={"bad.wav": RecordingError("corrupt")}))
    rig.service.prepare()
    rig.add("bad.wav")
    rig.run_until_idle()
    for _ in range(5):
        rig.clock.advance(30)
        rig.service.step()
    assert rig.transcriber.calls == ["bad.wav"]


def test_a_failed_recording_is_retried_once_it_changes(tmp_path):
    transcriber = FakeTranscriber(errors={"bad.wav": RecordingError("corrupt")})
    rig = Rig(tmp_path, transcriber)
    rig.service.prepare()
    path = rig.add("bad.wav", mtime=1_000)
    rig.run_until_idle()
    del transcriber.errors["bad.wav"]
    path.write_bytes(b"a better copy")
    os.utime(path, (2_000, 2_000))
    rig.clock.advance(30)
    rig.run_until_idle()
    assert transcriber.calls == ["bad.wav", "bad.wav"]
    assert (rig.out / "bad.txt").exists()
    assert rig.service.failures() == []


def test_the_failed_list_survives_a_restart_and_is_not_retried(tmp_path):
    rig = Rig(tmp_path, FakeTranscriber(errors={"bad.wav": RecordingError("corrupt")}))
    rig.service.prepare()
    rig.add("bad.wav")
    rig.run_until_idle()
    rig.service = rig.new_service()
    rig.service.prepare()
    rig.run_until_idle()
    assert rig.transcriber.calls == ["bad.wav"]
    assert [f.name for f in rig.service.failures()] == ["bad.wav"]


def test_a_failed_recording_that_is_deleted_leaves_the_list(tmp_path):
    rig = Rig(tmp_path, FakeTranscriber(errors={"bad.wav": RecordingError("corrupt")}))
    rig.service.prepare()
    path = rig.add("bad.wav")
    rig.run_until_idle()
    path.unlink()
    rig.clock.advance(30)
    rig.service.step()
    assert rig.service.failures() == []


def test_a_file_that_vanishes_mid_way_is_dropped_not_failed(tmp_path):
    def delete_it(path, should_stop):
        path.unlink()
        raise FileNotFoundError(path)

    rig = Rig(tmp_path, FakeTranscriber(on_call=delete_it))
    rig.service.prepare()
    rig.add("moved.wav")
    rig.run_until_idle()
    assert rig.service.failures() == []
    assert rig.service.status.waiting == 0


def test_an_unreadable_file_that_is_still_there_is_failed(tmp_path):
    rig = Rig(tmp_path, FakeTranscriber(errors={"locked.wav": PermissionError(13, "Permission denied")}))
    rig.service.prepare()
    rig.add("locked.wav")
    rig.run_until_idle()
    (failure,) = rig.service.failures()
    assert "Permission denied" in failure.reason


def test_an_unexpected_engine_error_fails_the_file_and_moves_on(tmp_path):
    rig = Rig(tmp_path, FakeTranscriber(errors={"odd.wav": RuntimeError("boom")}))
    rig.service.prepare()
    rig.add("odd.wav", mtime=1_000)
    rig.add("fine.wav", mtime=2_000)
    rig.run_until_idle()
    assert [f.name for f in rig.service.failures()] == ["odd.wav"]
    assert (rig.out / "fine.txt").exists()


# --- folders that come and go (network shares) ---------------------------------------------

def test_an_unreachable_recordings_folder_is_reported_and_keeps_the_failed_list(tmp_path):
    rig = Rig(tmp_path, FakeTranscriber(errors={"bad.wav": RecordingError("corrupt")}))
    rig.service.prepare()
    rig.add("bad.wav")
    rig.run_until_idle()
    rig.rec.rename(tmp_path / "rec-offline")
    rig.clock.advance(30)
    rig.service.step()
    assert "recordings folder" in rig.service.status.message.lower()
    assert len(rig.service.failures()) == 1
    (tmp_path / "rec-offline").rename(rig.rec)
    rig.clock.advance(30)
    rig.service.step()
    assert rig.service.status.message is None


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="needs POSIX permissions, not root")
def test_an_unwritable_transcripts_folder_keeps_the_file_queued_not_failed(rig):
    rig.add("a.wav")
    rig.out.chmod(0o500)
    try:
        rig.service.step()
        rig.clock.advance(10)
        rig.service.step()
        assert rig.service.failures() == []
        assert rig.service.status.waiting == 1
        assert "transcripts folder" in rig.service.status.message.lower()
    finally:
        rig.out.chmod(0o700)
    rig.clock.advance(30)
    rig.run_until_idle()
    assert (rig.out / "a.txt").exists()
    assert rig.service.status.message is None


def test_the_transcripts_folder_is_created_if_missing(rig):
    rig.add("a.wav")
    rig.run_until_idle()
    assert (rig.out / "a.txt").exists()


# --- start-up housekeeping, counts and keep-awake ---------------------------------------------

def test_prepare_removes_leftover_temp_files(tmp_path):
    rig = Rig(tmp_path)
    (rig.out / "sub").mkdir(parents=True)
    (rig.out / "sub" / "x.txt.partial").write_text("half")
    rig.service.prepare()
    assert not (rig.out / "sub" / "x.txt.partial").exists()


def test_status_counts_waiting_done_and_failed(tmp_path):
    rig = Rig(tmp_path, FakeTranscriber(errors={"bad.wav": RecordingError("corrupt")}))
    rig.service.prepare()
    rig.add("bad.wav", mtime=1_000)
    rig.add("a.wav", mtime=2_000)
    rig.add("b.wav", mtime=3_000)
    rig.service.step()
    assert rig.service.status.waiting == 3
    rig.run_until_idle()
    s = rig.service.status
    assert (s.waiting, s.done_today, s.failed, s.current) == (0, 2, 1, None)


def test_status_names_the_file_being_transcribed(tmp_path):
    seen = []
    rig = Rig(tmp_path, FakeTranscriber(on_call=lambda p, stop: seen.append(rig.service.status.current)))
    rig.service.prepare()
    rig.add("sub/now.wav")
    rig.run_until_idle()
    assert seen == ["sub/now.wav"]


def test_keeps_the_computer_awake_only_while_work_is_queued(rig):
    rig.add("a.wav")
    rig.service.step()
    assert rig.awake[-1] is True
    rig.run_until_idle()
    rig.service.step()
    assert rig.awake[-1] is False


# --- running in the background, Start and Stop ------------------------------------------------

def wait_for(condition, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return False


def test_runs_in_a_background_thread_until_stopped(tmp_path):
    rig = Rig(tmp_path, scan_interval=0.05, settle=0)
    rig.service = Service(rig.rec, rig.out, rig.factory, FailureStore(rig.data / "f.json"),
                          DailyCounter(rig.data / "s.json"), scan_interval=0.05, settle_seconds=0,
                          keep_awake=rig.awake.append)
    rig.add("a.wav")
    rig.service.start()
    try:
        assert wait_for(lambda: (rig.out / "a.txt").exists())
        assert rig.service.status.state == "running"
    finally:
        assert rig.service.stop(timeout=5)
    assert rig.service.status.state == "stopped"
    assert rig.awake[-1] is False


def test_stop_abandons_the_current_file_without_any_output(tmp_path):
    started = threading.Event()

    def slow(path, should_stop):
        started.set()
        while not should_stop():
            time.sleep(0.01)

    rig = Rig(tmp_path, FakeTranscriber(on_call=slow))
    service = Service(rig.rec, rig.out, rig.factory, FailureStore(rig.data / "f.json"),
                      DailyCounter(rig.data / "s.json"), scan_interval=0.05, settle_seconds=0)
    rig.add("long.wav")
    service.start()
    assert started.wait(5)
    t0 = time.monotonic()
    assert service.stop(timeout=5)
    assert time.monotonic() - t0 < 2
    assert list(rig.out.rglob("*")) == []
    assert service.failures() == []

    # On the next Start the abandoned file is redone.
    rig.transcriber.on_call = None
    again = Service(rig.rec, rig.out, rig.factory, FailureStore(rig.data / "f.json"),
                    DailyCounter(rig.data / "s.json"), scan_interval=0.05, settle_seconds=0)
    again.start()
    try:
        assert wait_for(lambda: (rig.out / "long.txt").exists())
    finally:
        again.stop(timeout=5)


def test_a_model_that_will_not_load_stops_with_a_message(tmp_path):
    def broken_factory():
        raise RuntimeError("model file damaged")

    rig = Rig(tmp_path)
    statuses = []
    service = Service(rig.rec, rig.out, broken_factory, FailureStore(rig.data / "f.json"),
                      DailyCounter(rig.data / "s.json"), on_status=statuses.append)
    service.start()
    assert wait_for(lambda: service.status.state == "stopped" and service.status.message)
    assert "model file damaged" in service.status.message
    service.stop(timeout=5)


def test_status_changes_are_reported(rig):
    rig.add("a.wav")
    rig.run_until_idle()
    currents = [s.current for s in rig.statuses]
    assert "a.wav" in currents
    assert rig.statuses[-1].current is None


def test_the_computer_is_kept_awake_while_a_file_is_being_transcribed(tmp_path):
    seen = []
    rig = Rig(tmp_path, FakeTranscriber(on_call=lambda p, stop: seen.append(rig.awake[-1] if rig.awake else None)),
              settle=0)
    rig.service.prepare()
    rig.add("a.wav")
    rig.service.step()  # found and transcribed in one step
    assert seen == [True]
    assert rig.awake[-1] is False


# --- robustness (from review) ---------------------------------------------------------------

posix_only = pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="needs POSIX permissions, not root")


@posix_only
def test_a_transcript_that_could_not_be_saved_is_saved_later_without_transcribing_again(rig):
    rig.add("a.wav")
    rig.out.chmod(0o500)
    try:
        rig.service.step()
        rig.clock.advance(10)
        rig.service.step()
    finally:
        rig.out.chmod(0o700)
    rig.clock.advance(30)
    rig.run_until_idle()
    assert (rig.out / "a.txt").exists()
    assert rig.transcriber.calls == ["a.wav"]


@posix_only
def test_a_name_too_long_for_the_disk_fails_that_recording_and_the_queue_moves_on(rig):
    long_name = "x" * 246 + ".wav"  # fine as a recording, too long once ".txt.partial" is added
    rig.add(long_name, mtime=1_000)
    rig.add("b.wav", mtime=2_000)
    rig.run_until_idle()
    assert (rig.out / "b.txt").exists()
    (failure,) = rig.service.failures()
    assert failure.name == long_name and "too long" in failure.reason
    assert rig.transcriber.calls.count(long_name) == 1


def test_a_file_where_a_transcript_folder_should_be_fails_that_recording_once(rig):
    rig.out.mkdir(exist_ok=True)
    (rig.out / "sub").write_text("a file, not a folder")
    rig.add("sub/a.wav", mtime=1_000)
    rig.add("b.wav", mtime=2_000)
    rig.run_until_idle()
    for _ in range(3):
        rig.clock.advance(30)
        rig.service.step()
    assert rig.transcriber.calls == ["a.wav", "b.wav"]
    (failure,) = rig.service.failures()
    assert failure.name == "sub/a.wav" and "folder" in failure.reason


@posix_only
def test_failing_to_save_the_failed_list_does_not_stop_the_work(tmp_path):
    rig = Rig(tmp_path, FakeTranscriber(errors={"bad.wav": RecordingError("corrupt")}))
    rig.service.prepare()
    rig.data.mkdir(parents=True, exist_ok=True)
    rig.add("bad.wav", mtime=1_000)
    rig.add("good.wav", mtime=2_000)
    rig.data.chmod(0o500)
    try:
        rig.run_until_idle()
    finally:
        rig.data.chmod(0o700)
    assert (rig.out / "good.txt").exists()
    assert [f.name for f in rig.service.failures()] == ["bad.wav"]


def test_an_unexpected_error_in_the_worker_is_reported_and_work_continues(tmp_path):
    rig = Rig(tmp_path)
    service = Service(rig.rec, rig.out, rig.factory, FailureStore(rig.data / "f.json"),
                      DailyCounter(rig.data / "s.json"), scan_interval=0.05, settle_seconds=0, idle_wait=0.02)
    real_scan, calls = service._scan, {"n": 0}

    def flaky_scan():
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("disk hiccup")
        real_scan()

    service._scan = flaky_scan
    rig.add("a.wav")
    service.start()
    try:
        assert wait_for(lambda: (rig.out / "a.txt").exists())
        assert service.status.state == "running"
    finally:
        service.stop(timeout=5)


def test_a_file_that_stays_locked_is_eventually_listed_as_unreadable(tmp_path):
    rig = Rig(tmp_path)
    rig.service = Service(rig.rec, rig.out, rig.factory, FailureStore(rig.data / "f.json"),
                          DailyCounter(rig.data / "s.json"), clock=rig.clock, keep_awake=rig.awake.append,
                          can_open=lambda path: not str(path).endswith("locked.wav"))
    rig.service.prepare()
    rig.add("locked.wav")
    rig.service.step()
    rig.clock.advance(10 * 60)
    rig.service.step()
    assert rig.service.failures() == []  # ten minutes stable but locked: still waiting
    rig.clock.advance(10)
    rig.service.step()
    (failure,) = rig.service.failures()
    assert "open" in failure.reason
    assert rig.transcriber.calls == []
    assert rig.awake[-1] is False


def test_a_brief_lock_while_reading_is_retried_not_failed(tmp_path):
    attempts = {"n": 0}

    def locked_once(path, should_stop):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise PermissionError(13, "The process cannot access the file")

    rig = Rig(tmp_path, FakeTranscriber(on_call=locked_once))
    rig.service.prepare()
    rig.add("a.wav")
    rig.run_until_idle()
    assert (rig.out / "a.txt").exists()
    assert rig.service.failures() == []


def test_a_file_that_changes_while_being_transcribed_is_redone(tmp_path):
    def grows_once(path, should_stop):
        if rig.transcriber.calls.count(path.name) == 1:
            with open(path, "ab") as handle:
                handle.write(b"more audio")

    rig = Rig(tmp_path, FakeTranscriber(on_call=grows_once))
    rig.service.prepare()
    rig.add("a.wav")
    rig.run_until_idle()
    assert rig.transcriber.calls == ["a.wav", "a.wav"]
    assert (rig.out / "a.txt").exists()


@posix_only
def test_a_subfolder_that_cannot_be_listed_keeps_its_failed_entries(tmp_path):
    rig = Rig(tmp_path, FakeTranscriber(errors={"bad.wav": RecordingError("corrupt")}))
    rig.service.prepare()
    rig.add("sub/bad.wav")
    rig.run_until_idle()
    (rig.rec / "sub").chmod(0)
    try:
        rig.clock.advance(30)
        rig.service.step()
        assert [f.name for f in rig.service.failures()] == ["sub/bad.wav"]
    finally:
        (rig.rec / "sub").chmod(0o700)
    rig.clock.advance(30)
    rig.run_until_idle()
    assert rig.transcriber.calls == ["bad.wav"]


def test_a_failed_recording_that_later_gets_a_transcript_leaves_the_list(tmp_path):
    rig = Rig(tmp_path, FakeTranscriber(errors={"bad.wav": RecordingError("corrupt")}))
    rig.service.prepare()
    rig.add("bad.wav")
    rig.run_until_idle()
    (rig.out / "bad.txt").write_text("transcribed by hand", encoding="utf-8")
    rig.clock.advance(30)
    rig.service.step()
    assert rig.service.failures() == []


def test_a_transcripts_folder_on_a_missing_share_is_reported_not_created(tmp_path):
    rig = Rig(tmp_path)
    rig.service = Service(rig.rec, tmp_path / "share-offline" / "out", rig.factory,
                          FailureStore(rig.data / "f.json"), DailyCounter(rig.data / "s.json"), clock=rig.clock)
    rig.service.prepare()
    rig.add("a.wav")
    rig.service.step()
    assert "transcripts folder" in rig.service.status.message.lower()
    assert not (tmp_path / "share-offline").exists()


def test_the_engine_is_closed_when_the_worker_stops(tmp_path):
    closed = []

    class Closable(FakeTranscriber):
        def close(self):
            closed.append(True)

    rig = Rig(tmp_path, Closable())
    service = Service(rig.rec, rig.out, rig.factory, FailureStore(rig.data / "f.json"),
                      DailyCounter(rig.data / "s.json"), scan_interval=0.05, settle_seconds=0, idle_wait=0.02)
    service.start()
    assert wait_for(lambda: service.status.state == "running")
    service.stop(timeout=5)
    assert closed == [True]


def test_a_transcript_made_with_another_model_is_kept_not_redone(rig):
    """Switching accuracy (say Standard to Fast) must not transcribe finished recordings again."""
    from call_transcriber.core.transcript import format_transcript

    rig.add("call.mp3", mtime=1_000)
    earlier = format_transcript("call.mp3", 30, datetime(2026, 11, 1), "small.en", [Segment(0, 1, "Hi.")])
    (rig.out / "call.txt").write_text(earlier, encoding="utf-8")
    rig.run_until_idle()
    assert rig.transcriber.calls == []
    assert (rig.out / "call.txt").read_text(encoding="utf-8") == earlier


# --- time left and CPU cores ----------------------------------------------------------------

def test_time_left_is_estimated_once_a_few_recordings_are_done(tmp_path):
    rigs = []
    r = Rig(tmp_path, transcriber=FakeTranscriber(on_call=lambda path, stop: rigs[0].clock.advance(2.0)))
    rigs.append(r)
    r.service.prepare()
    for i in range(6):
        r.add(f"c{i}.mp3", mtime=1_000 + i, data=b"x" * 1000)
    r.service.step()
    r.clock.advance(r.settle)
    assert r.service.status.seconds_left is None
    for _ in range(3):
        assert r.service.step() is True
    status = r.service.status
    assert status.waiting == 3
    assert status.seconds_left == pytest.approx(6.0)  # 3 files x 1000 bytes at 2 s per 1000 bytes


def test_no_time_left_once_the_queue_is_empty(tmp_path):
    rigs = []
    r = Rig(tmp_path, transcriber=FakeTranscriber(on_call=lambda path, stop: rigs[0].clock.advance(1.0)))
    rigs.append(r)
    r.service.prepare()
    for i in range(3):
        r.add(f"c{i}.mp3", mtime=1_000 + i)
    r.run_until_idle()
    assert r.service.status.seconds_left == 0


class ThreadAwareTranscriber(FakeTranscriber):
    def __init__(self):
        super().__init__()
        self.cpu_threads = 4
        self.threads_used = []

    def set_cpu_threads(self, n):
        self.cpu_threads = n

    def transcribe(self, path, should_stop):
        self.threads_used.append(self.cpu_threads)
        return super().transcribe(path, should_stop)


def test_a_new_core_count_applies_from_the_next_recording(tmp_path):
    r = Rig(tmp_path, transcriber=ThreadAwareTranscriber())
    r.service.prepare()
    for i in range(3):
        r.add(f"c{i}.mp3", mtime=1_000 + i)
    r.service.step()
    r.clock.advance(r.settle)
    assert r.service.step() is True
    r.service.set_cpu_threads(6)
    r.run_until_idle()
    assert r.transcriber.threads_used == [4, 6, 6]


def test_a_core_count_chosen_while_starting_is_not_lost(tmp_path):
    r = Rig(tmp_path, transcriber=ThreadAwareTranscriber())
    r.service.set_cpu_threads(2)  # before the engine exists
    r.service.prepare()
    r.add("c.mp3", mtime=1_000)
    r.run_until_idle()
    assert r.transcriber.threads_used == [2]


def test_engines_that_cannot_change_cores_are_left_alone(rig):
    rig.service.set_cpu_threads(6)
    rig.add("c.mp3", mtime=1_000)
    rig.run_until_idle()
    assert rig.transcriber.calls == ["c.mp3"]


# --- all transcripts in one text file and one PDF ---------------------------------------------------

def test_every_transcript_also_goes_into_the_combined_text_file(rig):
    rig.add("a.wav", mtime=1_000)
    rig.add("sub/b.wav", mtime=2_000)
    rig.run_until_idle()
    text = (rig.out / "All transcripts.txt").read_text(encoding="utf-8")
    assert text.index("Words from a.wav.") < text.index("Words from b.wav.")


def test_transcripts_made_before_are_added_to_the_combined_file(rig):
    from call_transcriber.core.transcript import format_transcript

    rig.add("old.wav", mtime=1_000)
    (rig.out / "old.txt").write_text(
        format_transcript("old.wav", 30, datetime(2026, 11, 1), "small.en", [Segment(0, 1, "From before.")]),
        encoding="utf-8")
    rig.run_until_idle()
    assert rig.transcriber.calls == []
    assert "From before." in (rig.out / "All transcripts.txt").read_text(encoding="utf-8")


def test_the_combined_pdf_is_made_once_the_queue_is_idle(rig):
    rig.add("a.wav", mtime=1_000)
    rig.run_until_idle()
    rig.service.step()
    assert (rig.out / "All transcripts.pdf").read_bytes().startswith(b"%PDF-")
    assert not list(rig.out.glob("*.partial"))


# --- several recordings at once ---------------------------------------------------------------------

class AsyncEngine:
    """An engine that works in the background: the test decides when each file is done."""

    model_name = "fake.en"

    def __init__(self, registry):
        self.path = None
        self.outcome = None
        self.busy = False
        self.cpu_threads = 2
        self.closed = False
        self.cancelled = []
        registry.append(self)

    def set_cpu_threads(self, n):
        self.cpu_threads = n

    def begin(self, path):
        self.path, self.outcome, self.busy = Path(path), None, True

    def done(self, exc=None):
        self.outcome = exc or TranscriptionResult(30.0, [Segment(0.0, 1.0, f"Words from {self.path.name}.")])

    def poll(self, timeout=0):
        if not self.busy or self.outcome is None:
            return None
        self.busy = False
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome

    def cancel(self):
        self.cancelled.append(self.path.name)
        self.busy = False

    def close(self):
        self.closed = True


class ParallelRig(Rig):
    def __init__(self, tmp_path, workers, settle=10):
        self.engines = []
        self.workers = workers
        super().__init__(tmp_path, settle=settle)

    def factory(self):
        self.factory_calls += 1
        return AsyncEngine(self.engines)

    def new_service(self):
        service = super().new_service()
        service.set_parallel(self.workers, 2)
        return service


@pytest.fixture
def prig(tmp_path):
    r = ParallelRig(tmp_path, workers=3)
    r.service.prepare()
    return r


def busy_names(r):
    return sorted(e.path.name for e in r.engines if e.busy)


def test_several_recordings_are_transcribed_at_once(prig):
    for i in range(5):
        prig.add(f"c{i}.wav", mtime=1_000 + i)
    prig.service.step()
    prig.clock.advance(prig.settle)
    assert prig.service.step() is True
    assert busy_names(prig) == ["c0.wav", "c1.wav", "c2.wav"]
    status = prig.service.status
    assert (status.current, status.others, status.waiting) == ("c0.wav", 2, 2)


def test_each_finished_recording_is_saved_and_its_engine_takes_the_next(prig):
    for i in range(4):
        prig.add(f"c{i}.wav", mtime=1_000 + i)
    prig.service.step()
    prig.clock.advance(prig.settle)
    prig.service.step()
    prig.engines[1].done()  # c1 finishes first
    prig.service.step()
    assert (prig.out / "c1.txt").read_text(encoding="utf-8").endswith("[00:00] Words from c1.wav.\n")
    assert not (prig.out / "c0.txt").exists()
    assert busy_names(prig) == ["c0.wav", "c2.wav", "c3.wav"]


def test_a_recording_is_never_given_to_two_engines(prig):
    prig.add("only.wav", mtime=1_000)
    prig.service.step()
    prig.clock.advance(prig.settle)
    for _ in range(3):
        prig.service.step()
    assert busy_names(prig) == ["only.wav"]


def test_stop_abandons_every_recording_in_progress(tmp_path):
    r = ParallelRig(tmp_path, workers=2, settle=0)
    for i in range(3):
        r.add(f"c{i}.wav", mtime=1_000 + i)
    r.service.start()
    assert wait_for(lambda: len(busy_names(r)) == 2)
    assert r.service.stop(timeout=5)
    assert sorted(n for e in r.engines for n in e.cancelled) == ["c0.wav", "c1.wav"]
    assert all(e.closed for e in r.engines)
    assert not list(r.out.glob("*.txt"))


def test_one_engine_crashing_only_fails_its_own_recording(prig):
    for i in range(3):
        prig.add(f"c{i}.wav", mtime=1_000 + i)
    prig.service.step()
    prig.clock.advance(prig.settle)
    prig.service.step()
    prig.engines[0].done(RecordingError("The transcription engine stopped unexpectedly"))
    prig.engines[1].done()
    prig.service.step()
    assert [f.name for f in prig.service.failures()] == ["c0.wav"]
    assert (prig.out / "c1.txt").exists()
    assert busy_names(prig) == ["c2.wav"]


def test_more_engines_can_be_added_while_running(prig):
    for i in range(6):
        prig.add(f"c{i}.wav", mtime=1_000 + i)
    prig.service.step()
    prig.clock.advance(prig.settle)
    prig.service.step()
    prig.service.set_parallel(5, 2)
    prig.service.step()
    assert len(busy_names(prig)) == 5


def test_fewer_engines_take_effect_as_recordings_finish(prig):
    for i in range(6):
        prig.add(f"c{i}.wav", mtime=1_000 + i)
    prig.service.step()
    prig.clock.advance(prig.settle)
    prig.service.step()
    prig.service.set_parallel(1, 2)
    prig.service.step()
    assert len(busy_names(prig)) == 3  # nothing in progress is interrupted
    for e in prig.engines:
        if e.busy:
            e.done()
    prig.service.step()
    assert len(busy_names(prig)) == 1
    assert sum(e.closed for e in prig.engines) == 2


def test_an_engine_that_cannot_start_leaves_the_others_working(tmp_path):
    r = ParallelRig(tmp_path, workers=3)
    real = r.factory

    def factory():
        if r.factory_calls >= 2:
            r.factory_calls += 1
            raise RuntimeError("not enough memory")
        return real()

    r.factory = factory
    r.service = r.new_service()
    r.service.prepare()
    for i in range(3):
        r.add(f"c{i}.wav", mtime=1_000 + i)
    r.service.step()
    r.clock.advance(r.settle)
    r.service.step()
    assert len(busy_names(r)) == 2


def test_cores_per_recording_are_applied_to_every_engine(prig):
    for i in range(3):
        prig.add(f"c{i}.wav", mtime=1_000 + i)
    prig.service.set_parallel(3, 3)
    prig.service.step()
    prig.clock.advance(prig.settle)
    prig.service.step()
    assert [e.cpu_threads for e in prig.engines] == [3, 3, 3]


def test_time_left_allows_for_recordings_done_at_once(tmp_path):
    from call_transcriber.core.eta import TimeLeftEstimator

    eta = TimeLeftEstimator(min_files=1)
    eta.record(".wav", 1000, 4.0)
    r = ParallelRig(tmp_path, workers=2)
    r.service = Service(r.rec, r.out, r.factory, FailureStore(r.data / "f.json"), DailyCounter(r.data / "s.json"),
                        clock=r.clock, settle_seconds=r.settle, workers=2, eta=eta)
    r.service.prepare()
    for i in range(2):
        r.add(f"c{i}.wav", mtime=1_000 + i, data=b"x" * 1000)
    r.service.step()
    assert r.service.status.seconds_left == pytest.approx(4.0)  # 8 s of work, two at a time


def wait_for(condition, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return False


# --- redoing transcripts made with older settings ------------------------------------------------

def older_transcript(rig, rel, words="Old words."):
    """A transcript as an app version before the current settings wrote it (no version line)."""
    text = format_transcript(rel, 30, datetime(2026, 11, 1, 9, 0), "base.en", [Segment(0, 1, words)])
    text = text.replace(f"App version: {__version__}\n", "")
    target = rig.out / (Path(rel).with_suffix(".txt"))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target


def current_transcript(rig, rel):
    target = rig.out / (Path(rel).with_suffix(".txt"))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(format_transcript(rel, 30, datetime(2026, 12, 1), "base.en", [Segment(0, 1, "Current.")]),
                      encoding="utf-8")
    return target


@pytest.fixture
def redo_rig(tmp_path):
    r = Rig(tmp_path, redo=True)
    r.service.prepare()
    return r


def test_with_redo_off_older_transcripts_are_left_alone(rig):
    rig.add("a.wav", mtime=1_000)
    target = older_transcript(rig, "a.wav")
    before = target.read_text(encoding="utf-8")
    rig.run_until_idle()
    assert rig.transcriber.calls == []
    assert target.read_text(encoding="utf-8") == before
    assert rig.service.status.redo_left is None


def test_with_redo_on_only_older_transcripts_are_redone(redo_rig):
    redo_rig.add("old.wav", mtime=1_000)
    redo_rig.add("current.wav", mtime=2_000)
    old = older_transcript(redo_rig, "old.wav")
    current = current_transcript(redo_rig, "current.wav")
    kept = current.read_text(encoding="utf-8")
    redo_rig.run_until_idle()
    assert redo_rig.transcriber.calls == ["old.wav"]
    redone = old.read_text(encoding="utf-8")
    assert "Words from old.wav." in redone and "Old words." not in redone
    assert f"App version: {__version__}" in redone
    assert current.read_text(encoding="utf-8") == kept
    assert list(redo_rig.out.glob("*.partial")) == []


def test_a_redone_transcript_is_not_redone_again(redo_rig):
    redo_rig.add("old.wav", mtime=1_000)
    older_transcript(redo_rig, "old.wav")
    redo_rig.run_until_idle()
    redo_rig.clock.advance(60)
    redo_rig.run_until_idle()
    assert redo_rig.transcriber.calls == ["old.wav"]


def test_new_recordings_come_before_redoing(redo_rig):
    redo_rig.add("old1.wav", mtime=1_000)
    redo_rig.add("old2.wav", mtime=1_001)
    older_transcript(redo_rig, "old1.wav")
    older_transcript(redo_rig, "old2.wav")
    redo_rig.add("new.wav", mtime=2_000)
    redo_rig.service.step()  # the new one is still settling, so the idle engine redoes one meanwhile
    assert redo_rig.transcriber.calls == ["old1.wav"]
    redo_rig.clock.advance(10)  # now the new one is ready: it goes before the next redo
    redo_rig.service.step()
    redo_rig.service.step()
    assert redo_rig.transcriber.calls == ["old1.wav", "new.wav", "old2.wav"]


def test_a_recording_that_cannot_be_redone_keeps_its_transcript(tmp_path):
    rig = Rig(tmp_path, FakeTranscriber(errors={"old.wav": RecordingError("damaged")}), redo=True)
    rig.service.prepare()
    rig.add("old.wav", mtime=1_000)
    target = older_transcript(rig, "old.wav")
    before = target.read_text(encoding="utf-8")
    rig.run_until_idle()
    rig.clock.advance(60)
    rig.run_until_idle()
    assert rig.transcriber.calls == ["old.wav"]  # not tried again and again
    assert target.read_text(encoding="utf-8") == before
    assert rig.service.failures() == []  # it has a transcript, so it is not listed as failed
    assert rig.service.status.redo_left == 0


def test_a_hand_written_transcript_is_never_redone(redo_rig):
    redo_rig.add("a.wav", mtime=1_000)
    (redo_rig.out).mkdir(exist_ok=True)
    (redo_rig.out / "a.txt").write_text("Typed by hand.\n", encoding="utf-8")
    redo_rig.run_until_idle()
    assert redo_rig.transcriber.calls == []
    assert (redo_rig.out / "a.txt").read_text(encoding="utf-8") == "Typed by hand.\n"


def test_redone_transcripts_replace_their_entry_in_the_combined_file(redo_rig):
    redo_rig.add("a.wav", mtime=1_000)
    redo_rig.add("b.wav", mtime=2_000)
    older_transcript(redo_rig, "a.wav", "Old A.")
    older_transcript(redo_rig, "b.wav", "Old B.")
    redo_rig.run_until_idle()
    redo_rig.service.step()  # idle: gathered entries are written
    text = (redo_rig.out / COMBINED_TXT).read_text(encoding="utf-8")
    assert "Old A." not in text and "Old B." not in text
    assert text.count("Recording: a.wav") == 1 and text.count("Recording: b.wav") == 1
    assert text.index("Words from a.wav.") < text.index("Words from b.wav.")


def test_status_counts_what_is_left_to_redo(redo_rig):
    for i in range(3):
        redo_rig.add(f"c{i}.wav", mtime=1_000 + i)
        older_transcript(redo_rig, f"c{i}.wav")
    redo_rig.service._scan()
    assert redo_rig.service.status.redo_left == 3
    assert redo_rig.service.status.waiting == 0
    redo_rig.run_until_idle()
    assert redo_rig.service.status.redo_left == 0
    assert redo_rig.service.status.done_today == 3  # redone transcripts are written today too


def test_counting_is_spread_over_scans_for_thousands_of_transcripts(tmp_path):
    from call_transcriber.core.redo import RedoFinder

    rig = Rig(tmp_path, redo=True)
    rig.service = Service(rig.rec, rig.out, rig.factory, FailureStore(rig.data / "f.json"),
                          DailyCounter(rig.data / "s.json"), clock=rig.clock, settle_seconds=10,
                          redo_older=True, redo_finder=RedoFinder(budget=2))
    for i in range(3):
        rig.add(f"c{i}.wav", mtime=1_000 + i)
        older_transcript(rig, f"c{i}.wav")
    rig.service._scan()
    assert (rig.service.status.redo_left, rig.service.status.redo_counting) == (2, True)
    rig.service._scan()
    assert (rig.service.status.redo_left, rig.service.status.redo_counting) == (3, False)


def test_turning_redo_on_while_running_starts_at_the_next_step(rig):
    rig.add("old.wav", mtime=1_000)
    older_transcript(rig, "old.wav")
    rig.run_until_idle()
    rig.service.set_redo(True)
    rig.service.step()
    assert rig.transcriber.calls == ["old.wav"]


def test_turning_redo_off_stops_further_redoing(redo_rig):
    redo_rig.add("a.wav", mtime=1_000)
    redo_rig.add("b.wav", mtime=2_000)
    older_transcript(redo_rig, "a.wav")
    older_transcript(redo_rig, "b.wav")
    redo_rig.service.step()
    assert redo_rig.transcriber.calls == ["a.wav"]  # one engine, one at a time (inline engine)
    redo_rig.service.set_redo(False)
    redo_rig.clock.advance(60)
    redo_rig.run_until_idle()
    assert redo_rig.transcriber.calls == ["a.wav"]
    assert redo_rig.service.status.redo_left is None


def test_stopping_writes_redone_entries_still_waiting_for_the_combined_file(tmp_path):
    rig = Rig(tmp_path, redo=True)
    service = Service(rig.rec, rig.out, rig.factory, FailureStore(rig.data / "f.json"),
                      DailyCounter(rig.data / "s.json"), scan_interval=0.05, settle_seconds=0,
                      redo_older=True)
    rig.add("a.wav", mtime=1_000)
    older_transcript(rig, "a.wav", "Old A.")
    service._combined.rewrite_due = lambda idle: False  # as if busy and written recently
    service.start()
    try:
        assert wait_for(lambda: "Words from a.wav." in (rig.out / "a.txt").read_text(encoding="utf-8"))
        assert wait_for(lambda: "Old A." in (rig.out / COMBINED_TXT).read_text(encoding="utf-8"))
    finally:
        assert service.stop(timeout=5)
    text = (rig.out / COMBINED_TXT).read_text(encoding="utf-8")
    assert "Words from a.wav." in text and "Old A." not in text
