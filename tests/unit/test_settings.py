import json
from pathlib import Path

from call_transcriber.core.settings import Settings, app_data_dir


# --- where per-user data lives -------------------------------------------------------------

def test_windows_uses_local_app_data():
    env = {"LOCALAPPDATA": r"C:\Users\amy\AppData\Local"}
    assert app_data_dir("win32", env, Path("/home")) == Path(r"C:\Users\amy\AppData\Local") / "Call Transcriber"


def test_macos_uses_application_support():
    assert app_data_dir("darwin", {}, Path("/Users/amy")) == Path("/Users/amy/Library/Application Support/Call Transcriber")


def test_an_override_folder_is_honoured_for_tests_and_support():
    env = {"CALL_TRANSCRIBER_HOME": "/tmp/ct"}
    assert app_data_dir("darwin", env, Path("/Users/amy")) == Path("/tmp/ct")


# --- settings -------------------------------------------------------------------------------

def test_defaults_on_first_run(tmp_path):
    s = Settings.load(tmp_path / "settings.json")
    assert (s.recordings_dir, s.transcripts_dir, s.accuracy, s.autostart, s.was_running) == (
        None, None, "standard", False, False)


def test_settings_survive_a_restart(tmp_path):
    f = tmp_path / "settings.json"
    Settings(recordings_dir="/r", transcripts_dir="/t", accuracy="best", autostart=True, was_running=True).save(f)
    s = Settings.load(f)
    assert (s.recordings_dir, s.transcripts_dir, s.accuracy, s.autostart, s.was_running) == (
        "/r", "/t", "best", True, True)


def test_an_unknown_accuracy_falls_back_to_standard(tmp_path):
    f = tmp_path / "settings.json"
    f.write_text(json.dumps({"accuracy": "ultra"}), encoding="utf-8")
    assert Settings.load(f).accuracy == "standard"


def test_wrongly_typed_or_unknown_values_are_ignored(tmp_path):
    f = tmp_path / "settings.json"
    f.write_text(json.dumps({"autostart": "yes", "recordings_dir": 5, "colour": "blue"}), encoding="utf-8")
    s = Settings.load(f)
    assert (s.autostart, s.recordings_dir) == (False, None)


def test_a_damaged_settings_file_gives_defaults(tmp_path):
    f = tmp_path / "settings.json"
    f.write_text("{{{", encoding="utf-8")
    assert Settings.load(f) == Settings()


# --- CPU cores chosen after a speed check --------------------------------------------------------

def test_cores_default_to_the_measured_four_and_no_speed_check_yet(tmp_path):
    s = Settings.load(tmp_path / "settings.json")
    assert (s.cpu_threads, s.speed_checked_with, s.seconds_per_five_minutes) == (4, None, None)


def test_chosen_cores_and_the_speed_check_result_survive_a_restart(tmp_path):
    f = tmp_path / "settings.json"
    Settings(cpu_threads=6, speed_checked_with="best", seconds_per_five_minutes=61.5).save(f)
    s = Settings.load(f)
    assert (s.cpu_threads, s.speed_checked_with, s.seconds_per_five_minutes) == (6, "best", 61.5)


def test_an_impossible_core_count_falls_back_to_four(tmp_path):
    f = tmp_path / "settings.json"
    for bad in (0, -2, 500, "8", 2.5, True):
        f.write_text(json.dumps({"cpu_threads": bad}), encoding="utf-8")
        assert Settings.load(f).cpu_threads == 4, bad
