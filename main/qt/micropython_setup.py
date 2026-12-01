"""Optional ESP-IDF setup shared by Bootstrap and Settings."""
from __future__ import annotations

from collections import deque
import threading

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPlainTextEdit, QVBoxLayout

from main.qt.glass import GlassDialog
from main.qt.icons import ActionButton
from main.qt.responsive import fit_dialog
from src.modules.micropython_tools import (
    IDF_VERSION, MICROPYTHON_VERSION, bootstrap_offer_pending, install_idf, remember_bootstrap_offer,
)

SETUP_DESCRIPTION = "Build MicroPython firmware for ESP32 and ESP32-S3. Sketches can upload to boards already running MicroPython."


class MicroPythonSetupDialog(GlassDialog):
    _completed = Signal(bool, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("MicroPython setup" if parent else "MCU Flasher Bootstrap")
        self.setModal(True)
        fit_dialog(self, (534, 234), (320, 194))
        self._worker = None
        self._cancel = threading.Event()
        self._messages = deque(maxlen=350)
        self._message_lock = threading.Lock()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)
        title = QLabel("Optional ESP-IDF installation", self)
        title.setProperty("role", "title")
        layout.addWidget(title)
        description = QLabel(SETUP_DESCRIPTION, self)
        description.setWordWrap(True)
        layout.addWidget(description)
        self._status = QLabel(f"Download ESP-IDF {IDF_VERSION} and MicroPython {MICROPYTHON_VERSION}.", self)
        self._status.setWordWrap(True)
        layout.addWidget(self._status)
        self._log = QPlainTextEdit(self)
        self._log.setReadOnly(True)
        self._log.setAccessibleName("ESP-IDF installation log")
        self._log.setMaximumBlockCount(350)
        self._log.setMinimumHeight(80)
        self._log.hide()
        layout.addWidget(self._log, 1)
        row = QHBoxLayout()
        row.addStretch()
        self._defer = ActionButton("Not now" if parent is None else "Close", self)
        self._defer.clicked.connect(self.reject)
        row.addWidget(self._defer)
        self._install = ActionButton("Install ESP-IDF", self)
        self._install.setProperty("role", "primary")
        self._install.clicked.connect(self.start_install)
        row.addWidget(self._install)
        for button in (self._defer, self._install):
            button.setAutoDefault(False)
        self._defer.setFocus(Qt.FocusReason.OtherFocusReason)
        layout.addLayout(row)

        self._timer = QTimer(self)
        self._timer.setInterval(80)
        self._timer.timeout.connect(self._flush)
        self._completed.connect(self._finish, Qt.ConnectionType.QueuedConnection)

    def start_install(self):
        if self._worker is not None:
            return
        self._cancel.clear()
        self._status.setText("Preparing MicroPython and ESP-IDF…")
        self._install.setEnabled(False)
        self._defer.setEnabled(True)
        self._defer.setText("Cancel")
        self._log.clear()
        self._log.show()
        fit_dialog(self, (645, 434), (320, 246))
        self._timer.start()

        def report(line):
            with self._message_lock:
                self._messages.append(line[:8192])

        def work():
            try:
                install_idf(report=report, cancelled=self._cancel.is_set)
            except InterruptedError:
                self._completed.emit(False, "Installation cancelled. You can retry from Settings.")
            except Exception as error:
                self._completed.emit(False, f"Installation failed. {error}")
            else:
                self._completed.emit(True, "")

        self._worker = threading.Thread(target=work, name="MCU_ESP_IDF_Setup", daemon=True)
        try:
            self._worker.start()
        except RuntimeError as error:
            self._finish(False, str(error))

    def _flush(self):
        with self._message_lock:
            lines = tuple(self._messages)
            self._messages.clear()
        if lines:
            self._log.appendPlainText("\n".join(lines))

    def _finish(self, success, message):
        self._worker = None
        self._timer.stop()
        self._flush()
        if success:
            self.accept()
            return
        self._status.setText(message.splitlines()[0])
        if message:
            self._log.appendPlainText(message)
        self._defer.setText("Close")
        self._defer.setEnabled(True)
        self._install.setText("Retry")
        self._install.setEnabled(True)

    def reject(self):
        if self._worker is not None:
            self._cancel.set()
            self._defer.setEnabled(False)
            self._status.setText("Stopping ESP-IDF setup…")
            return
        super().reject()

    def closeEvent(self, event):
        if self._worker is not None:
            event.ignore()
            self.reject()
        else:
            super().closeEvent(event)


def offer_during_bootstrap():
    if not bootstrap_offer_pending():
        return
    dialog = MicroPythonSetupDialog()
    dialog.exec()
    dialog.deleteLater()
    try:
        remember_bootstrap_offer()
    except OSError as error:
        print(f"Could not remember the MicroPython setup preference. {error}", flush=True)
