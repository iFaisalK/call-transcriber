import pytest

from call_transcriber.core.service import Status
from call_transcriber.core.speedcheck import SpeedResult
from call_transcriber.gui.main_window import FailedDialog, MainWindow, SpeedCheckDialog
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


def test_shows_the_chosen_folders_and_standard_accuracy(window):
    w, c, rec, out = window
    assert w.recordings_path.text() == str(rec)
    assert w.transcripts_path.text() == str(out)
    assert w.accuracy_buttons["standard"].isChecked()
    assert w.status_label.text() == "Stopped"
    assert w.start_button.text() == "Start"


def test_shows_the_counts_from_a_status_update(window):
    w, *_ = window
    w.show_status(Status("running", "sub/call-9.wav", 4, 12, 2, None))
    assert w.status_label.text() == "Running"
    assert w.now_value.text() == "sub/call-9.wav"
    assert (w.waiting_value.text(), w.done_value.text(), w.failed_value.text()) == ("4", "12", "2")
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


def test_speed_line_is_shown_and_locked_while_running(window):
    w, c, *_ = window
    assert w.speed_label.text() == c.speed_summary()
    w.show_status(Status("running", None, 0, 0, 0, None))
    assert not w.check_speed_button.isEnabled()
    w.show_status(Status("stopped", None, 0, 0, 0, None))
    assert w.check_speed_button.isEnabled()


def test_speed_check_dialog_preselects_the_recommendation_and_applies_the_choice(tmp_path, qapp):
    from tests.gui.test_controller import M5_LIKE, make_controller

    c = make_controller(tmp_path, speed_checker=lambda d, n, counts, progress, should_cancel: M5_LIKE)
    w = MainWindow(c)
    dialog = SpeedCheckDialog(c, w)
    dialog.start_button.click()
    assert pump_until(lambda: dialog.table.rowCount() == 4)
    rows = [[dialog.table.item(r, col).text() for col in range(4)] for r in range(4)]
    assert rows[1] == ["4", "38 s", "8.0x", "Recommended"]
    assert dialog.selected_result() == SpeedResult(4, 7.5, 60.0)
    dialog.table.selectRow(3)
    dialog.use_button.click()
    assert c.settings.cpu_threads == 8
    w.refresh_speed()
    assert w.speed_label.text().startswith("Using 8 of 10 CPU cores")
    w.deleteLater()
