"""Glue between the window and the core: settings, Start/Stop, model choice, autostart."""

from __future__ import annotations

import logging
import os
import threading
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Signal

from ..core.autostart import Autostart
from ..core.engine import SubprocessTranscriber
from ..core.failures import FailureStore
from ..core.models import MODELS, DownloadCancelled, DownloadError, ModelSpec, download_model, find_model
from ..core.paths import folder_problem
from ..core.power import make_keep_awake
from ..core.service import Service, Status
from ..core.settings import Settings
from ..core.speedcheck import (SpeedCheckCancelled, SpeedResult, candidate_threads, format_duration, recommend,
                               run_speed_check)
from ..core.stats import DailyCounter

log = logging.getLogger(__name__)


def _real_transcriber_factory(model_dir: Path, spec: ModelSpec, cpu_threads: int) -> Callable[[], SubprocessTranscriber]:
    """The engine runs in a child process, loaded once per Start, so Stop is immediate."""
    return lambda: SubprocessTranscriber(model_dir, spec.model_name, cpu_threads=cpu_threads)


def _real_speed_checker(model_dir, model_name, counts, progress, should_cancel):
    return run_speed_check(model_dir, model_name, counts, progress=progress, should_cancel=should_cancel)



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
        self.cpu_count = cpu_count or os.cpu_count() or 4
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
            return self._service.status
        return Status("stopped", None, 0, self.counter.value, len(self.failure_store), None)

    def failures(self):
        return self.failure_store.all()

    def start(self, must_exist: bool = True) -> str | None:
        """Start transcribing. Returns a message for staff if it cannot start.

        must_exist=False lets it start while the recordings folder is not reachable yet
        (a network drive that connects after login); the worker reports it and keeps trying.
        """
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
        self._service = Service(
            Path(self.settings.recordings_dir),
            Path(self.settings.transcripts_dir),
            self._transcriber_factory(model_dir, spec, self.settings.cpu_threads),
            self.failure_store,
            self.counter,
            keep_awake=self._keep_awake,
            on_status=self.statusChanged.emit,
            **self._service_options,
        )
        log.info("Start (accuracy %s, model %s, %d CPU cores)", spec.label, spec.model_name,
                 self.settings.cpu_threads)
        self._service.start()
        self.settings.was_running = True
        self._save()
        return None

    def stop(self) -> None:
        """Stop pressed: returns at once; the status moves to "stopped" within a few seconds."""
        if self._service is not None:
            log.info("Stop pressed")
            self._service.stop(timeout=0)
        self.settings.was_running = False
        self._save()

    def shutdown(self, timeout: float = 15) -> None:
        """Quit: stop without forgetting that it was running, so the next launch resumes."""
        self._cancel_download.set()
        self._cancel_speed.set()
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
        """Time this computer at a few core counts in the background. Returns a message if it cannot."""
        if self.status().state != "stopped":
            return "Stop the transcriber before checking the speed."
        if self.is_downloading or self.is_checking_speed:
            return "Please wait for the current download or check to finish."
        spec = self.catalogue[self.settings.accuracy]
        model_dir = find_model(spec, self._downloads, self._bundled)
        if model_dir is None:
            return f"The {spec.label} model is not on this computer yet."
        counts = candidate_threads(self.cpu_count)
        self._cancel_speed.clear()

        def work():
            log.info("Speed check with %s at %s cores", spec.label, counts)
            try:
                results = self._speed_checker(model_dir, spec.model_name, counts,
                                              progress=lambda i, n, t: self.speedProgress.emit(i, n, t),
                                              should_cancel=self._cancel_speed.is_set)
            except SpeedCheckCancelled:
                self.speedFinished.emit([], None, "The speed check was cancelled.")
                return
            except Exception as exc:
                log.exception("Speed check failed")
                self.speedFinished.emit([], None, f"The speed check failed: {exc}")
                return
            for r in results:
                log.info("Speed check: %d cores, 5-minute call in %.1f s", r.threads, r.seconds_per_five_minutes)
            self.speedFinished.emit(results, recommend(results), "")

        self._speed_thread = threading.Thread(target=work, name="speed-check", daemon=True)
        self._speed_thread.start()
        return None

    def cancel_speed_check(self) -> None:
        self._cancel_speed.set()

    def use_speed_result(self, result: SpeedResult) -> None:
        self.settings.cpu_threads = result.threads
        self.settings.speed_checked_with = self.settings.accuracy
        self.settings.seconds_per_five_minutes = round(result.seconds_per_five_minutes, 1)
        self._save()
        log.info("CPU cores set to %d", result.threads)

    def speed_summary(self) -> str:
        s = self.settings
        using = f"Using {s.cpu_threads} of {self.cpu_count} CPU cores"
        if s.speed_checked_with is None or s.seconds_per_five_minutes is None:
            return f"{using}. Click Check speed to find the best setting for this computer."
        if s.speed_checked_with != s.accuracy:
            checked = self.catalogue[s.speed_checked_with].label
            return f"{using} (speed was checked with {checked}; check again for {self.catalogue[s.accuracy].label})."
        return f"{using}: a 5-minute call takes about {format_duration(s.seconds_per_five_minutes)}."
