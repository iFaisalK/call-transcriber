"""The worker: catch up on the recordings folder, then keep polling it, one file at a time.

Runs in its own thread so the window stays responsive. The GUI only calls start(), stop(),
reads `status` and `failures()`, and listens to `on_status`.
"""

from __future__ import annotations

import errno
import logging
import os
import threading
import time
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Callable

from .engine import RecordingError, StopRequested
from .failures import Failure, FailureStore
from .readiness import READY, SETTLE_SECONDS, UNREADABLE, ReadinessChecker, can_open_for_reading
from .scanner import ListingCache, Recording, scan_recordings, transcript_status
from .stats import DailyCounter
from .transcript import TranscriptExists, cleanup_partial_files, format_transcript, write_transcript_atomically

log = logging.getLogger(__name__)

SCAN_INTERVAL = 30.0
READ_ATTEMPTS = 3  # a file that cannot be read this many times running is listed as failed

RECORDINGS_UNREACHABLE = "Cannot reach the recordings folder. Will keep trying."
TRANSCRIPTS_UNREACHABLE = "Cannot reach the transcripts folder. Will keep trying."
TRANSCRIPTS_UNWRITABLE = "Cannot write to the transcripts folder. Will keep trying."
UNREADABLE_REASON = ("Cannot open the file: it has stayed locked or unreadable for over 10 minutes"
                     " (check its permissions, or whether another program is holding it).")


@dataclass(frozen=True)
class Status:
    state: str  # "stopped", "starting", "running" or "stopping"
    current: str | None  # recording being transcribed, relative to the recordings folder
    waiting: int
    done_today: int
    failed: int
    message: str | None  # a problem staff should know about, or None


@dataclass
class _Unsaved:
    """A finished transcript that could not be written yet; saved later without redoing the work."""
    path: Path
    size: int
    mtime_ns: int
    target: Path
    text: str


def _save_problem_for_this_file(exc: OSError, target: Path) -> str | None:
    """A reason if writing failed because of this transcript's own name or place, else None
    (then it is the transcripts folder as a whole, e.g. a network share that went away)."""
    if isinstance(exc, NotADirectoryError):
        return f"Cannot save the transcript: a file is in the way of the folder {target.parent.name!r}."
    too_long = exc.errno == errno.ENAMETOOLONG or getattr(exc, "winerror", None) in (206,)
    if os.name == "nt" and len(str(target)) + len(".partial") >= 260:
        too_long = True
    if too_long:
        return "Cannot save the transcript: the file name or path is too long."
    if getattr(exc, "winerror", None) in (123, 161):
        return "Cannot save the transcript: the file name is not allowed on this disk."
    return None


class Service:
    def __init__(
        self,
        recordings_root: Path,
        transcripts_root: Path,
        transcriber_factory: Callable[[], object],
        failures: FailureStore,
        counter: DailyCounter,
        *,
        scan_interval: float = SCAN_INTERVAL,
        settle_seconds: float = SETTLE_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = datetime.now,
        keep_awake: Callable[[bool], None] | None = None,
        on_status: Callable[[Status], None] | None = None,
        idle_wait: float = 1.0,
        can_open: Callable[[str], bool] = can_open_for_reading,
    ):
        self._rec = Path(recordings_root)
        self._out = Path(transcripts_root)
        self._factory = transcriber_factory
        self._failures = failures
        self._counter = counter
        self._scan_interval = scan_interval
        self._clock = clock
        self._now = now
        self._keep_awake = keep_awake
        self._on_status = on_status
        self._idle_wait = idle_wait

        self._readiness = ReadinessChecker(settle_seconds, clock, can_open)
        self._lock = threading.Lock()
        self._emit_lock = threading.RLock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._transcriber = None
        self._pending: list[Recording] = []
        self._current: str | None = None
        self._state = "stopped"
        self._start_problem: str | None = None
        self._scan_problem: str | None = None
        self._output_problem: str | None = None
        self._worker_problem: str | None = None
        self._next_scan_at: float | None = None
        self._output_retry_at: float | None = None
        self._unsaved: _Unsaved | None = None
        self._read_errors: dict[str, int] = {}
        self._awake = False
        self._last_emitted: Status | None = None

    # --- what the GUI sees ---------------------------------------------------------------

    @property
    def status(self) -> Status:
        with self._lock:
            waiting = len(self._pending) - (1 if self._current else 0)
            message = (self._start_problem or self._scan_problem or self._output_problem
                       or self._worker_problem)
            return Status(self._state, self._current, max(waiting, 0), self._counter.value,
                          len(self._failures), message)

    def failures(self) -> list[Failure]:
        return self._failures.all()

    # --- Start and Stop ----------------------------------------------------------------------

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._set_state("starting")
        self._thread = threading.Thread(target=self.run, name="transcriber", daemon=True)
        self._thread.start()

    def stop(self, timeout: float | None = None) -> bool:
        """Ask the worker to stop; the current file is abandoned. True once it has stopped."""
        self._stop_event.set()
        thread = self._thread
        if thread is None:
            return True
        with self._emit_lock:
            with self._lock:
                if self._state != "stopped":
                    self._state = "stopping"
            self._emit()
        thread.join(timeout)
        return not thread.is_alive()

    def run(self) -> None:
        try:
            self._set_state("starting")
            try:
                self.prepare()
            except Exception as exc:
                log.exception("Could not load the transcription model")
                self._start_problem = f"Could not load the transcription model: {exc}"
                return
            if not self._set_state("running", unless="stopping"):
                return
            log.info("Running: %s -> %s", self._rec, self._out)
            while not self._stop_event.is_set():
                try:
                    worked = self.step()
                    self._worker_problem = None
                except Exception as exc:  # never let one odd error end the work silently
                    log.exception("Unexpected error; carrying on")
                    self._worker_problem = f"Something went wrong ({exc}). Will keep trying."
                    self._emit()
                    worked = False
                if not worked:
                    self._stop_event.wait(self._idle_wait)
        finally:
            transcriber, self._transcriber = self._transcriber, None
            if hasattr(transcriber, "close"):
                try:
                    transcriber.close()  # ends the engine process, if any
                except Exception:
                    log.exception("Could not close the transcription engine")
            with self._lock:
                self._current = None
            self._set_awake(False)
            self._set_state("stopped")
            log.info("Stopped")

    # --- the work ------------------------------------------------------------------------------

    def prepare(self) -> None:
        """Start-up housekeeping, then load the model (once, for all files)."""
        self._start_problem = None
        try:
            self._out.mkdir(exist_ok=True)
            removed = cleanup_partial_files(self._out)
            if removed:
                log.info("Removed %d unfinished transcript file(s) left from last time", removed)
        except OSError as exc:
            log.warning("Transcripts folder not available at start: %s", exc)
        self._transcriber = self._factory()

    def step(self) -> bool:
        """Scan if one is due, then transcribe at most one ready recording. True if it did one."""
        now = self._clock()
        if self._next_scan_at is None or now >= self._next_scan_at:
            self._next_scan_at = now + self._scan_interval
            self._scan()
        self._set_awake(bool(self._pending))  # before transcribing, which can take minutes
        worked = False
        if self._output_retry_at is None or now >= self._output_retry_at:
            recording = self._next_ready()
            if recording is not None:
                self._process(recording)
                worked = True
        self._set_awake(bool(self._pending))
        self._emit()
        return worked

    def _scan(self) -> None:
        problems: list[Path] = []
        try:
            recordings = scan_recordings(self._rec, problems)
        except OSError as exc:
            if self._scan_problem != RECORDINGS_UNREACHABLE:
                log.warning("Cannot reach the recordings folder %s: %s", self._rec, exc)
            self._scan_problem = RECORDINGS_UNREACHABLE
            return
        try:
            self._out.mkdir(exist_ok=True)  # never parents: a missing share must not be recreated locally
        except OSError as exc:
            if self._scan_problem != TRANSCRIPTS_UNREACHABLE:
                log.warning("Cannot reach the transcripts folder %s: %s", self._out, exc)
            self._scan_problem = TRANSCRIPTS_UNREACHABLE
            return
        if self._scan_problem:
            log.info("Folders reachable again")
        self._scan_problem = None

        listing = ListingCache()
        pending: list[Recording] = []
        seen: set[str] = set()
        for r in recordings:
            key = str(r.path)
            seen.add(key)
            if transcript_status(self._rec, self._out, r, exists=listing.exists).done:
                self._readiness.forget(key)
                self._failures.remove(key)  # e.g. transcribed by hand after failing here
                continue
            if self._failures.is_failed(key, r.size, r.mtime_ns):
                continue
            self._failures.remove(key)  # changed since it failed (if it had): try again
            pending.append(r)
            self._readiness.observe(key, r.size, r.mtime_ns)
        if not problems:  # after a partial scan, missing entries prove nothing
            self._failures.prune(keep=lambda path: path in seen or os.path.exists(path))
        with self._lock:
            self._pending = pending

    def _next_ready(self) -> Recording | None:
        for r in list(self._pending):
            key = str(r.path)
            if self._readiness.too_soon(key):
                continue
            try:
                st = os.stat(r.path)
            except FileNotFoundError:
                self._drop(r)
                continue
            except OSError:
                continue
            verdict = self._readiness.check(key, st.st_size, st.st_mtime_ns)
            current = replace(r, size=st.st_size, mtime_ns=st.st_mtime_ns)
            if verdict == READY:
                return current
            if verdict == UNREADABLE:
                self._fail(current, UNREADABLE_REASON)
        return None

    def _process(self, rec: Recording) -> None:
        status = transcript_status(self._rec, self._out, rec)
        if status.done:
            self._drop(rec)
            return
        unsaved = self._unsaved
        if unsaved and (unsaved.path, unsaved.size, unsaved.mtime_ns) == (rec.path, rec.size, rec.mtime_ns):
            target, text = unsaved.target, unsaved.text  # finished earlier; only saving failed
        else:
            self._unsaved = None
            transcribed = self._transcribe(rec)
            if transcribed is None:
                return
            target, text = status.target, transcribed
        self._save(rec, target, text)

    def _transcribe(self, rec: Recording) -> str | None:
        """The transcript text, or None if the file was abandoned, failed or must wait."""
        key = str(rec.path)
        with self._lock:
            self._current = rec.rel
        self._emit()
        log.info("Transcribing %s", rec.rel)
        started = time.monotonic()
        try:
            result = self._transcriber.transcribe(rec.path, self._stop_event.is_set)
        except StopRequested:
            log.info("Stopped during %s; it will be redone on the next Start", rec.rel)
            return None
        except RecordingError as exc:
            self._fail(rec, str(exc))
            return None
        except FileNotFoundError:
            log.info("%s disappeared before it was transcribed", rec.rel)
            self._drop(rec)
            return None
        except OSError as exc:
            attempts = self._read_errors.get(key, 0) + 1
            self._read_errors[key] = attempts
            if attempts >= READ_ATTEMPTS and self._unchanged(rec):
                self._fail(rec, f"Cannot read the file: {exc.strerror or exc}")
            else:
                log.warning("Could not read %s (%s); will try again", rec.rel, exc)
                self._readiness.forget(key)  # wait for it to settle again
            return None
        except Exception as exc:
            log.exception("Unexpected error transcribing %s", rec.rel)
            self._fail(rec, f"Transcription error: {exc}")
            return None
        finally:
            with self._lock:
                self._current = None
        self._read_errors.pop(key, None)
        if not self._unchanged(rec):
            log.info("%s changed while it was being transcribed; it will be done again", rec.rel)
            self._readiness.forget(key)
            return None
        log.info("Transcribed %s: %.0f s of audio in %.1f s", rec.rel, result.duration,
                 time.monotonic() - started)
        return format_transcript(rec.rel, result.duration, self._now(),
                                 self._transcriber.model_name, result.segments)

    def _save(self, rec: Recording, target: Path, text: str) -> None:
        try:
            write_transcript_atomically(target, text)
        except TranscriptExists:
            log.info("A transcript for %s appeared meanwhile; keeping it", rec.rel)
            self._unsaved = None
            self._drop(rec)
            return
        except OSError as exc:
            reason = _save_problem_for_this_file(exc, target)
            if reason:
                self._unsaved = None
                self._fail(rec, reason)
                return
            log.warning("Cannot write %s: %s; will try again", target, exc)
            self._unsaved = _Unsaved(rec.path, rec.size, rec.mtime_ns, target, text)
            self._output_problem = TRANSCRIPTS_UNWRITABLE
            self._output_retry_at = self._clock() + self._scan_interval
            return
        self._unsaved = None
        self._output_problem = None
        self._output_retry_at = None
        self._failures.remove(str(rec.path))
        self._counter.increment()
        self._drop(rec)

    # --- helpers ---------------------------------------------------------------------------------

    def _fail(self, rec: Recording, reason: str) -> None:
        log.warning("Failed %s: %s", rec.rel, reason)
        self._failures.record(str(rec.path), rec.rel, reason, rec.size, rec.mtime_ns)
        self._drop(rec)

    def _drop(self, rec: Recording) -> None:
        key = str(rec.path)
        self._readiness.forget(key)
        self._read_errors.pop(key, None)
        with self._lock:
            self._pending = [r for r in self._pending if str(r.path) != key]

    @staticmethod
    def _unchanged(rec: Recording) -> bool:
        try:
            st = os.stat(rec.path)
        except OSError:
            return False
        return st.st_size == rec.size and st.st_mtime_ns == rec.mtime_ns

    def _set_awake(self, awake: bool) -> None:
        if awake == self._awake or self._keep_awake is None:
            self._awake = awake
            return
        self._awake = awake
        try:
            self._keep_awake(awake)
        except Exception:
            log.exception("Could not change the keep-awake setting")

    def _set_state(self, state: str, unless: str | None = None) -> bool:
        with self._emit_lock:
            with self._lock:
                if unless is not None and self._state == unless:
                    return False
                self._state = state
            self._emit()
        return True

    def _emit(self) -> None:
        """Report the current status. Serialised, so listeners see changes in order."""
        if self._on_status is None:
            return
        with self._emit_lock:
            status = self.status
            if status == self._last_emitted:
                return
            self._last_emitted = status
            try:
                self._on_status(status)
            except Exception:
                log.exception("Status listener failed")
