"""The main window and the Failed list."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import APP_NAME
from ..core.eta import format_time_left
from ..core.service import Status
from ..core.speedcheck import format_duration
from .controller import Controller

_STATE_TEXT = {"stopped": "Stopped", "starting": "Starting…", "running": "Running", "stopping": "Stopping…"}
_STATE_COLOUR = {"stopped": "#8A8F98", "starting": "#D97706", "running": "#16A34A", "stopping": "#D97706"}
_HINTS = {
    "fast": "The quickest. Choose Standard if transcripts miss too many words.",
    "standard": "More accurate, about 3 times slower than Fast.",
    "best": "Most accurate, but 2 to 3 times slower than Standard.",
}


def now_text(status: Status) -> str:
    """'a.mp3 and 3 more' when several recordings are being transcribed at once."""
    if not status.current:
        return "Nothing"
    return f"{status.current} and {status.others} more" if status.others else status.current


def waiting_text(status: Status) -> str:
    """'23,970 (about 26 hours left)' while running; just the count otherwise."""
    count = f"{status.waiting:,}"
    if status.state != "running" or status.waiting == 0:
        return count
    if status.seconds_left is None:
        return f"{count} (working out the time left)"
    return f"{count} ({format_time_left(status.seconds_left)} left)"


def redo_text(status: Status) -> str:
    """'18,618 left (about 9 hours)' for the Redo row (shown while redo is ticked)."""
    left = status.redo_left or 0
    if status.redo_counting:
        return f"{left:,} found so far, still looking" if left else "Looking for older transcripts…"
    if left == 0:
        return "None left"
    if status.state != "running":
        return f"{left:,} left"
    if status.redo_seconds_left is None:
        return f"{left:,} left (working out the time left)"
    return f"{left:,} left ({format_time_left(status.redo_seconds_left)})"


def _size(n: int) -> str:
    return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{n / 1e6:.0f} MB"


def _section(text: str) -> QLabel:
    label = QLabel(text.upper())
    font = label.font()
    font.setPointSizeF(font.pointSizeF() * 0.85)
    font.setWeight(QFont.Weight.DemiBold)
    font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 108)
    label.setFont(font)
    label.setStyleSheet("color: palette(placeholder-text);")
    return label


class PathLabel(QLabel):
    """Shows a folder path shortened in the middle to fit; the full path is in the tooltip."""

    def __init__(self):
        super().__init__()
        self._full = ""
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(240)

    def text(self) -> str:  # the full path, whatever is displayed
        return self._full

    def setText(self, text: str) -> None:
        self._full = text
        self.setToolTip(text)
        self._elide()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._elide()

    def _elide(self) -> None:
        shown = self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideMiddle, max(self.width(), 40))
        super().setText(shown)


class FailedDialog(QDialog):
    def __init__(self, failures, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Failed recordings")
        self.resize(720, 360)
        layout = QVBoxLayout(self)
        intro = QLabel("These recordings could not be transcribed. Each is tried again only if the file changes.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.table = QTableWidget(len(failures), 3)
        self.table.setHorizontalHeaderLabels(["Recording", "Reason", "When"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        for row, f in enumerate(failures):
            when = f.failed_at.replace("T", " ")
            for col, text in enumerate((f.name, f.reason, when)):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                self.table.setItem(row, col, item)
        layout.addWidget(self.table)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class SpeedCheckDialog(QDialog):
    """Measures this computer at a few core counts; staff choose one (the recommended one is selected)."""

    def __init__(self, controller: Controller, parent=None):
        super().__init__(parent)
        self.controller = controller
        self._results = []
        self.setWindowTitle("Check speed")
        self.setMinimumWidth(520)
        layout = QVBoxLayout(self)
        label = controller.catalogue[controller.settings.accuracy].label
        text = ("This measures how fast this computer transcribes with different numbers of CPU cores, "
                f"using a 1-minute sample call and the {label} accuracy. It takes a few minutes.")
        if controller.is_running:
            text += (" Transcribing pauses during the check and carries on by itself afterwards"
                     " (the recording in progress is started again).")
        self.intro = QLabel(text)
        self.intro.setWordWrap(True)
        layout.addWidget(self.intro)
        note = QLabel("Each number of cores is timed the way the app works: split into several recordings "
                      "at once. The fastest is marked and selected.")
        note.setWordWrap(True)
        note.setStyleSheet("color: palette(placeholder-text);")
        layout.addWidget(note)

        self.progress_label = QLabel()
        self.progress_bar = QProgressBar()
        self.progress_bar.setTextVisible(False)
        layout.addWidget(self.progress_label)
        layout.addWidget(self.progress_bar)
        self.progress_bar.hide()

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["CPU cores", "Recordings at once", "5-minute call takes", "Speed", ""])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(lambda: self.use_button.setEnabled(self.selected_result() is not None))
        self.table.hide()
        layout.addWidget(self.table)

        buttons = QHBoxLayout()
        self.start_button = QPushButton("Start check")
        self.start_button.setDefault(True)
        self.start_button.clicked.connect(self._start)
        self.cancel_button = QPushButton("Cancel check")
        self.cancel_button.clicked.connect(self.controller.cancel_speed_check)
        self.cancel_button.hide()
        self.use_button = QPushButton("Use this")
        self.use_button.setEnabled(False)
        self.use_button.clicked.connect(self._use)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        buttons.addWidget(self.start_button)
        buttons.addWidget(self.cancel_button)
        buttons.addStretch(1)
        buttons.addWidget(self.use_button)
        buttons.addWidget(close)
        layout.addLayout(buttons)

        controller.speedProgress.connect(self._progress, Qt.ConnectionType.QueuedConnection)
        controller.speedFinished.connect(self._finished, Qt.ConnectionType.QueuedConnection)

    def _start(self) -> None:
        problem = self.controller.check_speed()
        if problem:
            self.progress_label.setText(problem)
            return
        self.table.hide()
        self.use_button.setEnabled(False)
        self.start_button.setEnabled(False)
        self.cancel_button.show()
        self.progress_label.setText("Starting…")
        self.progress_bar.setRange(0, 0)
        self.progress_bar.show()

    def _progress(self, step: int, steps: int, threads: int) -> None:
        self.progress_bar.setRange(0, steps)
        self.progress_bar.setValue(step - 1)
        self.progress_label.setText(f"Testing {threads} cores ({step} of {steps})…")

    def _finished(self, results, best, error: str) -> None:
        self.progress_bar.hide()
        self.cancel_button.hide()
        self.start_button.setEnabled(True)
        if error:
            self.progress_label.setText(error)
            return
        self.progress_label.setText("Choose how many cores to use, then click Use this.")
        self._results = list(results)
        self.table.setRowCount(len(self._results))
        for row, r in enumerate(self._results):
            cells = (str(r.threads), str(self.controller.split(r.threads)[0]),
                     format_duration(r.seconds_per_five_minutes), f"{r.times_real_time:.1f}x",
                     "Fastest" if r.threads == best else "")
            for col, text in enumerate(cells):
                self.table.setItem(row, col, QTableWidgetItem(text))
            if r.threads == best:
                self.table.selectRow(row)
        rows_height = sum(self.table.rowHeight(r) for r in range(self.table.rowCount()))
        self.table.setFixedHeight(self.table.horizontalHeader().height() + rows_height + 4)
        self.table.show()
        self.adjustSize()

    def selected_result(self):
        rows = self.table.selectionModel().selectedRows()
        return self._results[rows[0].row()] if rows else None

    def _use(self) -> None:
        result = self.selected_result()
        if result is not None:
            self.controller.use_speed_result(result, self._results)
            self.accept()

    def reject(self) -> None:
        self.controller.cancel_speed_check()
        super().reject()


class MainWindow(QWidget):
    hiddenToTray = Signal()

    def __init__(self, controller: Controller):
        super().__init__()
        self.controller = controller
        self._state = "stopped"
        self._allow_close = False
        self._told_about_tray = False
        self.setWindowTitle(APP_NAME)
        self.setMinimumWidth(560)
        self.resize(640, 10)
        self._build()
        self._load_settings()
        controller.statusChanged.connect(self.show_status, Qt.ConnectionType.QueuedConnection)
        controller.downloadProgress.connect(self._download_progress, Qt.ConnectionType.QueuedConnection)
        controller.downloadFinished.connect(self._download_finished, Qt.ConnectionType.QueuedConnection)
        self.show_status(controller.status())
        self._refresh = QTimer(self)
        self._refresh.timeout.connect(lambda: self.show_status(self.controller.status()))
        self._refresh.start(30_000)  # "Done today" rolls over at midnight even when idle

    # --- layout --------------------------------------------------------------------------------

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 20, 24, 20)
        outer.setSpacing(6)

        title = QLabel(APP_NAME)
        font = title.font()
        font.setPointSizeF(font.pointSizeF() * 1.6)
        font.setWeight(QFont.Weight.Bold)
        title.setFont(font)
        outer.addWidget(title)
        subtitle = QLabel("Writes a transcript of every call recording. Everything stays on this computer.")
        subtitle.setWordWrap(True)
        subtitle.setStyleSheet("color: palette(placeholder-text);")
        outer.addWidget(subtitle)
        outer.addSpacing(14)

        # Folders
        outer.addWidget(_section("Folders"))
        folders = QGridLayout()
        folders.setHorizontalSpacing(12)
        folders.setColumnStretch(1, 1)
        self.recordings_path, self.change_recordings = self._folder_row(folders, 0, "Recordings")
        self.transcripts_path, self.change_transcripts = self._folder_row(folders, 1, "Transcripts")
        self.change_recordings.clicked.connect(self._choose_recordings)
        self.change_transcripts.clicked.connect(self._choose_transcripts)
        outer.addLayout(folders)
        outer.addSpacing(14)

        # Accuracy
        outer.addWidget(_section("Accuracy"))
        row = QHBoxLayout()
        self.accuracy_group = QButtonGroup(self)
        self.accuracy_buttons: dict[str, QRadioButton] = {}
        for key, spec in self.controller.catalogue.items():
            button = QRadioButton(spec.label)
            self.accuracy_group.addButton(button)
            self.accuracy_buttons[key] = button
            button.clicked.connect(lambda checked=False, k=key: self._accuracy_clicked(k))
            row.addWidget(button)
            row.addSpacing(10)
        row.addStretch(1)
        outer.addLayout(row)
        self.accuracy_hint = QLabel()
        self.accuracy_hint.setWordWrap(True)
        self.accuracy_hint.setStyleSheet("color: palette(placeholder-text);")
        outer.addWidget(self.accuracy_hint)

        self.download_box = QWidget()
        download = QHBoxLayout(self.download_box)
        download.setContentsMargins(0, 4, 0, 0)
        self.download_label = QLabel()
        self.download_bar = QProgressBar()
        self.download_bar.setRange(0, 1000)
        self.download_bar.setTextVisible(False)
        self.download_cancel = QPushButton("Cancel")
        self.download_cancel.clicked.connect(self.controller.cancel_download)
        download.addWidget(self.download_label)
        download.addWidget(self.download_bar, 1)
        download.addWidget(self.download_cancel)
        self.download_box.hide()
        outer.addWidget(self.download_box)

        speed = QHBoxLayout()
        speed.addWidget(QLabel("CPU cores"))
        self.cores_box = QComboBox()
        for n in self.controller.core_choices():
            self.cores_box.addItem(str(n), n)
        self.cores_box.setToolTip("Can be changed at any time. While running, it applies from the next recording.")
        self.cores_box.currentIndexChanged.connect(self._cores_changed)
        speed.addWidget(self.cores_box)
        cores_of = QLabel(f"of {self.controller.cpu_count}")
        cores_of.setStyleSheet("color: palette(placeholder-text);")
        speed.addWidget(cores_of)
        speed.addStretch(1)
        self.check_speed_button = QPushButton("Check speed…")
        self.check_speed_button.clicked.connect(self._check_speed)
        speed.addWidget(self.check_speed_button)
        outer.addSpacing(8)
        outer.addWidget(_section("Speed"))
        outer.addLayout(speed)
        self.speed_label = QLabel()
        self.speed_label.setWordWrap(True)
        self.speed_label.setStyleSheet("color: palette(placeholder-text);")
        outer.addWidget(self.speed_label)
        outer.addSpacing(16)

        # Start / Stop
        run = QHBoxLayout()
        self.start_button = QPushButton("Start")
        self.start_button.setMinimumWidth(130)
        self.start_button.setMinimumHeight(36)
        self.start_button.setDefault(True)
        self.start_button.clicked.connect(self._start_stop)
        run.addWidget(self.start_button)
        run.addSpacing(12)
        self.status_dot = QLabel("●")
        run.addWidget(self.status_dot)
        self.status_label = QLabel()
        bold = self.status_label.font()
        bold.setWeight(QFont.Weight.DemiBold)
        self.status_label.setFont(bold)
        run.addWidget(self.status_label)
        run.addStretch(1)
        outer.addLayout(run)
        outer.addSpacing(10)

        # Counts
        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        line.setFrameShadow(QFrame.Shadow.Sunken)
        outer.addWidget(line)
        counts = QGridLayout()
        counts.setHorizontalSpacing(16)
        counts.setVerticalSpacing(6)
        counts.setColumnStretch(2, 1)
        self.now_value = self._count_row(counts, 0, "Now")
        self.waiting_value = self._count_row(counts, 1, "Waiting")
        self.redo_value = self._count_row(counts, 2, "Redo")
        self.redo_label = counts.itemAtPosition(2, 0).widget()
        self.done_value = self._count_row(counts, 3, "Done today")
        self.failed_value = self._count_row(counts, 4, "Failed")
        self.now_value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.show_failed_button = QPushButton("Show")
        self.show_failed_button.clicked.connect(self._show_failed)
        failed_cell = QHBoxLayout()
        failed_cell.addWidget(self.failed_value)
        failed_cell.addSpacing(8)
        failed_cell.addWidget(self.show_failed_button)
        failed_cell.addStretch(1)
        counts.addLayout(failed_cell, 4, 1, 1, 2)
        outer.addLayout(counts)

        self.message_label = QLabel()
        self.message_label.setWordWrap(True)
        self.message_label.setStyleSheet(
            "background: #FEF3C7; color: #78350F; border: 1px solid #F59E0B; border-radius: 6px; padding: 6px 10px;")
        self.message_label.hide()
        outer.addSpacing(6)
        outer.addWidget(self.message_label)
        outer.addSpacing(10)

        self.locked_hint = QLabel("Stop to change folders or accuracy.")
        self.locked_hint.setStyleSheet("color: palette(placeholder-text);")
        self.locked_hint.hide()
        outer.addWidget(self.locked_hint)

        self.redo_check = QCheckBox("Redo transcripts made with older settings")
        self.redo_check.setToolTip(
            "When there is nothing new to do, transcribe again the recordings whose transcripts an "
            "earlier version made, with the accuracy chosen above. New recordings always come first.")
        self.redo_check.toggled.connect(self.controller.set_redo_older)
        outer.addWidget(self.redo_check)

        self.autostart_check = QCheckBox("Start automatically when the computer starts")
        self.autostart_check.toggled.connect(self._autostart_toggled)
        outer.addWidget(self.autostart_check)
        outer.addStretch(1)

    def _folder_row(self, grid: QGridLayout, row: int, name: str):
        grid.addWidget(QLabel(name), row, 0)
        path = PathLabel()
        grid.addWidget(path, row, 1)
        button = QPushButton("Change…")
        grid.addWidget(button, row, 2)
        return path, button

    def _count_row(self, grid: QGridLayout, row: int, name: str) -> QLabel:
        label = QLabel(name)
        label.setStyleSheet("color: palette(placeholder-text);")
        grid.addWidget(label, row, 0)
        value = QLabel()
        if name != "Failed":
            grid.addWidget(value, row, 1, 1, 2)
        return value

    # --- showing state ---------------------------------------------------------------------------

    def _load_settings(self) -> None:
        s = self.controller.settings
        self._show_path(self.recordings_path, s.recordings_dir)
        self._show_path(self.transcripts_path, s.transcripts_dir)
        self.accuracy_buttons[s.accuracy].setChecked(True)
        self._update_hint(s.accuracy)
        self.refresh_speed()
        self.autostart_check.blockSignals(True)
        self.autostart_check.setChecked(s.autostart)
        self.autostart_check.blockSignals(False)
        self.redo_check.blockSignals(True)
        self.redo_check.setChecked(s.redo_older)
        self.redo_check.blockSignals(False)

    @staticmethod
    def _show_path(label: QLabel, path: str | None) -> None:
        if path:
            label.setText(path)
            label.setStyleSheet("")
        else:
            label.setText("Not chosen yet")
            label.setStyleSheet("color: palette(placeholder-text); font-style: italic;")

    def _update_hint(self, key: str) -> None:
        spec = self.controller.catalogue[key]
        hint = _HINTS[key]
        if not self.controller.model_available(key):
            hint += f" Needs internet once to download ({_size(spec.download_size)})."
        self.accuracy_hint.setText(hint)

    def show_status(self, status: Status) -> None:
        self._state = status.state
        self.status_label.setText(_STATE_TEXT[status.state])
        self.status_dot.setStyleSheet(f"color: {_STATE_COLOUR[status.state]};")
        self.now_value.setText(now_text(status))
        self.waiting_value.setText(waiting_text(status))
        redo_shown = status.redo_left is not None
        self.redo_value.setText(redo_text(status) if redo_shown else "")
        self.redo_value.setVisible(redo_shown)
        self.redo_label.setVisible(redo_shown)
        self.done_value.setText(str(status.done_today))
        self.failed_value.setText(str(status.failed))
        self.show_failed_button.setEnabled(status.failed > 0)
        if status.message:
            self.message_label.setText(status.message)
            self.message_label.show()
        else:
            self.message_label.hide()
        stopped = status.state == "stopped"
        self.start_button.setText("Start" if stopped else "Stop")
        self.start_button.setEnabled(status.state != "stopping" and not self.controller.is_downloading)
        editable = stopped and not self.controller.is_downloading
        for w in (self.change_recordings, self.change_transcripts, *self.accuracy_buttons.values()):
            w.setEnabled(editable)
        self.check_speed_button.setEnabled(not self.controller.is_downloading)
        self.locked_hint.setVisible(not stopped)

    # --- actions -----------------------------------------------------------------------------------

    def _choose(self, title: str, current: str | None) -> Path | None:
        start = current or str(Path.home())
        chosen = QFileDialog.getExistingDirectory(self, title, start)
        return Path(chosen) if chosen else None

    def _choose_recordings(self) -> None:
        path = self._choose("Choose the recordings folder", self.controller.settings.recordings_dir)
        if path is None:
            return
        problem = self.controller.set_recordings_dir(path)
        if problem:
            QMessageBox.warning(self, APP_NAME, problem)
        self._load_settings()

    def _choose_transcripts(self) -> None:
        path = self._choose("Choose the transcripts folder", self.controller.settings.transcripts_dir)
        if path is None:
            return
        problem = self.controller.set_transcripts_dir(path)
        if problem:
            QMessageBox.warning(self, APP_NAME, problem)
        self._load_settings()

    def _start_stop(self) -> None:
        if self._state == "stopped":
            problem = self.controller.start()
            if problem:
                QMessageBox.warning(self, APP_NAME, problem)
            self.show_status(self.controller.status())
        else:
            self.controller.stop()
            self.show_status(self.controller.status())

    def toggle_running(self) -> None:
        self._start_stop()

    def _accuracy_clicked(self, key: str) -> None:
        current = self.controller.settings.accuracy
        if key == current:
            return
        if self.controller.set_accuracy(key):
            self._update_hint(key)
            self.refresh_speed()
            return
        self.accuracy_buttons[current].setChecked(True)  # until the download succeeds
        spec = self.controller.catalogue[key]
        answer = QMessageBox.question(
            self, APP_NAME,
            f"The {spec.label} model needs to be downloaded once ({_size(spec.download_size)}).\n\n"
            "This needs an internet connection this one time. After that it works offline.\n\n"
            "Download it now?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.download_label.setText(f"Downloading {spec.label}…")
        self.download_bar.setValue(0)
        self.download_box.show()
        self.controller.download(key)
        self.show_status(self.controller.status())

    def _download_progress(self, done, total) -> None:
        if total:
            self.download_bar.setValue(int(done * 1000 / total))
            self.download_label.setText(f"Downloading: {_size(done)} of {_size(total)}")

    def _download_finished(self, key: str, error: str) -> None:
        self.download_box.hide()
        self._load_settings()
        self.show_status(self.controller.status())
        if error:
            QMessageBox.warning(self, APP_NAME, error)
        else:
            QMessageBox.information(self, APP_NAME, f"The {self.controller.catalogue[key].label} model is ready and selected.")

    def refresh_speed(self) -> None:
        self.cores_box.blockSignals(True)
        self.cores_box.setCurrentIndex(self.cores_box.findData(self.controller.cores))
        self.cores_box.blockSignals(False)
        self.speed_label.setText(self.controller.speed_summary())

    def _cores_changed(self, index: int) -> None:
        problem = self.controller.set_cpu_threads(self.cores_box.itemData(index))
        if problem:
            QMessageBox.warning(self, APP_NAME, problem)
        self.refresh_speed()

    def _check_speed(self) -> None:
        SpeedCheckDialog(self.controller, self).exec()
        self.refresh_speed()

    def _show_failed(self) -> None:
        FailedDialog(self.controller.failures(), self).exec()

    def _autostart_toggled(self, on: bool) -> None:
        problem = self.controller.set_autostart(on)
        if problem:
            QMessageBox.warning(self, APP_NAME, problem)
            self._load_settings()

    # --- window behaviour -----------------------------------------------------------------------------

    def bring_to_front(self) -> None:
        self.show()
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.raise_()
        self.activateWindow()

    def allow_close(self) -> None:
        self._allow_close = True

    def closeEvent(self, event) -> None:
        if self._allow_close:
            event.accept()
            return
        event.ignore()
        self.hide()
        if not self._told_about_tray:
            self._told_about_tray = True
            self.hiddenToTray.emit()


def tray_place() -> str:
    return "menu bar" if sys.platform == "darwin" else "system tray (by the clock)"
