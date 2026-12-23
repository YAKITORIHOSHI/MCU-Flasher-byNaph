"""The Inspector pages: what the selected board and the parts wired to it are doing."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFormLayout, QGroupBox, QLabel, QPushButton, QVBoxLayout, QWidget

from gui import theme
from gui.panels import PartsPanel, SteadyLabel
from sim.parts.basic import BreadboardPart
from sim.parts.integrated import DCSupply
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
        if isinstance(parts[uid], DCSupply):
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

    ROWS = ("Status", "Power", "Sketch", "Speed", "Wired to")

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
        self._form = form
        layout.addWidget(self._box)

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


class NoBoard(QWidget):
    """Shown in the MCU tab until the circuit has a board, above the parts that are already placed."""

    add_board = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        theme.no_background(self)
        self._layout = layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 24, 0, 0)
        layout.setSpacing(12)
        layout.addStretch(2)
        self.message = QLabel(self)
        self.message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.message.setWordWrap(True)
        self.message.setProperty("simRole", "muted")
        layout.addWidget(self.message)
        self.button = QPushButton("Add a board", self)
        self.button.clicked.connect(self.add_board)
        layout.addWidget(self.button, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch(3)
        self.parts = PartsPanel()
        self.parts.hide()
        layout.addWidget(self.parts)

    def show_parts(self, groups) -> None:
        """Give the placed parts the room, or center the message when there are none."""
        self.parts.sync(groups)
        self.parts.setVisible(bool(groups))
        for index, stretch in ((0, 2), (3, 3)):
            self._layout.setStretch(index, 0 if groups else stretch)
        self._layout.setStretch(4, 1 if groups else 0)

    def set_project_open(self, opened) -> None:
        self.message.setText("This circuit has no board yet. Its sketch and serial monitor will appear here."
                             if opened else "No project open")
        self.button.setVisible(opened)
