"""The Simulator's icon in the top bar: one click tells what this is and who made it, five open the developer's tickets,
as in MCU Flasher."""

from html import escape

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QLabel, QMessageBox, QWidget

from gui import theme

GESTURE_MS = 800  # a pause this long ends a run of clicks


class BrandMark(QLabel):
    """The icon. ``clicked`` tells how many clicks a run had."""
    clicked = Signal(int)

    def __init__(self):
        super().__init__()
        self.setFixedSize(26, 26)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setToolTip("About MCU Simulator")
        self.setAccessibleName("About MCU Simulator")
        self._count = 0
        self._pause = QTimer(self, singleShot=True, interval=GESTURE_MS)
        self._pause.timeout.connect(self._done)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self._count += 1
            self._pause.start()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.clicked.emit(1)
        else:
            super().keyPressEvent(event)

    def _done(self) -> None:
        count, self._count = self._count, 0
        self.clicked.emit(count)


def show_about(parent: QWidget, drawn_by: str = "") -> QMessageBox:
    """What the Simulator is, its developer, credits and disclaimer, and what draws its map."""
    box = QMessageBox(parent)
    box.setWindowTitle("About MCU Simulator")
    box.setIconPixmap(theme.sim_icon().pixmap(64, 64))
    box.setTextFormat(Qt.TextFormat.RichText)
    box.setText("<p style='font-size:16px'><b>MCU Simulator</b> <span style='font-size:11px'>BETA</span></p>"
                "<p>Build a circuit around Arduino, ESP32 and other boards, and run your real sketches on it "
                "without any hardware. Part of MCU Flasher.</p>")
    box.setInformativeText(
        "<p><b>Developer</b><br>Naphtali Williams F. Go</p>"
        "<p><b>Credits</b><br>Built with Arduino CLI, Espressif's QEMU, Wokwi Elements, Qt for Python (PySide6) and "
        "the Monaco editor. Board packages, libraries and the AI assistants you choose come from, and belong to, "
        "their own makers.</p>"
        "<p><b>Disclaimer</b><br>MCU Simulator is free software under the MIT License and comes with no warranty. "
        "It is a model: a circuit that works here can still fail, overheat or be unsafe in the real world. Check "
        "voltages, currents and datasheets before you build it. You are responsible for your code, your hardware, and "
        "for using each tool under its owner's terms.</p>"
        + (f"<p><b>Graphics</b><br>{escape(drawn_by)}</p>" if drawn_by else "") +
        "<p>&copy; 2026 Naphtali Williams F. Go</p>")
    box.setStandardButtons(QMessageBox.StandardButton.Close)
    box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    box.open()
    return box


def show_tickets(parent: QWidget, dialog=None):
    """The developer's private ticket window, or the one that is open already."""
    try:
        if dialog is None:
            from main.qt.owner_ticket_dialog import OwnerTicketDialog
            dialog = OwnerTicketDialog(parent=parent)
        dialog.showNormal() if dialog.isMinimized() else dialog.show()
        dialog.raise_()
        dialog.activateWindow()
    except Exception as exc:  # a damaged part of MCU Flasher must not take the circuit down
        QMessageBox.warning(parent, "Developer access unavailable",
                            f"The Developer Access window could not be opened.\n\n{exc}")
        return None
    return dialog
