import pytest

from call_transcriber.core.service import Status
from call_transcriber.core.speedcheck import SpeedResult
from call_transcriber.core.settings import Settings
from call_transcriber.gui.main_window import FailedDialog, MainWindow, SpeedCheckDialog, redo_text, waiting_text
from tests.gui.conftest import pump_until
from tests.gui.test_controller import make_controller


@pytest.fixture
def window(tmp_path, qapp):
    rec, out = tmp_path / "rec", tmp_path / "out"
    rec.mkdir()
    c = make_controller(tmp_path)
    c.set_recordings_dir(rec)
    c.set_transcripts_dir(out)
    w = MainWindow(c)
    yield w, c, rec, out
    c.shutdown(timeout=5)
    w.deleteLater()


def test_shows_the_chosen_folders_and_fast_accuracy(window):
    w, c, rec, out = window
    assert w.recordings_path.text() == str(rec)
    assert w.transcripts_path.text() == str(out)
    assert w.accuracy_buttons["fast"].isChecked()
    assert w.status_label.text() == "Stopped"
    assert w.start_button.text() == "Start"


def test_shows_the_counts_from_a_status_update(window):
    w, *_ = window
    w.show_status(Status("running", "sub/call-9.wav", 4, 12, 2, None, 90.0))
    assert w.status_label.text() == "Running"
    assert w.now_value.text() == "sub/call-9.wav"
    assert (w.waiting_value.text(), w.done_value.text(), w.failed_value.text()) == (
        "4 (about 2 minutes left)", "12", "2")
    assert w.start_button.text() == "Stop"
    assert w.show_failed_button.isEnabled()


def test_settings_are_locked_while_running(window):
    w, *_ = window
    w.show_status(Status("running", None, 0, 0, 0, None))
    assert not w.change_recordings.isEnabled()
    assert not w.change_transcripts.isEnabled()
    assert not any(b.isEnabled() for b in w.accuracy_buttons.values())
    w.show_status(Status("stopped", None, 0, 0, 0, None))
    assert w.change_recordings.isEnabled() and w.accuracy_buttons["fast"].isEnabled()


# --- time left ----------------------------------------------------------------------------------

def test_now_shows_how_many_recordings_are_in_progress(window):
    w, *_ = window
    w.show_status(Status("running", "a.mp3", 9, 0, 0, None, None, 3))
    assert w.now_value.text() == "a.mp3 and 3 more"
    w.show_status(Status("running", "a.mp3", 9, 0, 0, None, None, 0))
    assert w.now_value.text() == "a.mp3"


def test_waiting_shows_the_time_left_while_running(window):
    w, *_ = window
    w.show_status(Status("running", "a.mp3", 23970, 41, 0, None, 26.3 * 3600))
    assert w.waiting_value.text() == "23,970 (about 26 hours left)"


def test_waiting_says_the_time_is_being_worked_out_at_first(window):
    w, *_ = window
    w.show_status(Status("running", "a.mp3", 12, 0, 0, None, None))
    assert w.waiting_value.text() == "12 (working out the time left)"


def test_no_time_left_is_shown_when_stopped_or_nothing_waits():
    assert waiting_text(Status("stopped", None, 12, 0, 0, None, 600.0)) == "12"
    assert waiting_text(Status("running", "a.mp3", 0, 0, 0, None, 30.0)) == "0"


# --- CPU cores ------------------------------------------------------------------------------------

def test_cores_can_be_changed_while_running(window):
    w, c, *_ = window
    w.show_status(Status("running", None, 0, 0, 0, None))
    assert w.cores_box.isEnabled()
    assert w.check_speed_button.isEnabled()
    assert [w.cores_box.itemData(i) for i in range(w.cores_box.count())] == list(range(1, 11))
    assert w.cores_box.currentData() == 10  # all of them unless staff choose fewer
    w.cores_box.setCurrentIndex(w.cores_box.findData(6))
    assert c.settings.cpu_threads == 6
    assert w.speed_label.text() == c.speed_summary()


def test_a_problem_message_is_shown_and_cleared(window):
    w, *_ = window
    w.show_status(Status("running", None, 0, 0, 0, "Cannot reach the recordings folder. Will keep trying."))
    assert "Cannot reach" in w.message_label.text() and not w.message_label.isHidden()
    w.show_status(Status("running", None, 0, 0, 0, None))
    assert w.message_label.isHidden()


def test_start_button_runs_the_service(window):
    w, c, rec, out = window
    (rec / "a.wav").write_bytes(b"x")
    w.start_button.click()
    assert pump_until(lambda: (out / "a.txt").exists())
    assert pump_until(lambda: w.done_value.text() == "1")
    w.start_button.click()
    assert pump_until(lambda: w.status_label.text() == "Stopped")


def test_closing_the_window_hides_it_but_keeps_running(window):
    w, *_ = window
    w.show()
    w.close()
    assert not w.isVisible()
    assert w.controller is not None  # still alive; the tray icon keeps the app going


def test_failed_list_shows_name_and_reason(window, qapp):
    w, c, rec, _ = window
    c.failure_store.record(str(rec / "bad.wav"), "sub/bad.wav", "Not a valid audio file", 1, 1)
    dialog = FailedDialog(c.failures(), w)
    assert dialog.table.rowCount() == 1
    assert dialog.table.item(0, 0).text() == "sub/bad.wav"
    assert dialog.table.item(0, 1).text() == "Not a valid audio file"


def test_speed_line_is_shown(window):
    w, c, *_ = window
    assert w.speed_label.text() == c.speed_summary()


def test_speed_check_dialog_preselects_the_recommendation_and_applies_the_choice(tmp_path, qapp):
    from tests.gui.test_controller import M5_LIKE, make_controller

    c = make_controller(tmp_path, speed_checker=lambda d, n, counts, progress, should_cancel, **_: M5_LIKE)
    w = MainWindow(c)
    dialog = SpeedCheckDialog(c, w)
    dialog.start_button.click()
    assert pump_until(lambda: dialog.table.rowCount() == 4)
    rows = [[dialog.table.item(r, col).text() for col in range(5)] for r in range(4)]
    assert rows[1] == ["4", "4", "38 s", "8.0x", ""]
    assert rows[2] == ["6", "6", "37 s", "8.1x", "Fastest"]
    assert dialog.selected_result() == SpeedResult(6, 7.4, 60.0)
    dialog.table.selectRow(3)
    dialog.use_button.click()
    assert c.settings.cpu_threads == 8
    assert c.settings.speed_results == {2: 70.0, 4: 37.5, 6: 37.0, 8: 39.5}
    w.refresh_speed()
    assert w.cores_box.currentData() == 8
    assert w.speed_label.text() == ("8 recordings at once, 1 core each. A 5-minute call takes about 40 s on average. "
                                    "Fastest: 6 cores, about 37 s.")
    w.deleteLater()


def test_speed_check_dialog_says_transcribing_pauses_when_running(window):
    w, c, *_ = window
    assert "pause" not in SpeedCheckDialog(c, w).intro.text().lower()
    c.start()
    try:
        assert pump_until(lambda: c.status().state == "running")
        assert "pause" in SpeedCheckDialog(c, w).intro.text().lower()
    finally:
        c.stop()


# --- redoing transcripts made with older settings ----------------------------------------------

def redo_status(left, counting=False, seconds=None, state="running"):
    return Status(state, None, 0, 0, 0, None, None, 0, left, counting, seconds)


def test_redo_line_says_how_many_are_left_and_how_long():
    assert redo_text(redo_status(18618, seconds=9.2 * 3600)) == "18,618 left (about 9 hours 10 minutes)"
    assert redo_text(redo_status(12)) == "12 left (working out the time left)"
    assert redo_text(redo_status(12, state="stopped", seconds=600.0)) == "12 left"
    assert redo_text(redo_status(0)) == "None left"


def test_redo_line_says_when_it_is_still_counting():
    assert redo_text(redo_status(0, counting=True)) == "Looking for older transcripts…"
    assert redo_text(redo_status(2000, counting=True)) == "2,000 found so far, still looking"


def test_redo_row_shows_only_while_redo_is_ticked(window):
    w, *_ = window
    w.show_status(redo_status(None))
    assert w.redo_value.isHidden() and w.redo_label.isHidden()
    w.show_status(redo_status(5, seconds=120.0))
    assert not w.redo_value.isHidden()
    assert w.redo_value.text() == "5 left (about 2 minutes)"


def test_redo_tick_box_saves_the_choice(window, tmp_path):
    w, c, *_ = window
    assert not w.redo_check.isChecked()
    w.redo_check.setChecked(True)
    assert Settings.load(tmp_path / "appdata" / "settings.json").redo_older is True
