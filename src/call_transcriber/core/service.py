"""The worker: catch up on the recordings folder, then keep polling it.

Runs in its own thread so the window stays responsive. Several recordings can be transcribed at
once, each by its own engine process; this one thread hands out the work and does all the
bookkeeping (saving, the Failed list, counts), so none of that is ever shared between threads.
The GUI only calls start(), stop(), set_parallel(), set_redo(), reads `status` and `failures()`,
and listens to `on_status`.

With redo on, an engine that has no new recording to do redoes a transcript made with older
transcription settings (oldest first). New recordings always come first; a recording that cannot
be redone keeps its earlier transcript and is not listed as failed.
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

from .combined import CombinedTranscripts
from .engine import RecordingError, StopRequested
from .eta import TimeLeftEstimator
from .failures import Failure, FailureStore
from .redo import RedoFinder, made_with_older_settings
from .readiness import READY, SETTLE_SECONDS, UNREADABLE, ReadinessChecker, can_open_for_reading
from .scanner import ListingCache, Recording, scan_recordings, transcript_status
from .stats import DailyCounter
from .transcript import (TranscriptExists, cleanup_partial_files, format_transcript,
                         replace_transcript_atomically, write_transcript_atomically)

log = logging.getLogger(__name__)

SCAN_INTERVAL = 30.0
BUSY_POLL = 0.05  # how often to check on engines that are working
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
    seconds_left: float | None = None  # estimated time to finish the queue, None until known
    others: int = 0  # recordings being transcribed besides `current`
    redo_left: int | None = None  # older transcripts still to redo; None while redo is off
    redo_counting: bool = False  # some transcripts have not been looked at yet
    redo_seconds_left: float | None = None  # estimated time to redo them


@dataclass
class _Slot:
    """One engine and the recording it is working on (if any)."""
    engine: object
    rec: Recording | None = None
    target: Path | None = None
    started: float = 0.0
    redo: bool = False  # replacing a transcript made with older settings


class _InlineEngine:
    """Gives a transcriber that only has transcribe() (tests, the in-process engine) the
    begin/poll/cancel interface; the work happens inside begin()."""

    def __init__(self, transcriber, should_stop: Callable[[], bool]):
        self._t = transcriber
        self._should_stop = should_stop
        self._outcome = None
        self.busy = False

    @property
    def model_name(self) -> str:
        return self._t.model_name

    def set_cpu_threads(self, threads: int) -> None:
        if hasattr(self._t, "set_cpu_threads"):
            self._t.set_cpu_threads(threads)

    def begin(self, path: Path) -> None:
        self.busy = True
        try:
            self._outcome = (self._t.transcribe(path, self._should_stop), None)
        except Exception as exc:
            self._outcome = (None, exc)

    def poll(self, timeout: float = 0):
        if not self.busy:
            return None
        self.busy = False
        (result, exc), self._outcome = self._outcome, None
        if exc is not None:
            raise exc
        return result

    def cancel(self) -> None:
        self.busy = False

    def close(self) -> None:
        if hasattr(self._t, "close"):
            self._t.close()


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
        workers: int = 1,
        eta: TimeLeftEstimator | None = None,
        redo_older: bool = False,
        redo_finder: RedoFinder | None = None,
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
        self._slots: list[_Slot] = []
        self._wanted_workers = max(1, workers)
        self._pending: list[Recording] = []
        self._state = "stopped"
        self._start_problem: str | None = None
        self._scan_problem: str | None = None
        self._output_problem: str | None = None
        self._worker_problem: str | None = None
        self._next_scan_at: float | None = None
        self._output_retry_at: float | None = None
        self._unsaved: dict[str, _Unsaved] = {}
        self._read_errors: dict[str, int] = {}
        self._awake = False
        self._last_emitted: Status | None = None
        self._eta = eta or TimeLeftEstimator()
        self._wanted_threads: int | None = None
        self._combined = CombinedTranscripts(self._out, clock=clock)
        self._redo_on = redo_older
        self._finder = redo_finder or RedoFinder()
        self._redo: list[tuple[Recording, Path]] = []  # older transcripts to redo, oldest first
        self._redo_unchecked = 0
        self._redo_skipped: set[tuple[str, int, int]] = set()  # could not be redone (path, size, mtime)

    # --- what the GUI sees ---------------------------------------------------------------

    @property
    def status(self) -> Status:
        with self._lock:
            working = sorted((s for s in self._slots if s.rec is not None), key=lambda s: s.started)
            waiting = len(self._pending) - sum(1 for s in working if not s.redo)
            message = (self._start_problem or self._scan_problem or self._output_problem
                       or self._worker_problem)
            seconds_left = self._eta.estimate((r.path.suffix, r.size) for r in self._pending)
            if seconds_left:
                seconds_left /= self._wanted_workers  # that many recordings at a time
            redo_left = redo_seconds = None
            if self._redo_on:
                redo_left = len(self._redo)
                redo_seconds = self._eta.estimate((r.path.suffix, r.size) for r, _ in self._redo)
                if redo_seconds:
                    redo_seconds /= self._wanted_workers
            return Status(self._state, working[0].rec.rel if working else None, max(waiting, 0),
                          self._counter.value, len(self._failures), message, seconds_left,
                          max(len(working) - 1, 0), redo_left,
                          self._redo_on and self._redo_unchecked > 0, redo_seconds)

    def failures(self) -> list[Failure]:
        return self._failures.all()

    def set_cpu_threads(self, threads: int) -> None:
        """Use this many CPU cores per recording from each engine's next recording on (any in
        progress carry on)."""
        self._wanted_threads = threads

    def set_parallel(self, workers: int, threads: int) -> None:
        """Transcribe up to `workers` recordings at once with `threads` cores each. Takes effect
        between recordings: nothing in progress is interrupted."""
        self._wanted_threads = threads
        self._wanted_workers = max(1, workers)

    def set_redo(self, on: bool) -> None:
        """Redo transcripts made with older settings when there is nothing new (from the next
        step on). Turning it off lets any redo in progress finish."""
        self._redo_on = on
        if on:
            self._next_scan_at = None  # look for them at once
        else:
            with self._lock:
                self._redo, self._redo_unchecked = [], 0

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
                    self._stop_event.wait(BUSY_POLL if self._busy() else self._idle_wait)
        finally:
            self._close_engines()
            try:
                self._combined.rewrite()  # redone transcripts not yet in the combined file
            except Exception:
                log.exception("Could not update the combined transcripts file")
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
        self._slots = [_Slot(self._make_engine())]  # the first engine now, so a bad model shows at once

    def step(self) -> bool:
        """Scan if one is due, collect finished recordings and give idle engines new ones.
        True if anything was started or finished."""
        now = self._clock()
        if self._next_scan_at is None or now >= self._next_scan_at:
            self._next_scan_at = now + self._scan_interval
            self._scan()
        self._set_awake(self._has_work())  # before transcribing, which can take minutes
        worked = self._collect()
        if self._output_retry_at is None or now >= self._output_retry_at:
            if self._dispatch():
                worked = True
                self._collect()  # an inline engine has already finished
        self._retire_surplus_engines()
        self._set_awake(self._has_work())
        self._emit()
        idle = not worked and not self._busy()
        if self._combined.rewrite_due(idle):
            try:
                self._combined.rewrite()
            except Exception:
                log.exception("Could not update the combined transcripts file")
        if self._combined.pdf_due(idle=idle):
            try:
                self._combined.write_pdf(self._stop_event.is_set)
            except Exception:
                log.exception("Could not update the combined PDF")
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
        done: list[tuple[str, Path]] = []
        done_recordings: list[tuple[Recording, Path]] = []
        seen: set[str] = set()
        for r in recordings:
            key = str(r.path)
            seen.add(key)
            status = transcript_status(self._rec, self._out, r, exists=listing.exists)
            if status.done:
                done.append((r.rel, status.target))
                done_recordings.append((r, status.target))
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
        if self._redo_on:
            found = self._finder.update(done_recordings)
            older = [(r, t) for r, t in found.older if (str(r.path), r.size, r.mtime_ns) not in self._redo_skipped]
            with self._lock:
                self._redo, self._redo_unchecked = older, found.unchecked
        try:
            added = self._combined.sync(done, self._stop_event.is_set)
            if added:
                log.info("Added %d transcript(s) to %s", added, self._combined.txt.name)
        except Exception:
            log.exception("Could not update the combined transcripts file")

    def _next_ready(self) -> Recording | None:
        in_progress = {str(s.rec.path) for s in self._slots if s.rec is not None}
        for r in list(self._pending):
            key = str(r.path)
            if key in in_progress or self._readiness.too_soon(key):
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

    def _next_redo(self) -> tuple[Recording, Path] | None:
        """The oldest transcript still made with older settings, with its recording."""
        if not self._redo_on:
            return None
        in_progress = {str(s.rec.path) for s in self._slots if s.rec is not None}
        for rec, target in list(self._redo):
            key = str(rec.path)
            if key in in_progress:
                continue
            try:
                st = os.stat(rec.path)
            except OSError:
                self._drop_redo(rec)  # gone, or unreachable just now: the next scan sees
                continue
            if made_with_older_settings(target) is not True:  # redone or replaced meanwhile
                self._finder.mark_current(target)
                self._drop_redo(rec)
                continue
            return replace(rec, size=st.st_size, mtime_ns=st.st_mtime_ns), target
        return None

    def _has_work(self) -> bool:
        return bool(self._pending) or (self._redo_on and bool(self._redo))

    # --- engines ---------------------------------------------------------------------------------

    def _make_engine(self):
        transcriber = self._factory()
        return transcriber if hasattr(transcriber, "begin") else _InlineEngine(transcriber, self._stop_event.is_set)

    def _busy(self) -> bool:
        return any(s.rec is not None for s in self._slots)

    def _idle_slot(self) -> _Slot | None:
        for slot in self._slots[:self._wanted_workers]:
            if slot.rec is None:
                return slot
        if len(self._slots) >= self._wanted_workers:
            return None
        try:
            slot = _Slot(self._make_engine())
        except Exception as exc:  # e.g. not enough memory for another engine: carry on with fewer
            log.warning("Could not start another transcription engine (%s); using %d", exc, len(self._slots))
            self._wanted_workers = max(1, len(self._slots))
            return None
        self._slots.append(slot)
        return slot

    def _retire_surplus_engines(self) -> None:
        keep = []
        for index, slot in enumerate(self._slots):
            if index >= self._wanted_workers and slot.rec is None:
                _close(slot.engine)
            else:
                keep.append(slot)
        with self._lock:
            self._slots = keep

    def _close_engines(self) -> None:
        for slot in self._slots:
            if slot.rec is not None:
                log.info("Stopped during %s; it will be redone on the next Start", slot.rec.rel)
                try:
                    slot.engine.cancel()
                except Exception:
                    log.exception("Could not end the transcription engine")
            _close(slot.engine)
        with self._lock:
            self._slots = []

    # --- one recording: start, then finish ----------------------------------------------------------

    def _dispatch(self) -> bool:
        """Give each idle engine a ready recording. True if any recording was dealt with."""
        worked = False
        while not self._stop_event.is_set():
            if self._output_retry_at is not None and self._clock() < self._output_retry_at:
                break  # the transcripts folder cannot be written just now
            slot = self._idle_slot()
            if slot is None:
                break
            rec, redo_target = self._next_ready(), None
            if rec is None:
                found = self._next_redo()  # nothing new to do: redo an older transcript
                if found is None:
                    break
                rec, redo_target = found
            worked = True
            self._start(slot, rec, redo_target)
        return worked

    def _start(self, slot: _Slot, rec: Recording, redo_target: Path | None = None) -> None:
        if redo_target is None:
            status = transcript_status(self._rec, self._out, rec)
            if status.done:
                self._drop(rec)
                return
            key = str(rec.path)
            unsaved = self._unsaved.pop(key, None)
            if unsaved and (unsaved.size, unsaved.mtime_ns) == (rec.size, rec.mtime_ns):
                self._save(rec, unsaved.target, unsaved.text)  # finished earlier; only saving failed
                return
            target = status.target
        else:
            target = redo_target
        with self._lock:
            slot.rec, slot.target, slot.started = rec, target, self._clock()
            slot.redo = redo_target is not None
        self._emit()
        log.info("Redoing %s (made with older settings)" if slot.redo else "Transcribing %s", rec.rel)
        wanted = self._wanted_threads
        if wanted is not None and hasattr(slot.engine, "set_cpu_threads"):
            slot.engine.set_cpu_threads(wanted)
        try:
            slot.engine.begin(rec.path)
        except Exception as exc:
            self._finish(slot, None, exc)

    def _collect(self) -> bool:
        """Finish every recording whose engine is done. True if any were."""
        finished = False
        for slot in list(self._slots):
            if slot.rec is None:
                continue
            try:
                result = slot.engine.poll()
            except Exception as exc:
                self._finish(slot, None, exc)
                finished = True
                continue
            if result is not None:
                self._finish(slot, result, None)
                finished = True
        return finished

    def _finish(self, slot: _Slot, result, exc: Exception | None) -> None:
        rec, target, started, redo = slot.rec, slot.target, slot.started, slot.redo
        with self._lock:
            slot.rec = slot.target = None
            slot.redo = False
        key = str(rec.path)
        if redo:
            self._finish_redo(rec, target, started, slot.engine, result, exc)
            return
        if exc is not None:
            if isinstance(exc, StopRequested):
                log.info("Stopped during %s; it will be redone on the next Start", rec.rel)
            elif isinstance(exc, RecordingError):
                self._fail(rec, str(exc))
            elif isinstance(exc, FileNotFoundError):
                log.info("%s disappeared before it was transcribed", rec.rel)
                self._drop(rec)
            elif isinstance(exc, OSError):
                attempts = self._read_errors.get(key, 0) + 1
                self._read_errors[key] = attempts
                if attempts >= READ_ATTEMPTS and self._unchanged(rec):
                    self._fail(rec, f"Cannot read the file: {exc.strerror or exc}")
                else:
                    log.warning("Could not read %s (%s); will try again", rec.rel, exc)
                    self._readiness.forget(key)  # wait for it to settle again
            else:
                log.error("Unexpected error transcribing %s", rec.rel, exc_info=exc)
                self._fail(rec, f"Transcription error: {exc}")
            return
        self._read_errors.pop(key, None)
        if not self._unchanged(rec):
            log.info("%s changed while it was being transcribed; it will be done again", rec.rel)
            self._readiness.forget(key)
            return
        took = self._clock() - started
        self._eta.record(rec.path.suffix, rec.size, took)
        log.info("Transcribed %s: %.0f s of audio in %.1f s", rec.rel, result.duration, took)
        text = format_transcript(rec.rel, result.duration, self._now(), slot.engine.model_name, result.segments)
        self._save(rec, target, text)

    def _save(self, rec: Recording, target: Path, text: str) -> None:
        try:
            write_transcript_atomically(target, text)
        except TranscriptExists:
            log.info("A transcript for %s appeared meanwhile; keeping it", rec.rel)
            self._drop(rec)
            return
        except OSError as exc:
            reason = _save_problem_for_this_file(exc, target)
            if reason:
                self._fail(rec, reason)
                return
            log.warning("Cannot write %s: %s; will try again", target, exc)
            self._unsaved[str(rec.path)] = _Unsaved(rec.path, rec.size, rec.mtime_ns, target, text)
            self._output_problem = TRANSCRIPTS_UNWRITABLE
            self._output_retry_at = self._clock() + self._scan_interval
            return
        self._output_problem = None
        self._output_retry_at = None
        self._failures.remove(str(rec.path))
        self._counter.increment()
        self._drop(rec)
        self._finder.mark_current(target)
        self._combined.add(rec.rel, text)

    # --- redoing a transcript made with older settings ----------------------------------------------

    def _finish_redo(self, rec: Recording, target: Path, started: float, engine, result,
                     exc: Exception | None) -> None:
        if exc is not None:
            if isinstance(exc, StopRequested):
                log.info("Stopped while redoing %s; its earlier transcript is kept", rec.rel)
                return
            log.warning("Could not redo %s (%s); its earlier transcript is kept", rec.rel, exc)
            self._skip_redo(rec)
            return
        if not self._unchanged(rec):
            log.info("%s changed while it was being redone; looking again at the next scan", rec.rel)
            self._drop_redo(rec)
            return
        took = self._clock() - started
        self._eta.record(rec.path.suffix, rec.size, took)
        if made_with_older_settings(target) is not True:  # replaced meanwhile: keep that one
            self._finder.mark_current(target)
            self._drop_redo(rec)
            return
        text = format_transcript(rec.rel, result.duration, self._now(), engine.model_name, result.segments)
        try:
            replace_transcript_atomically(target, text)
        except OSError as exc:
            reason = _save_problem_for_this_file(exc, target)
            if reason:
                log.warning("Could not save the redone %s (%s); its earlier transcript is kept", rec.rel, reason)
                self._skip_redo(rec)
                return
            log.warning("Cannot write %s: %s; will try again", target, exc)
            self._output_problem = TRANSCRIPTS_UNWRITABLE
            self._output_retry_at = self._clock() + self._scan_interval
            return
        log.info("Redid %s: %.0f s of audio in %.1f s", rec.rel, result.duration, took)
        self._output_problem = None
        self._output_retry_at = None
        self._counter.increment()
        self._finder.mark_current(target)
        self._drop_redo(rec)
        self._combined.replace(rec.rel, text)

    def _skip_redo(self, rec: Recording) -> None:
        """Not tried again unless the recording changes (or the app restarts)."""
        self._redo_skipped.add((str(rec.path), rec.size, rec.mtime_ns))
        self._drop_redo(rec)

    def _drop_redo(self, rec: Recording) -> None:
        key = str(rec.path)
        with self._lock:
            self._redo = [(r, t) for r, t in self._redo if str(r.path) != key]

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


def _close(engine) -> None:
    try:
        if hasattr(engine, "close"):
            engine.close()  # ends the engine process, if any
    except Exception:
        log.exception("Could not close the transcription engine")
