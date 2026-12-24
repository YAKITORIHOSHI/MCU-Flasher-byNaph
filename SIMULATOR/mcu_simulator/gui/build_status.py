"""What the last build of each board came to: the card on the map, and the notice when a build failed."""

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import QDialog, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from gui import theme
from main.core.ansi_sgr import readable_on
from main.qt.circular_spinner import CircularSpinner
from main.qt.combo_popup import PopupBackdrop, prepare_popup
from main.qt.frameless import move_window

# What the card says for each state of a build, and the colour that says it.
STATES = {
    "": ("Not compiled", theme.muted_color),
    "queued": ("Waiting to compile", theme.busy_color),
    "building": ("Compiling", theme.busy_color),
    "done": ("Compilation Successful", theme.ok_color),
    "failed": ("Compilation Error", theme.danger_color),
    "stopped": ("Compilation stopped", theme.muted_color),
}


def _ink(color: str) -> str:
    return readable_on(color, theme.map_color().name(), 5.5)  # the glass is a little lighter or darker than the map


class _Glass:
    """The frosted sheet of the app's menus, behind everything else in a widget."""

    def _lay_glass(self):
        self._sheet = PopupBackdrop(self)

    def _refresh_glass(self):
        self._sheet.mode = theme.Theme.active_theme
        self._sheet.setGeometry(self.rect())
        self._sheet.lower()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._refresh_glass()


class _Row(QPushButton):
    """One board: its name, and how its last build went. A click opens its Build Console."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("sim-build-row")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # the canvas keeps its keys
        self.setToolTip("Open this board's Build Console")
        line = QHBoxLayout(self)
        line.setContentsMargins(8, 2, 8, 2)
        line.setSpacing(6)
        self.name, bar, self.state = QLabel(), QLabel("|"), QLabel()
        self.spinner = CircularSpinner(self, size=13, color=theme.busy_color(), line_width=2)
        self.spinner.hide()
        for label in (self.name, bar, self.state):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            line.addWidget(label)
        line.addWidget(self.spinner)
        line.addStretch(1)
        self.bar = bar

    def show_state(self, name: str, state: str) -> None:
        text, color = STATES[state]
        self.name.setText(name)
        self.state.setText(text)
        self.setAccessibleName(f"{name}: {text}")
        for label, ink in ((self.name, theme.ink()), (self.bar, theme.muted_color()), (self.state, color())):
            label.setStyleSheet(f"background: transparent; color: {_ink(ink)};"
                                + (" font-weight: 600;" if label is self.state else ""))
        self.spinner.set_color(_ink(theme.busy_color()))
        if self.spinner.is_busy() != (state == "building"):
            self.spinner.set_busy(state == "building")
        self.setMinimumSize(self.layout().sizeHint())


class BuildCard(_Glass, QWidget):
    """Floats in the lower left corner of the map, or of the schematic, and lists every board of the circuit."""

    opened = Signal(str)

    def __init__(self, parent, area):
        super().__init__(parent)
        self.setObjectName("sim-build-card")
        self.setAccessibleName("Builds of all boards")
        self._lay_glass()
        self._rows, self._shown = {}, None
        self._list = QVBoxLayout(self)
        self._list.setContentsMargins(6, 6, 6, 6)
        self._list.setSpacing(1)
        self._area = None
        self.hide()
        self.lie_on(area)

    def lie_on(self, area: QWidget) -> None:
        """Take the corner of another drawing area."""
        if self._area is not None:
            self._area.removeEventFilter(self)
        self._area = area
        area.installEventFilter(self)
        self._place()

    def show_builds(self, builds: list[tuple[str, str, str]]) -> None:
        """``builds`` holds the id, the name and the state of each board."""
        if (shown := (builds, theme.Theme.active_theme)) == self._shown:
            return
        self._shown = shown
        for uid in self._rows.keys() - {uid for uid, _, _ in builds}:
            self._rows.pop(uid).deleteLater()
        for index, (uid, name, state) in enumerate(builds):
            if (row := self._rows.get(uid)) is None:
                row = self._rows[uid] = _Row(self)
                row.clicked.connect(lambda _on=False, uid=uid: self.opened.emit(uid))
            self._list.insertWidget(index, row)
            row.show_state(name, state)
            row.show()
        self.setVisible(bool(builds))
        self._place()

    def _place(self) -> None:
        self._list.activate()
        self.resize(self._list.sizeHint())
        corner = self._area.mapTo(self.parentWidget(), self._area.rect().bottomLeft())
        self.move(corner.x() + 6, corner.y() - self.height() - 6)
        self._refresh_glass()
        self.raise_()

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.Resize:
            self._place()
        return False


class BuildNotice(_Glass, QDialog):
    """A small window without a title bar that names the boards whose sketch did not compile."""

    opened = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Compilation Error")
        prepare_popup(self)
        self._lay_glass()
        page = QVBoxLayout(self)
        page.setContentsMargins(20, 16, 20, 16)
        page.setSpacing(12)
        self._title = QLabel("Compilation Error")
        page.addWidget(self._title)
        self._boards = QGridLayout()
        self._boards.setHorizontalSpacing(18)
        self._boards.setVerticalSpacing(8)
        page.addLayout(self._boards)
        close = QPushButton("Close")
        close.setAutoDefault(False)
        close.clicked.connect(self.hide)
        page.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)

    def show_failed(self, boards: list[tuple[str, str]]) -> None:
        """``boards`` holds the id and the name of each one."""
        while (item := self._boards.takeAt(0)) is not None:
            item.widget().hide()
            item.widget().deleteLater()
        self._title.setStyleSheet(f"background: transparent; font-size: 15px; font-weight: 700; "
                                  f"color: {_ink(theme.danger_color())};")
        for row, (uid, name) in enumerate(boards):
            text = QLabel(f"The sketch of {name} has compilation issues.")
            text.setStyleSheet(f"background: transparent; color: {theme.ink()};")
            check = QPushButton("Open Build Console")
            check.setAccessibleName(f"Open the Build Console of {name}")
            check.setDefault(row == 0)
            check.clicked.connect(lambda _on=False, uid=uid: (self.hide(), self.opened.emit(uid)))
            self._boards.addWidget(text, row, 0)
            self._boards.addWidget(check, row, 1)
        self.adjustSize()
        self._refresh_glass()
        area = self.parentWidget().window().frameGeometry()
        self.move(area.center() - self.rect().center())
        self.show()

    def mousePressEvent(self, event) -> None:
        move_window(self, event)
