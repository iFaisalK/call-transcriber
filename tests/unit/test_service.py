import os
import threading
import time
from datetime import datetime
from pathlib import Path

import pytest

from call_transcriber.core.engine import RecordingError, StopRequested, TranscriptionResult
from call_transcriber.core.failures import FailureStore
from call_transcriber.core.service import Service
from call_transcriber.core.stats import DailyCounter
from call_transcriber.core.transcript import Segment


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
    def __init__(self, tmp_path, transcriber=None, scan_interval=30, settle=10):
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
