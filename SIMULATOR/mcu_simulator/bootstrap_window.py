"""The setup window: a circuit board with the simulator's own chip.

One trace runs from each pin of the chip to one step of setup. It fills with copper while its step
goes on, and the chip lights up as the steps finish. The steps are in ``bootstrap.py`` and run on a
thread of their own. Then this window closes and ``main.py`` starts. A failure stays on screen until
the window is closed.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import threading
from functools import partial
from pathlib import Path

import PySide6
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

import bootstrap
from gui import theme
from main.qt import taskbar
from main.qt.frameless import move_window, remove_frame, round_corners
from main.qt.theme import register_fonts
from sim import host

STEPS = ("Python packages", *(name for name, _step in bootstrap.STEPS))
ESP32_OFFER = ("Arduino sketches for the ESP32 boards need Espressif's compiler. It is about 1 GB to download and uses about 3.3 GB of disk space. "
               "All other boards, and MicroPython on the ESP32 boards, work without it.")

# The colors of the simulator's icon: solder mask, copper and its lamps. "tag" is copper that small text can use.
DARK = dict(mask="#1d2533", trace="#3a4660", copper="#e3b04b", signal="#57d3e6", bad="#ff7a6b", silk="#eef2f8", muted="#9aa7bd", tag="#e3b04b")
LIGHT = dict(mask="#f3f5f8", trace="#cbd3df", copper="#c48a17", signal="#0c8fa3", bad="#c0362c", silk="#1d2533", muted="#566277", tag="#875b06")
CHIP, PINS = 192, (75.5, 93, 111, 128, 146.5, 164, 182)  # The size here, and the right pins' heights in the 256 px icon.
PAD_X, ROW = 344, 42


def style_sheet(colors: dict[str, str]) -> str:
    return """
        QLabel {{ color: {silk}; font-size: 13px; }}
        QLabel#title {{ font-size: 24px; font-weight: 600; }}
        QLabel#beta {{ color: {tag}; font-size: 12px; font-weight: 700; }}
        QLabel#summary, QLabel[state="waiting"], QLabel#detail {{ color: {muted}; }}
        QLabel#name {{ font-size: 14px; font-weight: 600; }}
        QLabel#name[state="waiting"] {{ font-weight: 500; }}
        QLabel#detail[state="failed"] {{ color: {bad}; }}
        QPlainTextEdit {{ background: transparent; color: {muted}; border: none; border-top: 1px solid {trace}; padding-top: 8px;
                          font-family: 'Cascadia Mono', 'Consolas', 'Ubuntu Mono', monospace; font-size: 12px; }}
        QPushButton {{ outline: none; background: transparent; color: {silk}; border: 1px solid {muted}; border-radius: 3px;
                       padding: 8px 16px; font-size: 13px; font-weight: 600; }}
        QPushButton:hover, QPushButton:focus {{ border-color: {copper}; }}
        QPushButton:pressed {{ background: {trace}; }}
        QPushButton#primary {{ background: #e3b04b; color: #1d2533; border-color: #e3b04b; }}
        QPushButton#primary:hover {{ background: #efc268; }}
        QPushButton#primary:focus {{ border-color: {silk}; }}
        QPushButton#quiet {{ border-color: transparent; color: {muted}; padding-left: 0; padding-right: 8px; }}
        QPushButton#quiet:hover, QPushButton#quiet:focus {{ color: {silk}; text-decoration: underline; }}
    """.format(**colors)


class Board(QWidget):
    """The chip, the traces and one row of text for each step."""

    def __init__(self, colors: dict[str, str]):
        super().__init__()
        self._colors = {name: QColor(value) for name, value in colors.items()}
        self._chip = QPixmap(str(bootstrap.ROOT / "src/assets/simulator_icon.png"))
        steps = bootstrap.UPDATE_STEP, *STEPS
        self.states = dict.fromkeys(steps, "waiting")
        self.active = ""
        self._percent: int | None = None
        self._phase = 0.0
        self._labels = {}
        rows = QVBoxLayout(self)
        rows.setContentsMargins(PAD_X + 24, 0, 0, 0)
        rows.setSpacing(0)
        for step in steps:
            row = QHBoxLayout()
            name, detail = QLabel(step), QLabel()
            name.setObjectName("name")
            detail.setObjectName("detail")
            name.setFixedWidth(144)
            row.addWidget(name)
            row.addWidget(detail, 1)
            rows.addLayout(row)
            self._labels[step] = name, detail
            self.set_state(step, "waiting")
        self.setFixedHeight(ROW * len(steps))
        self._clock = QTimer(self)
        self._clock.setInterval(33)
        self._clock.timeout.connect(self._flow)

    def set_state(self, step: str, state: str, detail: str = "", percent: int | None = None) -> None:
        self.states[step] = state
        if state == "active":
            self.active, self._percent = step, percent
        elif step == self.active:
            self.active = ""
        name, label = self._labels[step]
        for part in (name, label):
            if part.property("state") != state:
                part.setProperty("state", state)
                part.style().unpolish(part)
                part.style().polish(part)
        label.setText(label.fontMetrics().elidedText(detail, Qt.TextElideMode.ElideRight, max(label.width(), 240)))
        label.setToolTip(detail if label.text() != detail else "")
        if hasattr(self, "_clock"):
            # Current flows along the trace only while there is no percentage to show.
            self._clock.start() if self.active and self._percent is None else self._clock.stop()
        self.update()

    def _flow(self) -> None:
        self._phase += 1.2
        self.update()

    def _trace(self, index: int) -> QPainterPath:
        """From the step's pad to the chip's pin: straight, 45 degrees, straight."""
        chip_top = (self.height() - CHIP) / 2
        pad = ROW * (index + .5)
        path = QPainterPath(QPointF(PAD_X, pad))
        if index in (0, len(STEPS)):
            # The first and the last trace connect to the rightmost pin along the top and the bottom of the chip.
            pin_x, pin_y, turn = 182 * CHIP / 256, *((227, -32) if index else (29, 32))
            path.lineTo(pin_x + 32, pad)
            path.lineTo(pin_x, pad + turn)
            path.lineTo(pin_x, chip_top + pin_y * CHIP / 256)
            return path
        index -= 1
        pin = chip_top + PINS[index] * CHIP / 256
        bend = CHIP + 16
        path.lineTo(bend + abs(pin - pad), pad)
        path.lineTo(bend, pin)
        path.lineTo(CHIP * 228 / 256, pin)
        return path

    def paintEvent(self, event) -> None:
        colors, painter = self._colors, QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        chip = QRectF(0, (self.height() - CHIP) / 2, CHIP, CHIP)
        painter.drawPixmap(chip, self._chip, QRectF(self._chip.rect()))
        dark = QColor(DARK["mask"])
        dark.setAlphaF(.62 * list(self.states.values()).count("waiting") / len(self.states))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(dark)
        painter.drawRoundedRect(chip, CHIP * .24, CHIP * .24)

        width = 3.0
        for index, (step, state) in enumerate(self.states.items()):
            path, lit = self._trace(index), colors["copper"]
            pen = QPen(colors["trace"], width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            if state in ("done", "failed"):
                lit = colors["copper" if state == "done" else "bad"]
                pen.setColor(lit)
            painter.setPen(pen)
            painter.drawPath(path)
            if state == "active":
                lit, length = colors["signal"], path.length() / width
                pen.setCapStyle(Qt.PenCapStyle.FlatCap)
                if self._percent is None:
                    pen.setDashPattern([6, 8])
                    pen.setDashOffset(-self._phase % 14)
                else:
                    pen.setDashPattern([max(.01, length * self._percent / 100), length * 2])
                pen.setColor(lit)
                painter.setPen(pen)
                painter.drawPath(path)
            # The pad: a ring while its step waits or was left out, filled once it is connected.
            painter.setPen(QPen(lit if state in ("active", "done", "failed") else colors["muted"], width))
            painter.setBrush(lit if state in ("done", "failed") else colors["mask"])
            painter.drawEllipse(path.pointAtPercent(0), 6.5, 6.5)


class SetupWindow(QWidget):
    call = Signal(object)  # Work for this thread, from the thread that runs the steps.

    def __init__(self):
        super().__init__()
        self.running, self.succeeded, self._answer = True, False, None
        self.restarting = False
        colors = LIGHT if theme.saved_theme() == "light" else DARK
        self._mask = QColor(colors["mask"])
        remove_frame(self)
        self.setStyleSheet(style_sheet(colors))
        self.setWindowTitle("MCU Simulator BETA — Setup")

        title, beta, self.summary = QLabel("MCU Simulator"), QLabel("BETA"), QLabel("Checking what is installed")
        title.setObjectName("title")
        beta.setObjectName("beta")
        self.summary.setObjectName("summary")
        self.board = Board(colors)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.notice.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.notice.setFixedHeight(56)  # Its place is always there, so the board never moves.
        self.log_view = QPlainTextEdit(readOnly=True, visible=False)
        self.log_view.setFixedHeight(190)
        self.log_view.document().setMaximumBlockCount(2000)
        self.log_button = QPushButton("Show log")
        self.log_button.setObjectName("quiet")
        self.stop_button, self.install_button = QPushButton("Cancel setup"), QPushButton("Install ESP32 compiler")
        self.install_button.setObjectName("primary")
        self.install_button.hide()
        self.log_button.clicked.connect(self._toggle_log)
        self.stop_button.clicked.connect(self._stop)
        self.install_button.clicked.connect(self._install)

        heading = QHBoxLayout()
        heading.setSpacing(8)
        heading.addWidget(title)
        heading.addWidget(beta, 0, Qt.AlignmentFlag.AlignTop)
        heading.addStretch()
        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        buttons.addWidget(self.log_button)
        buttons.addStretch()
        buttons.addWidget(self.stop_button)
        buttons.addWidget(self.install_button)
        page = QVBoxLayout(self)
        page.setContentsMargins(32, 26, 32, 24)
        page.setSpacing(0)
        page.setSizeConstraint(QVBoxLayout.SizeConstraint.SetFixedSize)  # The window grows for the log and shrinks again.
        page.addLayout(heading)
        page.addSpacing(4)
        page.addWidget(self.summary)
        page.addSpacing(18)
        page.addWidget(self.board)
        page.addSpacing(10)
        page.addWidget(self.notice)
        page.addSpacing(8)
        page.addWidget(self.log_view)
        page.addLayout(buttons)
        self.board.setFixedWidth(776)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFocus()  # No button looks chosen until the keyboard goes there.
        self.call.connect(self._run)

    def _run(self, work) -> None:
        work()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        taskbar.window_shown(self)

    def hideEvent(self, event) -> None:
        taskbar.window_hidden(self, event)
        super().hideEvent(event)

    def paintEvent(self, event) -> None:
        QPainter(self).fillRect(self.rect(), self._mask)
        round_corners(self)

    def mousePressEvent(self, event) -> None:
        move_window(self, event)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.close()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event) -> None:
        if self.running:
            # Every step can start again later, so closing the window simply ends setup.
            bootstrap.Report.cancelled.set()
        if self.succeeded and host.WINDOWS:
            ctypes.windll.user32.AllowSetForegroundWindow(-1)  # The simulator opens in front, not behind another app.
        event.accept()
        QTimer.singleShot(0, QApplication.quit)

    def _toggle_log(self) -> None:
        self.log_view.setVisible(self.log_view.isHidden())
        self.log_button.setText("Show log" if self.log_view.isHidden() else "Hide log")

    # What setup says. bootstrap.py starts a finished step's line with the step's name.

    def show_log(self, text: str, tag: str) -> None:
        self.log_view.appendPlainText(text)
        step, _, detail = text.partition(": ")
        if step in self.board.states:
            detail = detail.split(". ")[0]
            self.board.set_state(step, "done" if tag == "ok" else "skipped", detail[:1].upper() + detail[1:])
        elif tag == "normal":
            self.summary.setText(text)

    def show_status(self, text: str) -> None:
        step = text.rstrip("…")
        if step in self.board.states:
            self.board.set_state(step, "active", "Checking")
        elif self.board.active:
            self.board.set_state(self.board.active, "active", text.rstrip("…"))

    def show_live(self, text: str, percent: int | None) -> None:
        if step := self.board.active:
            self.summary.setText("Installing an update…" if step == bootstrap.UPDATE_STEP else
                                 "Getting what is missing. Later starts take about a second.")
            self.board.set_state(step, "active", text.replace(f" the {step},", "").replace(f" {step},", ""), percent)

    def ask_esp32(self, answer) -> None:
        self._answer = answer
        self.summary.setText("One choice before the simulator opens")
        self.board.set_state(self.board.active, "active", "Install it?", 0)
        self.notice.setText(ESP32_OFFER)
        self.stop_button.setText("Not now")
        self.stop_button.setToolTip("Setup asks again at the next start.")
        self.install_button.show()
        self.install_button.setFocus()

    def _reply(self, install: bool) -> None:
        answer, self._answer = self._answer, None
        self.notice.clear()
        self.install_button.hide()
        self.stop_button.setToolTip("")
        self.stop_button.setText("Skip ESP32 compiler" if install else "Cancel setup")
        answer(install)

    def _install(self) -> None:
        self._reply(True)

    def _stop(self) -> None:
        if self._answer is not None:
            self._reply(False)
        elif self.running and self.board.active == "ESP32 compiler":
            bootstrap.Report.cancelled.set()  # Only this step ends. The simulator opens without it.
            self.stop_button.setText("Cancel setup")
        else:
            self.close()

    def finish(self, error: Exception | None, *, restarting: bool = False) -> None:
        self.running = False
        if error is None:
            self.succeeded = True
            self.restarting = restarting
            self.stop_button.hide()
            self.summary.setText("Update installed. Restarting setup…" if restarting else "Ready. Opening the simulator…")
            QTimer.singleShot(450, self.close)
            return
        self.show_log(f"{error}\nThe full log is in {bootstrap.LOG}", "fail")
        if self.board.active:
            self.board.set_state(self.board.active, "failed", "Could not finish")
        self.summary.setText("Setup stopped before the simulator could open")
        self.notice.setText(str(error))
        self.stop_button.setText("Close")
        self.raise_()
        self.activateWindow()


class WindowReport(bootstrap.Report):
    """Sends what setup says to the window's thread."""

    def __init__(self, window: SetupWindow):
        super().__init__()
        self._window = window
        self._last = None

    def _tell(self, method, *values) -> None:
        self._window.call.emit(partial(method, *values))

    def show(self, text, tag):
        self._tell(self._window.show_log, text, tag)

    def status(self, text):
        self._tell(self._window.show_status, text)

    def live(self, action, item, detail="", percent=None):
        shown = f"{action} {item}".rstrip() + (f", {detail}" if detail else ""), percent
        if shown != self._last:
            self._last = shown
            self._tell(self._window.show_live, *shown)

    def offer_esp32(self):
        answered, choice = threading.Event(), []

        def answer(install: bool) -> None:
            choice.append(install)
            answered.set()

        self._tell(self._window.ask_esp32, answer)
        while not answered.wait(.2):
            if self.cancelled.is_set():
                return False
        return choice[0]


def _work(window: SetupWindow, sketch: str, resumed: bool, update_done: threading.Event) -> None:
    report, error = WindowReport(window), None
    restarting = False
    try:
        try:
            report.log(f"{bootstrap.admit()} on AMD64, Python {sys.version.split()[0]}", "dim")
            report.log(f"Qt is in {os.environ.get(bootstrap.SITE_VARIABLE) or sys.prefix}", "dim")
            report.log(f"{STEPS[0]}: Qt {PySide6.__version__}", "ok")
            restarting = bootstrap.update_application(report, resumed=resumed)
        finally:
            update_done.set()
        if report.cancelled.is_set():
            return
        if not restarting:
            bootstrap.restore_programs(report)
            bootstrap.prepare_tools(report, sketch=sketch)
    except bootstrap.Cancelled:
        return  # The window is already closing.
    except Exception as problem:
        report.write(f"Setup failed: {type(problem).__name__}: {problem}")
        error = problem
    window.call.emit(partial(window.finish, error, restarting=restarting))


def run(arguments: list[str], *, resumed: bool = False) -> int:
    app = theme.application(["MCU Simulator"])
    app.setStyle("Fusion")
    register_fonts()
    font = QFont("Montserrat")
    font.setStyleHint(QFont.StyleHint.SansSerif)
    app.setFont(font)
    window = SetupWindow()
    window.show()
    update_done = threading.Event()
    worker = threading.Thread(target=_work, args=(window, arguments[0] if arguments else "", resumed, update_done),
                              name="SimulatorSetup", daemon=True)
    worker.start()
    app.exec()
    update_done.wait()  # Once files are being replaced, closing the window must let the update finish safely.
    worker.join(5)  # A closed window stops the download that is running.
    if not window.succeeded:
        return 0 if window.running else 1
    if window.restarting:
        try:
            return bootstrap.restart_after_update(arguments)
        except bootstrap.SetupError as error:
            bootstrap.Report().write(f"Restart failed: {error.__cause__}")
            QMessageBox.critical(None, window.windowTitle(), str(error))
            return 1
    command = [sys.executable, "-B", "-X", "utf8", str(Path(bootstrap.HERE, "main.py")), *arguments]
    if host.WINDOWS:
        subprocess.Popen(command)
        return 0
    os.execv(sys.executable, command)
