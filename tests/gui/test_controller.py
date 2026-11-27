import pytest

from call_transcriber.core.settings import Settings
from call_transcriber.gui.controller import Controller
from tests.gui.conftest import pump_until
from tests.gui.fakes import TINY_MODELS, FakeAutostart, FakeTranscriber, make_bundled_models, write_model


@pytest.fixture
def env(tmp_path, qapp):
    rec, out = tmp_path / "rec", tmp_path / "out"
    rec.mkdir()
    return tmp_path, rec, out


def make_controller(tmp_path, autostart=None, downloader=None, settings=None, speed_checker=None,
                    cpu_count=10, factory_calls=None):
    data = tmp_path / "appdata"
    if settings:
        settings.save(data / "settings.json")
    kwargs = {}
    if downloader:
        kwargs["downloader"] = downloader
    if speed_checker:
        kwargs["speed_checker"] = speed_checker

    def factory(model_dir, spec, cpu_threads):
        if factory_calls is not None:
            factory_calls.append(cpu_threads)
        return lambda: FakeTranscriber()

    c = Controller(
        app_data=data,
        bundled_models=make_bundled_models(tmp_path) if not (tmp_path / "bundled").exists() else tmp_path / "bundled",
        transcriber_factory=factory,
        cpu_count=cpu_count,
        autostart=autostart or FakeAutostart(),
        keep_awake=lambda busy: None,
        service_options={"settle_seconds": 0, "scan_interval": 0.05, "idle_wait": 0.02},
        catalogue=TINY_MODELS,
        **kwargs,
    )
    return c


# --- folders ------------------------------------------------------------------------------------

def test_folders_are_saved_for_next_time(env):
    tmp_path, rec, out = env
    c = make_controller(tmp_path)
    assert c.set_recordings_dir(rec) is None
    assert c.set_transcripts_dir(out) is None
    s = Settings.load(tmp_path / "appdata" / "settings.json")
    assert (s.recordings_dir, s.transcripts_dir) == (str(rec), str(out))


def test_a_transcripts_folder_inside_recordings_is_refused(env):
    tmp_path, rec, _ = env
    c = make_controller(tmp_path)
    c.set_recordings_dir(rec)
    error = c.set_transcripts_dir(rec / "transcripts")
    assert "inside" in error
    assert c.settings.transcripts_dir is None


def test_a_recordings_folder_inside_transcripts_is_refused(env):
    tmp_path, rec, _ = env
    c = make_controller(tmp_path)
    c.set_transcripts_dir(tmp_path)
    assert "inside" in c.set_recordings_dir(rec)


# --- Start and Stop -----------------------------------------------------------------------------

def test_start_needs_both_folders(env):
    tmp_path, rec, _ = env
    c = make_controller(tmp_path)
    c.set_recordings_dir(rec)
    assert "transcripts" in c.start().lower()
    assert c.status().state == "stopped"


def test_start_transcribes_and_stop_stops(env):
    tmp_path, rec, out = env
    (rec / "a.wav").write_bytes(b"x")
    c = make_controller(tmp_path)
    c.set_recordings_dir(rec)
    c.set_transcripts_dir(out)
    seen = []
    c.statusChanged.connect(seen.append)
    assert c.start() is None
    assert pump_until(lambda: (out / "a.txt").exists() and c.status().done_today == 1)
    assert Settings.load(tmp_path / "appdata" / "settings.json").was_running is True
    c.stop()
    assert pump_until(lambda: c.status().state == "stopped")
    assert Settings.load(tmp_path / "appdata" / "settings.json").was_running is False
    assert {"starting", "running", "stopped"} <= {s.state for s in seen}


def test_quitting_while_running_remembers_to_resume(env):
    tmp_path, rec, out = env
    c = make_controller(tmp_path)
    c.set_recordings_dir(rec)
    c.set_transcripts_dir(out)
    c.start()
    assert pump_until(lambda: c.status().state == "running")
    c.shutdown(timeout=5)
    assert c.status().state == "stopped"
    assert Settings.load(tmp_path / "appdata" / "settings.json").was_running is True


def test_relaunch_resumes_if_it_was_running(env):
    tmp_path, rec, out = env
    c = make_controller(tmp_path, settings=Settings(str(rec), str(out), was_running=True))
    assert c.resume_if_needed() is True
    assert pump_until(lambda: c.status().state == "running")
    c.shutdown(timeout=5)


def test_relaunch_stays_stopped_if_it_was_stopped(env):
    tmp_path, rec, out = env
    c = make_controller(tmp_path, settings=Settings(str(rec), str(out), was_running=False))
    assert c.resume_if_needed() is False
    assert c.status().state == "stopped"


def test_status_when_stopped_still_shows_saved_counts(env):
    tmp_path, rec, out = env
    c = make_controller(tmp_path)
    c.failure_store.record(str(rec / "bad.wav"), "bad.wav", "corrupt", 1, 1)
    s = c.status()
    assert (s.state, s.failed, s.waiting, s.current) == ("stopped", 1, 0, None)
    assert [f.name for f in c.failures()] == ["bad.wav"]


# --- accuracy and the one-time download ------------------------------------------------------------

def test_standard_is_the_default_and_is_bundled(env):
    tmp_path, _, _ = env
    c = make_controller(tmp_path)
    assert c.settings.accuracy == "standard"
    assert c.model_available("standard")
    assert not c.model_available("best")


def test_choosing_a_model_that_is_not_downloaded_does_not_switch(env):
    tmp_path, _, _ = env
    c = make_controller(tmp_path)
    assert c.set_accuracy("best") is False
    assert c.settings.accuracy == "standard"


def test_downloading_a_model_reports_progress_then_switches_to_it(env):
    tmp_path, _, _ = env

    def fake_download(spec, dest, progress, should_cancel):
        folder = write_model(dest / spec.model_name, spec)
        progress(spec.download_size // 2, spec.download_size)
        progress(spec.download_size, spec.download_size)
        return folder

    c = make_controller(tmp_path, downloader=fake_download)
    progress, finished = [], []
    c.downloadProgress.connect(lambda done, total: progress.append(done))
    c.downloadFinished.connect(lambda key, error: finished.append((key, error)))
    c.download("best")
    assert pump_until(lambda: finished)
    assert finished == [("best", "")]
    assert progress[-1] > 0
    assert c.model_available("best")
    assert c.settings.accuracy == "best"


def test_a_failed_download_keeps_the_previous_choice(env):
    from call_transcriber.core.models import DownloadError

    tmp_path, _, _ = env

    def offline(spec, dest, progress, should_cancel):
        raise DownloadError("Could not download the model. Check the internet connection and try again.")

    c = make_controller(tmp_path, downloader=offline)
    finished = []
    c.downloadFinished.connect(lambda key, error: finished.append((key, error)))
    c.download("fast")
    assert pump_until(lambda: finished)
    assert "internet" in finished[0][1]
    assert c.settings.accuracy == "standard"


# --- start automatically -----------------------------------------------------------------------------

def test_autostart_checkbox_registers_and_unregisters(env):
    tmp_path, _, _ = env
    auto = FakeAutostart()
    c = make_controller(tmp_path, autostart=auto)
    c.set_autostart(True)
    assert auto.enabled and Settings.load(tmp_path / "appdata" / "settings.json").autostart
    c.set_autostart(False)
    assert not auto.enabled and not Settings.load(tmp_path / "appdata" / "settings.json").autostart


def test_autostart_entry_is_refreshed_on_launch_in_case_the_app_moved(env):
    tmp_path, _, _ = env
    auto = FakeAutostart()
    make_controller(tmp_path, autostart=auto, settings=Settings(autostart=True))
    assert auto.calls == ["enable"]


def test_relaunch_resumes_even_if_the_recordings_share_is_not_mounted_yet(env):
    # After a reboot the app can start before the network drive is connected.
    tmp_path, rec, out = env
    share = tmp_path / "share" / "recordings"
    c = make_controller(tmp_path, settings=Settings(str(share), str(out), was_running=True))
    assert c.resume_if_needed() is True
    assert pump_until(lambda: c.status().state == "running" and c.status().message)
    assert "recordings folder" in c.status().message.lower()
    share.mkdir(parents=True)
    (share / "a.wav").write_bytes(b"x")
    assert pump_until(lambda: (out / "a.txt").exists())
    c.shutdown(timeout=5)


# --- CPU cores and the speed check -----------------------------------------------------------------

from call_transcriber.core.speedcheck import SpeedCheckCancelled, SpeedResult  # noqa: E402

M5_LIKE = [SpeedResult(2, 14.0, 60.0), SpeedResult(4, 7.5, 60.0), SpeedResult(6, 7.4, 60.0), SpeedResult(8, 7.9, 60.0)]


def test_start_uses_the_chosen_number_of_cores(env):
    tmp_path, rec, out = env
    calls = []
    c = make_controller(tmp_path, settings=Settings(str(rec), str(out), cpu_threads=6), factory_calls=calls)
    c.start()
    c.shutdown(timeout=5)
    assert calls == [6]


def test_speed_check_tries_each_core_count_and_recommends_one(env):
    tmp_path, _, _ = env
    seen = {}

    def checker(model_dir, model_name, counts, progress, should_cancel):
        seen.update(model_name=model_name, counts=counts)
        for i, t in enumerate(counts, 1):
            progress(i, len(counts), t)
        return M5_LIKE

    c = make_controller(tmp_path, speed_checker=checker, cpu_count=10)
    progress, finished = [], []
    c.speedProgress.connect(lambda i, n, t: progress.append(t))
    c.speedFinished.connect(lambda results, best, error: finished.append((results, best, error)))
    assert c.check_speed() is None
    assert pump_until(lambda: finished)
    assert seen == {"model_name": "small.en", "counts": [2, 4, 6, 8]}
    assert progress == [2, 4, 6, 8]
    assert finished == [(M5_LIKE, 4, "")]


def test_speed_check_can_be_cancelled(env):
    tmp_path, _, _ = env

    def slow_checker(model_dir, model_name, counts, progress, should_cancel):
        while not should_cancel():
            pass
        raise SpeedCheckCancelled()

    c = make_controller(tmp_path, speed_checker=slow_checker)
    finished = []
    c.speedFinished.connect(lambda results, best, error: finished.append(error))
    c.check_speed()
    c.cancel_speed_check()
    assert pump_until(lambda: finished)
    assert "cancelled" in finished[0]


def test_speed_check_is_refused_while_running(env):
    tmp_path, rec, out = env
    c = make_controller(tmp_path, settings=Settings(str(rec), str(out)))
    c.start()
    try:
        assert "stop" in c.check_speed().lower()
    finally:
        c.shutdown(timeout=5)


def test_choosing_a_result_saves_the_cores_and_the_measured_speed(env):
    tmp_path, _, _ = env
    c = make_controller(tmp_path)
    c.use_speed_result(SpeedResult(6, 12.0, 60.0))
    s = Settings.load(tmp_path / "appdata" / "settings.json")
    assert (s.cpu_threads, s.speed_checked_with, s.seconds_per_five_minutes) == (6, "standard", 60.0)


def test_speed_summary_before_any_check(env):
    tmp_path, _, _ = env
    c = make_controller(tmp_path, cpu_count=10)
    assert c.speed_summary() == "Using 4 of 10 CPU cores. Click Check speed to find the best setting for this computer."


def test_speed_summary_after_a_check(env):
    tmp_path, _, _ = env
    c = make_controller(tmp_path, cpu_count=10)
    c.use_speed_result(SpeedResult(4, 7.5, 60.0))
    assert c.speed_summary() == "Using 4 of 10 CPU cores: a 5-minute call takes about 38 s."
    c.use_speed_result(SpeedResult(2, 30.0, 60.0))
    assert c.speed_summary() == "Using 2 of 10 CPU cores: a 5-minute call takes about 2 min 30 s."


def test_speed_summary_says_when_the_check_used_another_accuracy(env):
    tmp_path, _, _ = env
    c = make_controller(tmp_path, cpu_count=10)
    c.use_speed_result(SpeedResult(4, 7.5, 60.0))
    c.settings.accuracy = "best"
    assert c.speed_summary() == "Using 4 of 10 CPU cores (speed was checked with Standard; check again for Best)."
