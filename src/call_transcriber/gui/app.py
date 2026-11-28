"""The running app: one instance per user, a tray / menu bar icon, and the main window."""

from __future__ import annotations

import getpass
import logging
import re
import signal
import sys

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QAction
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from .. import APP_NAME, __version__
from ..core.bundle import bundled_models_dir
from ..core.settings import app_data_dir
from .controller import Controller
from .icons import app_icon, tray_icon
from .main_window import MainWindow, now_text, tray_place, waiting_text

log = logging.getLogger(__name__)


class SingleInstance(QObject):
    """A second launch (double-click, or login while already open) just shows the first window."""

    showRequested = Signal()

    def __init__(self):
        super().__init__()
        user = re.sub(r"[^A-Za-z0-9_.-]", "_", getpass.getuser())
        self._name = f"call-transcriber-{user}"
        self._server: QLocalServer | None = None

    def tell_running_instance(self, message: bytes) -> bool:
        """True if another instance is running (and has been sent `message`)."""
        socket = QLocalSocket()
        socket.connectToServer(self._name)
        if not socket.waitForConnected(500):
            return False
        socket.write(message)
        socket.flush()
        socket.waitForBytesWritten(500)
        socket.disconnectFromServer()
        return True

    def listen(self) -> None:
        QLocalServer.removeServer(self._name)  # stale socket after a crash
        self._server = QLocalServer(self)
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self._server.newConnection.connect(self._on_connection)
        if not self._server.listen(self._name):
            log.warning("Single-instance server failed: %s", self._server.errorString())

    def _on_connection(self) -> None:
        socket = self._server.nextPendingConnection()
        if socket is None:
            return

        def read():
            if b"show" in bytes(socket.readAll()):
                self.showRequested.emit()
            socket.deleteLater()

        socket.readyRead.connect(read)


class Tray(QObject):
    def __init__(self, controller: Controller, window: MainWindow, quit_app):
        super().__init__()
        self._controller = controller
        self._window = window
        self.icon = QSystemTrayIcon(tray_icon(False))
        menu = QMenu()
        self._open = QAction("Open Call Transcriber", menu)
        self._open.triggered.connect(window.bring_to_front)
        self._toggle = QAction("Start", menu)
        self._toggle.triggered.connect(window.toggle_running)
        self._quit = QAction("Quit", menu)
        self._quit.triggered.connect(quit_app)
        menu.addAction(self._open)
        menu.addAction(self._toggle)
        menu.addSeparator()
        menu.addAction(self._quit)
        self._menu = menu
        self.icon.setContextMenu(menu)
        self.icon.activated.connect(self._activated)
        controller.statusChanged.connect(self.show_status, Qt.ConnectionType.QueuedConnection)
        window.hiddenToTray.connect(self._explain_hidden)
        self.show_status(controller.status())
        self._refresh = QTimer(self)
        self._refresh.timeout.connect(lambda: self.show_status(self._controller.status()))
        self._refresh.start(5_000)
        self.icon.show()

    def show_status(self, status) -> None:
        running = status.state != "stopped"
        self._toggle.setText("Stop" if running else "Start")
        self._toggle.setEnabled(status.state != "stopping")
        self.icon.setIcon(tray_icon(running))
        state = {"stopped": "Stopped", "starting": "Starting", "running": "Running", "stopping": "Stopping"}
        tip = f"{APP_NAME}: {state[status.state]}"
        if status.current:
            tip += f"\nNow: {now_text(status)}"
        if status.waiting:
            tip += f"\nWaiting: {waiting_text(status)}"
        self.icon.setToolTip(tip)

    def _activated(self, reason) -> None:
        if sys.platform != "darwin" and reason in (QSystemTrayIcon.ActivationReason.Trigger,
                                                   QSystemTrayIcon.ActivationReason.DoubleClick):
            self._window.bring_to_front()

    def _explain_hidden(self) -> None:
        self.icon.showMessage(
            APP_NAME,
            f"Still running. Use the icon in the {tray_place()} to open it, stop it or quit.",
            QSystemTrayIcon.MessageIcon.Information, 6000)


class _QuitWatcher(QObject):
    """Lets the window really close when the app is quitting (Cmd+Q, log out, shut down)."""

    def __init__(self, window: MainWindow):
        super().__init__()
        self._window = window

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Quit:
            self._window.allow_close()
        return False


def install_quit_on_signals(quit_app) -> QTimer:
    """Quit cleanly on SIGTERM / Ctrl+C (e.g. an admin script) instead of dying mid-file."""
    def handler(signum, frame):
        log.info("Received signal %s; quitting", signum)
        quit_app()

    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, handler)
    timer = QTimer()  # lets Python run signal handlers while Qt's event loop is busy
    timer.timeout.connect(lambda: None)
    timer.start(500)
    return timer


def run_gui(autostart_launch: bool = False) -> int:
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setWindowIcon(app_icon())

    instance = SingleInstance()
    if instance.tell_running_instance(b"autostart" if autostart_launch else b"show"):
        log.info("Already running; showing the existing window")
        return 0
    instance.listen()

    controller = Controller(app_data_dir(), bundled_models_dir())
    window = MainWindow(controller)
    instance.showRequested.connect(window.bring_to_front)

    watcher = _QuitWatcher(window)
    app.installEventFilter(watcher)

    def quit_app():
        window.allow_close()
        app.quit()

    app.aboutToQuit.connect(lambda: controller.shutdown(timeout=15))
    signal_timer = install_quit_on_signals(quit_app)  # noqa: F841 (kept alive by this frame)

    if QSystemTrayIcon.isSystemTrayAvailable():
        app.setQuitOnLastWindowClosed(False)
        tray = Tray(controller, window, quit_app)  # noqa: F841 (kept alive by this frame)
    else:
        log.warning("No system tray: closing the window will quit")
        window.allow_close()
        app.setQuitOnLastWindowClosed(True)

    if sys.platform == "darwin":
        # Clicking the Dock icon while the window is hidden brings it back.
        app.applicationStateChanged.connect(
            lambda state: window.bring_to_front()
            if state == Qt.ApplicationState.ApplicationActive and not window.isVisible() else None)

    resumed = controller.resume_if_needed()
    log.info("Launched (%s); %s", "at login" if autostart_launch else "by the user",
             "resumed running" if resumed else "stopped")
    if not autostart_launch:
        window.show()
    return app.exec()
