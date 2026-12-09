"""Glue between the window and the core: settings, Start/Stop, model choice, autostart."""

from __future__ import annotations

import logging
import os
import threading
from dataclasses import replace
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Signal

from ..core.autostart import Autostart
from ..core.engine import SubprocessTranscriber
from ..core.failures import FailureStore
from ..core.eta import TimeLeftEstimator
from ..core.models import MODELS, DownloadCancelled, DownloadError, ModelSpec, download_model, find_model
from ..core.parallel import physical_memory, split_cores
from ..core.paths import folder_problem
from ..core.power import make_keep_awake
from ..core.service import Service, Status
from ..core.settings import Settings
from ..core.speedcheck import (FIVE_MINUTES, SpeedCheckCancelled, SpeedResult, candidate_threads, format_duration,
                               recommend, run_speed_check)
from ..core.stats import DailyCounter

log = logging.getLogger(__name__)

PAUSED_FOR_CHECK = "Paused while the speed check runs. It carries on by itself afterwards."
MAX_THREADS = 64


def _real_transcriber_factory(model_dir: Path, spec: ModelSpec, cpu_threads: int) -> Callable[[], SubprocessTranscriber]:
    """Each engine runs in a child process (one per recording at once), loaded once per Start,
    so Stop is immediate. `cpu_threads` is the cores for each engine."""
    return lambda: SubprocessTranscriber(model_dir, spec.model_name, cpu_threads=cpu_threads)


def _real_speed_checker(model_dir, model_name, counts, progress, should_cancel, split):
    return run_speed_check(model_dir, model_name, counts, progress=progress, should_cancel=should_cancel,
                           split=split)



class Controller(QObject):
    statusChanged = Signal(object)  # Status; emitted from the worker thread
    downloadProgress = Signal(object, object)  # bytes done, bytes total
    downloadFinished = Signal(str, str)  # model key, error message ("" on success)
    speedProgress = Signal(int, int, int)  # step, steps, cores being tested
    speedFinished = Signal(object, object, str)  # results, recommended cores, error ("" on success)

    def __init__(
        self,
        app_data: Path,
        bundled_models: Path | None,
        transcriber_factory=_real_transcriber_factory,
        autostart=None,
        keep_awake: Callable[[bool], None] | None = None,
        downloader=download_model,
        service_options: dict | None = None,
        catalogue: dict[str, ModelSpec] = MODELS,
        speed_checker=_real_speed_checker,
        cpu_count: int | None = None,
        memory: int | None = None,
    ):
        super().__init__()
        self.catalogue = catalogue
        self.app_data = Path(app_data)
        self._settings_file = self.app_data / "settings.json"
        self.settings = Settings.load(self._settings_file)
        self.failure_store = FailureStore(self.app_data / "failures.json")
        self.counter = DailyCounter(self.app_data / "stats.json")
        self._bundled = bundled_models
        self._downloads = self.app_data / "models"
        self._transcriber_factory = transcriber_factory
        self._autostart = autostart or Autostart()
        self._keep_awake = keep_awake
        self._downloader = downloader
        self._service_options = service_options or {}
        self._service: Service | None = None
        self._download_thread: threading.Thread | None = None
        self._cancel_download = threading.Event()
        self._speed_checker = speed_checker
        self._speed_thread: threading.Thread | None = None
        self._cancel_speed = threading.Event()
        self._resume_after_check = False  # the check paused running work, so start it again after
        self._shutting_down = False
        self.cpu_count = cpu_count or os.cpu_count() or 4
        self.memory = memory if memory is not None else physical_memory()
        self._eta = TimeLeftEstimator()  # kept across Stop and Start, so the estimate is not lost
        if self.settings.autostart:
            self._refresh_autostart()

    # --- settings ------------------------------------------------------------------------------

    def _save(self) -> None:
        try:
            self.settings.save(self._settings_file)
        except OSError:
            log.exception("Could not save settings")

    def set_recordings_dir(self, path: Path) -> str | None:
        problem = self._pair_problem(path, self.settings.transcripts_dir)
        if problem:
            return problem
        self.settings.recordings_dir = str(path)
        self._save()
        return None

    def set_transcripts_dir(self, path: Path) -> str | None:
        problem = self._pair_problem(self.settings.recordings_dir, path)
        if problem:
            return problem
        self.settings.transcripts_dir = str(path)
        self._save()
        return None

    @staticmethod
    def _pair_problem(recordings, transcripts) -> str | None:
        if recordings and transcripts:
            return folder_problem(Path(recordings), Path(transcripts))
        if recordings and not Path(recordings).is_dir():
            return f"The recordings folder cannot be found: {recordings}"
        return None

    def set_autostart(self, enabled: bool) -> str | None:
        try:
            if enabled:
                self._autostart.enable()
            else:
                self._autostart.disable()
        except Exception as exc:
            log.exception("Could not change start-at-login")
            return f"Could not change the start-up setting: {exc}"
        self.settings.autostart = enabled
        self._save()
        return None

    def _refresh_autostart(self) -> None:
        """Rewrite the login entry so it points at this copy of the app (it may have moved)."""
        try:
            self._autostart.enable()
        except Exception:
            log.exception("Could not refresh start-at-login")

    # --- running ---------------------------------------------------------------------------------

    @property
    def is_running(self) -> bool:
        return self.status().state != "stopped"

    def status(self) -> Status:
        if self._service is not None:
            return self._explain(self._service.status)
        return self._explain(Status("stopped", None, 0, self.counter.value, len(self.failure_store), None))

    def _explain(self, status: Status) -> Status:
        if self._resume_after_check and status.state == "stopped" and status.message is None:
            return replace(status, message=PAUSED_FOR_CHECK)
        return status

    def _relay_status(self, status: Status) -> None:
        self.statusChanged.emit(self._explain(status))

    def failures(self):
        return self.failure_store.all()

    def start(self, must_exist: bool = True) -> str | None:
        """Start transcribing. Returns a message for staff if it cannot start.

        must_exist=False lets it start while the recordings folder is not reachable yet
        (a network drive that connects after login); the worker reports it and keeps trying.
        """
        if self.is_checking_speed:
            return "Please wait for the speed check to finish. Transcribing carries on after it."
        return self._start(must_exist)

    def _start(self, must_exist: bool) -> str | None:
        if self._service is not None and self._service.status.state != "stopped":
            return None
        problem = folder_problem(
            Path(self.settings.recordings_dir) if self.settings.recordings_dir else None,
            Path(self.settings.transcripts_dir) if self.settings.transcripts_dir else None,
            must_exist=must_exist,
        )
        if problem:
            return problem
        spec = self.catalogue[self.settings.accuracy]
        model_dir = find_model(spec, self._downloads, self._bundled)
        if model_dir is None:
            return f"The {spec.label} model is not on this computer. Choose {spec.label} again to download it."
        if self._keep_awake is None:
            self._keep_awake = make_keep_awake()
        at_once, each = self.parallel()
        self._service = Service(
            Path(self.settings.recordings_dir),
            Path(self.settings.transcripts_dir),
            self._transcriber_factory(model_dir, spec, each),
            self.failure_store,
            self.counter,
            keep_awake=self._keep_awake,
            on_status=self._relay_status,
            workers=at_once,
            eta=self._eta,
            redo_older=self.settings.redo_older,
            **self._service_options,
        )
        log.info("Start (accuracy %s, model %s, %d CPU cores: %d at once x %d cores)", spec.label,
                 spec.model_name, self.cores, at_once, each)
        self._service.start()
        self.settings.was_running = True
        self._save()
        return None

    def stop(self) -> None:
        """Stop pressed: returns at once; the status moves to "stopped" within a few seconds."""
        self._resume_after_check = False
        if self._service is not None:
            log.info("Stop pressed")
            self._service.stop(timeout=0)
        self.settings.was_running = False
        self._save()
        self.statusChanged.emit(self.status())

    def shutdown(self, timeout: float = 15) -> None:
        """Quit: stop without forgetting that it was running, so the next launch resumes."""
        self._shutting_down = True
        self._cancel_download.set()
        self._cancel_speed.set()
        if self._speed_thread is not None:
            self._speed_thread.join(timeout)
        if self._service is not None:
            self._service.stop(timeout=timeout)

    def resume_if_needed(self) -> bool:
        if not self.settings.was_running:
            return False
        problem = self.start(must_exist=False)
        if problem:
            log.warning("Could not resume: %s", problem)
            return False
        return True

    # --- accuracy and downloads ---------------------------------------------------------------------

    def model_available(self, key: str) -> bool:
        return find_model(self.catalogue[key], self._downloads, self._bundled) is not None

    def set_accuracy(self, key: str) -> bool:
        if not self.model_available(key):
            return False
        if key != self.settings.accuracy:
            self._eta = TimeLeftEstimator()  # another model works at another speed
        self.settings.accuracy = key
        self._save()
        return True

    @property
    def is_downloading(self) -> bool:
        return self._download_thread is not None and self._download_thread.is_alive()

    def download(self, key: str) -> None:
        if self.is_downloading:
            return
        spec = self.catalogue[key]
        self._cancel_download.clear()

        def work():
            log.info("Downloading %s model (%s)", spec.label, spec.model_name)
            try:
                self._downloader(spec, self._downloads,
                                 progress=lambda done, total: self.downloadProgress.emit(done, total),
                                 should_cancel=self._cancel_download.is_set)
            except DownloadCancelled:
                log.info("Download cancelled")
                self.downloadFinished.emit(key, "The download was cancelled.")
                return
            except DownloadError as exc:
                log.warning("Download failed: %s", exc)
                self.downloadFinished.emit(key, str(exc))
                return
            except Exception as exc:
                log.exception("Download failed")
                self.downloadFinished.emit(key, f"The download failed: {exc}")
                return
            self.set_accuracy(key)
            log.info("Downloaded %s model", spec.label)
            self.downloadFinished.emit(key, "")

        self._download_thread = threading.Thread(target=work, name="model-download", daemon=True)
        self._download_thread.start()

    def cancel_download(self) -> None:
        self._cancel_download.set()

    # --- CPU cores and the speed check ----------------------------------------------------------------

    @property
    def is_checking_speed(self) -> bool:
        return self._speed_thread is not None and self._speed_thread.is_alive()

    def check_speed(self) -> str | None:
        """Time this computer at a few core counts in the background. Returns a message if it cannot.

        If it is transcribing, that is paused for the check (anything else using the CPU would
        make every timing wrong) and carries on afterwards.
        """
        if self.is_downloading or self.is_checking_speed:
            return "Please wait for the current download or check to finish."
        spec = self.catalogue[self.settings.accuracy]
        model_dir = find_model(spec, self._downloads, self._bundled)
        if model_dir is None:
            return f"The {spec.label} model is not on this computer yet."
        counts = candidate_threads(self.cpu_count)
        self._cancel_speed.clear()
        service = self._service
        self._resume_after_check = service is not None and service.status.state != "stopped"

        def work():
            if self._resume_after_check and service is not None:
                log.info("Pausing transcription for the speed check")
                service.stop(timeout=None)  # waits for the engine to end
            log.info("Speed check with %s at %s cores", spec.label, counts)
            try:
                results = self._speed_checker(model_dir, spec.model_name, counts,
                                              progress=lambda i, n, t: self.speedProgress.emit(i, n, t),
                                              should_cancel=self._cancel_speed.is_set, split=self.split)
                outcome = (results, recommend(results), "")
                for r in results:
                    log.info("Speed check: %d cores, 5-minute call in %.1f s", r.threads, r.seconds_per_five_minutes)
            except SpeedCheckCancelled:
                outcome = ([], None, "The speed check was cancelled.")
            except Exception as exc:
                log.exception("Speed check failed")
                outcome = ([], None, f"The speed check failed: {exc}")
            self._carry_on_after_check()
            self.speedFinished.emit(*outcome)

        self._speed_thread = threading.Thread(target=work, name="speed-check", daemon=True)
        self._speed_thread.start()
        if self._resume_after_check:
            self.statusChanged.emit(self.status())
        return None

    def _carry_on_after_check(self) -> None:
        resume, self._resume_after_check = self._resume_after_check, False
        if not resume or self._shutting_down:
            return
        log.info("Speed check over; carrying on")
        problem = self._start(must_exist=False)
        if problem:
            log.warning("Could not carry on after the speed check: %s", problem)
            self.statusChanged.emit(self.status())

    def cancel_speed_check(self) -> None:
        self._cancel_speed.set()

    @property
    def cores(self) -> int:
        """CPU cores the app uses in all (all of them unless staff chose fewer)."""
        return self.settings.cpu_threads or self.cpu_count

    def split(self, cores: int) -> tuple[int, int]:
        """(recordings at once, cores each) for this many cores with the chosen accuracy."""
        return split_cores(cores, self.settings.accuracy, self.memory)

    def parallel(self) -> tuple[int, int]:
        return self.split(self.cores)

    def core_choices(self) -> list[int]:
        """What staff can pick: 1 up to this computer's cores (and any count saved earlier)."""
        return list(range(1, max(self.cpu_count, self.cores) + 1))

    def set_cpu_threads(self, threads: int) -> str | None:
        """Use this many cores in all. While running it applies from each engine's next recording."""
        if not (isinstance(threads, int) and 1 <= threads <= min(self.cpu_count, MAX_THREADS)):
            return f"Choose between 1 and {self.cpu_count} CPU cores."
        if threads == self.settings.cpu_threads:
            return None
        self.settings.cpu_threads = threads
        self._save()
        at_once, each = self.parallel()
        if self._service is not None and self._service.status.state != "stopped":
            self._service.set_parallel(at_once, each)
            log.info("CPU cores set to %d (%d at once x %d cores); applies between recordings", threads, at_once, each)
        else:
            log.info("CPU cores set to %d (%d at once x %d cores)", threads, at_once, each)
        return None

    def set_redo_older(self, on: bool) -> None:
        """Redo transcripts made with older settings when there is nothing new. Applies at once."""
        self.settings.redo_older = on
        self._save()
        if self._service is not None:
            self._service.set_redo(on)
        log.info("Redo transcripts made with older settings: %s", "on" if on else "off")

    def use_speed_result(self, chosen: SpeedResult, results=()) -> None:
        """Keep every measured speed (so the summary can show any count) and use the chosen one."""
        self.settings.speed_checked_with = self.settings.accuracy
        self.settings.speed_results = {r.threads: round(r.seconds_per_five_minutes, 1)
                                       for r in (*results, chosen)}
        self._save()
        self.set_cpu_threads(chosen.threads)

    def speed_summary(self) -> str:
        s = self.settings
        at_once, each = self.parallel()
        if at_once > 1:
            text = f"{at_once} recordings at once, {_cores(each)} each."
        else:
            text = f"One recording at a time, {_cores(each)}."
        if s.speed_checked_with is None or not s.speed_results:
            return f"{text} Click Check speed to find the fastest setting for this computer."
        if s.speed_checked_with != s.accuracy:
            checked, now = self.catalogue[s.speed_checked_with].label, self.catalogue[s.accuracy].label
            return f"{text} Speed was checked with {checked}. Click Check speed again for {now}."
        best = recommend([SpeedResult(t, secs, FIVE_MINUTES) for t, secs in s.speed_results.items()])
        fastest = f"Fastest: {_cores(best)}, about {format_duration(s.speed_results[best])}."
        measured = s.speed_results.get(self.cores)
        if measured is None:
            return f"{text} {_cores(self.cores)} was not measured. {fastest}"
        text += f" A 5-minute call takes about {format_duration(measured)} on average"
        if self.cores == best:
            return f"{text} (the fastest)."
        return f"{text}. {fastest}"


def _cores(n: int) -> str:
    return "1 core" if n == 1 else f"{n} cores"
