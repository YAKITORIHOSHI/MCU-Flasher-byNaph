"""The Inspector pages: what the selected board and the parts wired to it are doing."""

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QComboBox, QDoubleSpinBox, QFormLayout, QGroupBox, QLabel, QPushButton, QVBoxLayout, QWidget

from gui import theme
from gui.pc_camera import TEST
from gui.panels import SteadyLabel, number_field
from gui.schematic import MOST_BOARD_MA
from main.qt.combo_popup import install_combo_popup
from sim.parts.basic import BreadboardPart
from sim.pinhub import MCU, native_pin

SIGNAL, SUPPLY, GROUND = range(3)


def boards_by_part(hub, parts, wired) -> dict:
    """Name the boards that each part belongs to, the one that drives it first.

    ``wired`` lists what the wires join to each board. A part also belongs to the board whose pin it reaches
    through a breadboard, resistors or other parts. A shared supply or ground only counts when nothing else does.
    """
    pins, rails = {}, set()
    for key in hub.mcu:
        pin = native_pin(key)
        tier = GROUND if pin == "GND" else SUPPLY if pin in ("5V", "3V3", "VIN") else SIGNAL
        net = hub.term_net.get((MCU, key))
        pins.setdefault(net, set()).add((tier, key[0] if isinstance(key, tuple) else MCU))
        if tier != SIGNAL:
            rails.add(net)
    nets_of = {uid: {hub.term_net[uid, name] for name in part.terminals() if (uid, name) in hub.term_net}
               for uid, part in parts.items()}
    joined = {}
    for uid, nets in nets_of.items():
        if parts[uid].GIVES:
            rails |= nets
        elif not isinstance(parts[uid], BreadboardPart):
            for net in nets:
                joined.setdefault(net, []).append(uid)

    def reach(uid, resistors_only):
        """Boards by tier on every net that the part's own nets lead to."""
        nets = list(nets_of[uid])
        seen, passed, found = set(nets), {uid}, (set(), set(), set())
        for net in nets:
            for tier, board in pins.get(net, ()):
                found[tier].add(board)
            if net in rails:
                continue  # everything shares the supplies, so they lead nowhere
            for other in joined.get(net, ()):
                if other not in passed and (not resistors_only or parts[other].KIND == "resistor"):
                    passed.add(other)
                    nets += nets_of[other] - seen
                    seen |= nets_of[other]
        return found

    result = {}
    for uid, part in parts.items():
        direct = {board for board, others in wired.items() if uid in others}
        near = reach(uid, True)
        if isinstance(part, BreadboardPart):
            boards = [direct.union(*near)]
        else:
            boards = [near[SIGNAL], direct]
            if not near[SIGNAL] and not direct:
                boards = [reach(uid, False)[SIGNAL] or near[SUPPLY] or near[GROUND]]
        result[uid] = tuple(dict.fromkeys(board for group in boards for board in wired if board in group))
    return result


class BoardPanel(QWidget):
    """What the selected board is doing right now."""

    own_changed = Signal(float)  # what somebody sets for the board's own current, in mA
    ROWS = ("Status", "Power", "Receives", "Delivers", "Sketch", "Speed", "Wired to", "WiFi", "Bluetooth")

    def __init__(self, parent=None):
        super().__init__(parent)
        theme.no_background(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 4)
        self._box = QGroupBox(self)
        form = QFormLayout(self._box)
        form.setContentsMargins(12, 14, 12, 12)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(9)
        self.values = {}
        for name in self.ROWS:
            value = self.values[name] = SteadyLabel(parent=self._box)
            value.setTextFormat(Qt.TextFormat.PlainText)
            label = QLabel(name, self._box)
            label.setProperty("simRole", "muted")
            form.addRow(label, value)
        self.own = number_field(QDoubleSpinBox)
        self.own.setParent(self._box)
        self.own.setRange(0, MOST_BOARD_MA)
        self.own.setDecimals(1)
        self.own.setSuffix(" mA")
        self.own.setToolTip("What the board takes for itself, without what its pins hand on. The first value is a typical one.")
        self.own.setKeyboardTracking(False)
        self.own.valueChanged.connect(self.own_changed)
        label = QLabel("Own current", self._box)
        label.setProperty("simRole", "muted")
        form.insertRow(self.ROWS.index("Receives"), label, self.own)
        self._form = form
        self.camera = QWidget(self._box)
        theme.no_background(self.camera)
        column = QVBoxLayout(self.camera)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        self.camera_choice = QComboBox(self.camera)
        self.camera_choice.setToolTip("Which camera of this computer the boards see. It is on only while a sketch uses it.")
        self.camera_choice.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.camera_choice.setMinimumContentsLength(12)
        self.camera_choice.activated.connect(lambda: self._eye.choose(self.camera_choice.currentData()))
        install_combo_popup(self.camera_choice)
        self.camera_state = SteadyLabel(parent=self.camera)
        self.camera_state.setTextFormat(Qt.TextFormat.PlainText)
        self.camera_state.hide()
        self.camera_picture = QLabel(self.camera)
        self.camera_picture.setAccessibleName("What the sketch got from the camera")
        for widget in (self.camera_choice, self.camera_state, self.camera_picture):
            column.addWidget(widget)
        label = QLabel("Camera", self._box)
        label.setProperty("simRole", "muted")
        form.addRow(label, self.camera)
        form.setRowVisible(self.camera, False)
        self._eye = self._picture = None
        self.page = QPushButton("Open the board's web page", self._box)
        self.page.setProperty("look", "quiet")
        self.page.setToolTip("Open what its web server shows in your browser")
        form.addRow(self.page)
        form.setRowVisible(self.page, False)
        self._keys, self._board = None, None
        layout.addWidget(self._box)

    def show_keys(self, board, fields) -> None:
        """Have the fields for the keys that press this board's buttons, which ``fields`` makes."""
        if board is not self._board:
            if self._keys is not None:
                self._form.removeRow(self._keys)
            self._board, self._keys = board, fields(board.uid)
            if self._keys is not None:
                self._form.insertRow(self._form.getWidgetPosition(self.page)[0], self._keys)
        elif self._keys is not None:
            self._keys.refresh()

    def show_camera(self, eye, uid) -> None:
        """Which camera a camera board sees, and the last picture that its sketch got. ``eye`` is None for other boards."""
        if (eye is not None) != self._form.isRowVisible(self.camera):
            self._form.setRowVisible(self.camera, eye is not None)
        if eye is None:
            return
        if eye is not self._eye:
            self._eye = eye
            eye.changed.connect(self._list_cameras)
            self._list_cameras()
        if self.camera_state.text() != (text := "" if eye.choice == TEST else eye.reading()):
            self.camera_state.setText(text)
            self.camera_state.setVisible(bool(text))
        if (picture := eye.shown.get(uid)) is not self._picture:
            self._picture = picture
            shown = QPixmap()
            if picture is not None:
                ratio, side = self.devicePixelRatioF(), min(self.camera.width(), 240)
                shown = QPixmap.fromImage(picture.scaled(round(side * ratio), round(side * ratio), Qt.AspectRatioMode.KeepAspectRatio,
                                                         Qt.TransformationMode.SmoothTransformation))
                shown.setDevicePixelRatio(ratio)
            self.camera_picture.setPixmap(shown)
            self.camera_picture.setVisible(picture is not None)

    def _list_cameras(self) -> None:
        names, choice = [device.description() for device in self._eye.devices()], self._eye.choice
        rows = [("The usual camera" if names else "No camera found", ""), *((name, name) for name in names), ("Test picture", TEST)]
        if choice not in [data for _, data in rows]:
            rows.append((f"{choice} (not connected)", choice))
        if rows != [(self.camera_choice.itemText(row), self.camera_choice.itemData(row)) for row in range(self.camera_choice.count())]:
            with QSignalBlocker(self.camera_choice):
                self.camera_choice.clear()
                for name, data in rows:
                    self.camera_choice.addItem(name, data)
        with QSignalBlocker(self.camera_choice):
            self.camera_choice.setCurrentIndex(self.camera_choice.findData(choice))

    def refresh(self, title, values) -> None:
        fresh = self._box.title() != title or self.values["Status"].text() != values.get("Status", "")
        self._box.setTitle(title)
        for name, label in self.values.items():
            text = values.get(name, "")
            if label.text() != text:
                label.setText(text)
            if self._form.isRowVisible(label) != bool(text):
                self._form.setRowVisible(label, bool(text))
            if fresh:
                label.settle()
        if not self.own.hasFocus() and self.own.value() != values["own_ma"]:
            self.own.blockSignals(True)
            self.own.setValue(values["own_ma"])
            self.own.blockSignals(False)
        if self._form.isRowVisible(self.page) != bool(values.get("page")):
            self._form.setRowVisible(self.page, bool(values.get("page")))


class NoBoard(QWidget):
    """Shown in the MCU tab until the circuit has a board."""

    add_board = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        theme.no_background(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 24, 0, 0)
        layout.setSpacing(12)
        layout.addStretch(2)
        self.message = QLabel(self)
        self.message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.message.setWordWrap(True)
        self.message.setProperty("simRole", "muted")
        layout.addWidget(self.message)
        self.button = QPushButton("Add a board", self)
        self.button.setProperty("look", "key")
        self.button.clicked.connect(self.add_board)
        layout.addWidget(self.button, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch(3)

    def set_project_open(self, opened) -> None:
        self.message.setText("This circuit runs without a board. Add one to write a sketch, which then appears here with its serial monitor."
                             if opened else "No project open")
        self.button.setVisible(opened)
