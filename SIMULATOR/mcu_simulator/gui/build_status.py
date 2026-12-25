"""What the last build of each board came to: the card on the map, and the notice when a build failed."""

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import QDialog, QGridLayout, QLabel, QPushButton, QToolButton, QVBoxLayout, QWidget

from gui import theme
from main.core.ansi_sgr import readable_on
from main.qt.circular_spinner import CircularSpinner
from main.qt.combo_popup import PopupBackdrop, prepare_popup
from main.qt.frameless import move_window
from main.qt.icons import icon

# What the card says for each state of a build, and the colour that says it.
STATES = {
    "": ("Not compiled", theme.muted_color),
    "queued": ("Waiting to compile", theme.busy_color),
    "building": ("Compiling", theme.busy_color),
    "done": ("Compilation Successful", theme.ok_color),
    "failed": ("Compilation Error", theme.danger_color),
    "stopped": ("Compilation stopped", theme.muted_color),
    "upload": ("Uploading through the Uno", theme.busy_color),
    "refused": ("Upload failed", theme.danger_color),
    "blank": ("Empty chip", theme.muted_color),
    "programmed": ("Programmed", theme.ok_color),
}
BUSY = ("queued", "building", "upload")
TURNING = ("building", "upload")


def _ink(color: str) -> str:
    return readable_on(color, theme.map_color().name(), 5.5)  # the card is a little lighter than the map


class _Sheet:
    """The raised sheet of the app's menus, behind everything else in a widget."""

    def _lay_sheet(self):
        self._sheet = PopupBackdrop(self)

    def _refresh_sheet(self):
        self._sheet.mode = theme.Theme.active_theme
        self._sheet.setGeometry(self.rect())
        self._sheet.lower()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._refresh_sheet()


class BuildCard(_Sheet, QWidget):
    """Floats in the lower left corner of the map, or of the schematic, and lists every board of the circuit.

    It only shows. A person closes it with its x, and the next build brings it back."""

    def __init__(self, parent, area):
        super().__init__(parent)
        self.setObjectName("sim-build-card")
        self.setAccessibleName("Builds of all boards")
        self._lay_sheet()
        self._rows, self._shown, self._closed = {}, None, False
        page = QVBoxLayout(self)
        page.setContentsMargins(12, 4, 4, 10)
        page.setSpacing(0)
        self.close_button = QToolButton(self)
        self.close_button.setObjectName("sim-build-close")
        self.close_button.setFixedSize(20, 20)
        self.close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # the canvas keeps its keys
        self.close_button.setToolTip("Close until the next build")
        self.close_button.setAccessibleName("Close the list of builds")
        self.close_button.clicked.connect(self._close)
        page.addWidget(self.close_button, 0, Qt.AlignmentFlag.AlignRight)
        # A table without lines: one column for the boards and one for how their last builds went.
        self._table = QGridLayout()
        self._table.setContentsMargins(0, 0, 8, 0)
        self._table.setHorizontalSpacing(22)
        self._table.setVerticalSpacing(7)
        page.addLayout(self._table)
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
        before = {uid: state for uid, _, state in self._shown[0]} if self._shown else {}
        if any(state in BUSY and before.get(uid) not in BUSY for uid, _, state in builds):
            self._closed = False
        self._shown = shown
        for uid in self._rows.keys() - {uid for uid, _, _ in builds}:
            for widget in self._rows.pop(uid):
                widget.hide()
                widget.deleteLater()
        for index, (uid, name, state) in enumerate(builds):
            if (row := self._rows.get(uid)) is None:
                spinner = CircularSpinner(self, size=13, color=theme.busy_color(), line_width=2)
                room = spinner.sizePolicy()
                room.setRetainSizeWhenHidden(True)  # the columns stay where they are when a build starts or ends
                spinner.setSizePolicy(room)
                row = self._rows[uid] = QLabel(self), QLabel(self), spinner
            text, color = STATES[state]
            for column, widget in enumerate(row):
                self._table.addWidget(widget, index, column, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            label, result, spinner = row
            label.setText(name)
            result.setText(text)
            result.setAccessibleName(f"{name}: {text}")
            label.setStyleSheet(f"background: transparent; color: {_ink(theme.ink())};")
            result.setStyleSheet(f"background: transparent; color: {_ink(color())}; font-weight: 600;")
            label.show()
            result.show()
            spinner.set_color(_ink(theme.busy_color()))
            if spinner.is_busy() != (state in TURNING):
                spinner.set_busy(state in TURNING)
            spinner.setVisible(state in TURNING)
        ink = _ink(theme.muted_color())
        self.close_button.setIcon(icon("close", ink, size=12))
        self.setVisible(bool(builds) and not self._closed)
        self._place()

    def _close(self) -> None:
        self._closed = True
        self.hide()

    def _place(self) -> None:
        self.layout().activate()
        self.resize(self.layout().sizeHint())
        corner = self._area.mapTo(self.parentWidget(), self._area.rect().bottomLeft())
        self.move(corner.x() + 6, corner.y() - self.height() - 6)
        self._refresh_sheet()
        self.raise_()

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.Resize:
            self._place()
        return False


class BuildNotice(_Sheet, QDialog):
    """A small window without a title bar that names the boards whose sketch did not compile."""

    opened = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Compilation Error")
        prepare_popup(self)
        self._lay_sheet()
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
        self._refresh_sheet()
        area = self.parentWidget().window().frameGeometry()
        self.move(area.center() - self.rect().center())
        self.show()

    def mousePressEvent(self, event) -> None:
        move_window(self, event)
