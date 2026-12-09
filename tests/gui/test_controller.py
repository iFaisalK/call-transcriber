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
                    cpu_count=10, factory_calls=None, transcribers=None):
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

        def make():
            t = FakeTranscriber(cpu_threads)
            if transcribers is not None:
                transcribers.append(t)
            return t
        return make

    c = Controller(
        app_data=data,
        bundled_models=make_bundled_models(tmp_path) if not (tmp_path / "bundled").exists() else tmp_path / "bundled",
        transcriber_factory=factory,
        cpu_count=cpu_count,
        autostart=autostart or FakeAutostart(),
        keep_awake=lambda busy: None,
        service_options={"settle_seconds": 0, "scan_interval": 0.05, "idle_wait": 0.02},
        catalogue=TINY_MODELS,
        memory=64 * 1024 ** 3,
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
    assert pump_until(lambda: {"starting", "running", "stopped"} <= {s.state for s in seen})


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

def test_fast_is_the_default_and_fast_and_standard_are_bundled(env):
    tmp_path, _, _ = env
    c = make_controller(tmp_path)
    assert c.settings.accuracy == "fast"
    assert c.model_available("fast")
    assert c.model_available("standard")
    assert not c.model_available("best")


def test_choosing_a_model_that_is_not_downloaded_does_not_switch(env):
    tmp_path, _, _ = env
    c = make_controller(tmp_path)
    assert c.set_accuracy("best") is False
    assert c.settings.accuracy == "fast"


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
    c.download("best")
    assert pump_until(lambda: finished)
    assert "internet" in finished[0][1]
    assert c.settings.accuracy == "fast"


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
    assert c.parallel() == (6, 1)
    c.start()
    c.shutdown(timeout=5)
    assert calls == [1]  # cores for each of the 6 recordings at once (Fast)


def test_speed_check_tries_each_core_count_and_recommends_one(env):
    tmp_path, _, _ = env
    seen = {}

    def checker(model_dir, model_name, counts, progress, should_cancel, **_):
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
    assert seen == {"model_name": "base.en", "counts": [2, 4, 5, 8, 10]}
    assert progress == [2, 4, 5, 8, 10]
    assert finished == [(M5_LIKE, 6, "")]  # the fastest


def test_speed_check_can_be_cancelled(env):
    tmp_path, _, _ = env

    def slow_checker(model_dir, model_name, counts, progress, should_cancel, **_):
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


def running_controller(tmp_path, rec, out, **kwargs):
    c = make_controller(tmp_path, settings=Settings(str(rec), str(out)), **kwargs)
    assert c.start() is None
    assert pump_until(lambda: c.status().state == "running")
    return c


def test_speed_check_while_running_pauses_the_work_then_carries_on(env):
    tmp_path, rec, out = env
    states = []

    def checker(model_dir, model_name, counts, progress, should_cancel, **_):
        states.append(c.status().state)  # nothing else may compete for the CPU while timing
        return M5_LIKE

    c = running_controller(tmp_path, rec, out, speed_checker=checker)
    finished = []
    c.speedFinished.connect(lambda results, best, error: finished.append(error))
    try:
        assert c.check_speed() is None
        assert pump_until(lambda: finished)
        assert states == ["stopped"]
        assert finished == [""]
        assert pump_until(lambda: c.status().state == "running")
        assert Settings.load(tmp_path / "appdata" / "settings.json").was_running
    finally:
        c.shutdown(timeout=5)


def test_staff_are_told_the_work_is_paused_during_the_check(env):
    import threading

    tmp_path, rec, out = env
    release = threading.Event()
    checking = threading.Event()

    def checker(model_dir, model_name, counts, progress, should_cancel, **_):
        checking.set()
        release.wait(5)
        return M5_LIKE

    c = running_controller(tmp_path, rec, out, speed_checker=checker)
    seen = []
    c.statusChanged.connect(seen.append)
    try:
        c.check_speed()
        assert checking.wait(5)
        assert pump_until(lambda: seen and seen[-1].state == "stopped")
        assert "paused" in seen[-1].message.lower()
        assert "paused" in c.status().message.lower()
        assert "wait" in c.start().lower()  # Start from the tray is refused until the check ends
    finally:
        release.set()
        assert pump_until(lambda: c.status().state == "running")
        c.shutdown(timeout=5)


def test_stop_during_a_paused_check_keeps_it_stopped(env):
    import threading

    tmp_path, rec, out = env
    release = threading.Event()

    def checker(model_dir, model_name, counts, progress, should_cancel, **_):
        release.wait(5)
        return M5_LIKE

    c = running_controller(tmp_path, rec, out, speed_checker=checker)
    finished = []
    c.speedFinished.connect(lambda results, best, error: finished.append(error))
    c.check_speed()
    assert pump_until(lambda: c.status().state == "stopped")
    c.stop()
    release.set()
    assert pump_until(lambda: finished)
    assert pump_until(lambda: not c.is_checking_speed)
    assert c.status().state == "stopped"
    assert c.status().message is None
    c.shutdown(timeout=5)


def test_quitting_during_a_check_does_not_start_the_work_again(env):
    tmp_path, rec, out = env

    def checker(model_dir, model_name, counts, progress, should_cancel, **_):
        while not should_cancel():
            pass
        raise SpeedCheckCancelled()

    c = running_controller(tmp_path, rec, out, speed_checker=checker)
    c.check_speed()
    assert pump_until(lambda: c.status().state == "stopped")
    c.shutdown(timeout=5)
    assert not c.is_checking_speed
    assert c.status().state == "stopped"
    assert Settings.load(tmp_path / "appdata" / "settings.json").was_running  # resumes on next launch


def test_cores_can_be_changed_while_running_and_apply_from_the_next_recording(env):
    tmp_path, rec, out = env
    transcribers = []
    c = running_controller(tmp_path, rec, out, transcribers=transcribers)
    try:
        assert c.set_cpu_threads(6) is None
        (rec / "call.wav").write_bytes(b"audio")
        assert pump_until(lambda: (out / "call.txt").exists())
        assert transcribers[0].threads_used == [1]  # 6 cores with Fast: 6 recordings at once, 1 core each
        assert Settings.load(tmp_path / "appdata" / "settings.json").cpu_threads == 6
    finally:
        c.shutdown(timeout=5)


def test_cores_chosen_while_stopped_are_used_at_the_next_start(env):
    tmp_path, rec, out = env
    calls = []
    c = make_controller(tmp_path, settings=Settings(str(rec), str(out)), factory_calls=calls)
    c.set_cpu_threads(2)
    c.start()
    c.shutdown(timeout=5)
    assert calls == [1]


def test_an_impossible_core_count_is_refused(env):
    tmp_path, _, _ = env
    c = make_controller(tmp_path, cpu_count=10)
    assert c.set_cpu_threads(0)
    assert c.set_cpu_threads(11)
    assert c.settings.cpu_threads is None and c.cores == 10


def test_core_choices_go_up_to_what_the_computer_has(env):
    tmp_path, _, _ = env
    assert make_controller(tmp_path, cpu_count=10).core_choices() == list(range(1, 11))


def test_core_choices_include_a_saved_count_above_this_computers(env):
    tmp_path, _, _ = env
    c = make_controller(tmp_path, settings=Settings(cpu_threads=4), cpu_count=2)
    assert c.core_choices() == [1, 2, 3, 4]


def test_all_cores_are_used_unless_staff_choose_fewer(env):
    tmp_path, _, _ = env
    c = make_controller(tmp_path, cpu_count=10)
    assert (c.cores, c.parallel()) == (10, (10, 1))
    c.settings.accuracy = "standard"
    assert c.parallel() == (5, 2)


def test_the_speed_check_times_the_same_split_the_app_uses(env):
    tmp_path, _, _ = env
    splits = {}

    def checker(model_dir, model_name, counts, progress, should_cancel, split):
        splits.update({n: split(n) for n in counts})
        return M5_LIKE

    c = make_controller(tmp_path, speed_checker=checker, cpu_count=10)
    finished = []
    c.speedFinished.connect(lambda results, best, error: finished.append(error))
    c.check_speed()
    assert pump_until(lambda: finished)
    assert splits == {2: (2, 1), 4: (4, 1), 5: (5, 1), 8: (8, 1), 10: (10, 1)}


def test_choosing_a_result_saves_the_cores_and_every_measured_speed(env):
    tmp_path, _, _ = env
    c = make_controller(tmp_path)
    c.use_speed_result(M5_LIKE[2], M5_LIKE)
    s = Settings.load(tmp_path / "appdata" / "settings.json")
    assert (s.cpu_threads, s.speed_checked_with) == (6, "fast")
    assert s.speed_results == {2: 70.0, 4: 37.5, 6: 37.0, 8: 39.5}


def test_speed_summary_before_any_check(env):
    tmp_path, _, _ = env
    c = make_controller(tmp_path, cpu_count=10)
    assert c.speed_summary() == ("10 recordings at once, 1 core each. "
                                 "Click Check speed to find the fastest setting for this computer.")


def test_speed_summary_for_the_fastest_count(env):
    tmp_path, _, _ = env
    c = make_controller(tmp_path, cpu_count=10)
    c.use_speed_result(M5_LIKE[2], M5_LIKE)
    assert c.speed_summary() == ("6 recordings at once, 1 core each. "
                                 "A 5-minute call takes about 37 s on average (the fastest).")


def test_speed_summary_for_another_measured_count(env):
    tmp_path, _, _ = env
    c = make_controller(tmp_path, cpu_count=10)
    c.use_speed_result(M5_LIKE[0], M5_LIKE)
    assert c.speed_summary() == ("2 recordings at once, 1 core each. A 5-minute call takes about 70 s on average. "
                                 "Fastest: 6 cores, about 37 s.")


def test_speed_summary_for_a_count_that_was_not_measured(env):
    tmp_path, _, _ = env
    c = make_controller(tmp_path, cpu_count=10)
    c.use_speed_result(M5_LIKE[1], M5_LIKE)
    c.set_cpu_threads(1)
    assert c.speed_summary() == "One recording at a time, 1 core. 1 core was not measured. Fastest: 6 cores, about 37 s."


def test_speed_summary_says_when_the_check_used_another_accuracy(env):
    tmp_path, _, _ = env
    c = make_controller(tmp_path, cpu_count=10)
    c.use_speed_result(M5_LIKE[1], M5_LIKE)
    c.settings.accuracy = "best"
    assert c.speed_summary() == ("2 recordings at once, 2 cores each. "
                                 "Speed was checked with Fast. Click Check speed again for Best.")


# --- redoing transcripts made with older settings ----------------------------------------------

OLDER_TRANSCRIPT = ("Recording: call.wav\nLength: 00:03\nTranscribed: 2026-11-01 09:00:00\nModel: base.en\n\n"
                    "[00:00] Old words.\n")


def test_redo_choice_is_saved_and_applies_while_running(env):
    tmp_path, rec, out = env
    (rec / "call.wav").write_bytes(b"audio")
    out.mkdir(exist_ok=True)
    (out / "call.txt").write_text(OLDER_TRANSCRIPT, encoding="utf-8")
    c = running_controller(tmp_path, rec, out)
    try:
        c.set_redo_older(True)
        assert Settings.load(tmp_path / "appdata" / "settings.json").redo_older is True
        assert pump_until(lambda: "Words from call.wav." in (out / "call.txt").read_text(encoding="utf-8"))
        c.set_redo_older(False)
        assert Settings.load(tmp_path / "appdata" / "settings.json").redo_older is False
    finally:
        c.shutdown(timeout=5)


def test_redo_choice_is_given_to_the_worker_at_start(env):
    tmp_path, rec, out = env
    (rec / "call.wav").write_bytes(b"audio")
    out.mkdir(exist_ok=True)
    (out / "call.txt").write_text(OLDER_TRANSCRIPT, encoding="utf-8")
    c = make_controller(tmp_path, settings=Settings(str(rec), str(out), redo_older=True))
    try:
        assert c.start() is None
        assert pump_until(lambda: "Words from call.wav." in (out / "call.txt").read_text(encoding="utf-8"))
    finally:
        c.shutdown(timeout=5)
