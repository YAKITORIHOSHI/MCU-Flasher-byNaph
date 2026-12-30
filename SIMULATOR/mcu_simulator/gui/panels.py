"""Side panels: serial monitor, component controls, properties."""

from __future__ import annotations

import codecs
import re
from pathlib import Path

from PySide6.QtCore import QEvent, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout,
                               QFileDialog, QFrame, QGridLayout, QGroupBox, QHBoxLayout,
                               QLabel, QLineEdit, QListView, QPlainTextEdit, QProgressBar,
                               QPushButton, QScrollArea, QSlider, QSpinBox,
                               QVBoxLayout, QWidget)

from gui import theme
from gui.canvas_items import peak_reading, servo_readout, supply_reading
from gui.readouts import IDLE, READOUTS
from gui.wireless import PhoneCard, RouterCard
from main.core.constants import MONITOR_BAUD_RATES
from main.qt.combo_popup import install_combo_popup
from main.qt.icons import icon
from main.qt.window_frame import SheetDialog
from sim.parts.base import NOTE_LIMIT, TEXT_LIMIT, choice_text
from sim.parts.basic import BreadboardPart
from sim.parts.capacitors import CAPACITORS
from sim.parts.diodes import DiodePart
from sim.parts.analog import Regulator
from sim.parts.batteries import BATTERIES, LOW
from sim.parts.instruments import OscilloscopePart
from sim.parts.integrated import SUPPLIES
from sim.parts.meter import MultimeterPart, amount
from sim.parts.motors import MOTORS, RELAYS
from sim.parts.probes import GAS_SERIES
from sim.parts.segments import SEGMENTS
from sim.parts.transistors import TRANSISTORS, Lm317Part
from sim.parts.wireless import WIRELESS, WifiRouterPart
from sim.uart import rate_name


# ── Serial monitor ───────────────────────────────────────────────────────────
# What MicroPython's prompt sends to move the cursor of a terminal, when it takes back its own indent.
_TERMINAL = re.compile(r"\x1b\[[0-9;]*[A-Za-z]|\x08")


class SerialPanel(QWidget):
    """Serial monitor: output from the emulated UART plus a send line, at a baud rate that the person chooses."""

    send_requested = Signal(bytes)

    def __init__(self, parent=None, *, channel: str = "Serial"):
        super().__init__(parent)
        theme.no_background(self)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 10)
        lay.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(8)
        title = QLabel(channel)
        title.setProperty("simRole", "section")
        head.addWidget(title)
        head.addStretch(1)
        self.baud = QComboBox()
        for rate in MONITOR_BAUD_RATES:
            self.baud.addItem(f"{rate} baud", rate)
        self.baud.setCurrentIndex(MONITOR_BAUD_RATES.index(9600))
        self.baud.setAccessibleName("Baud rate")
        self.baud.setToolTip("The speed this monitor reads and sends at. It follows Serial.begin() until you choose one.")
        self.baud.activated.connect(self._choose_baud)
        head.addWidget(self.baud)
        self._keys = []  # what MicroPython's prompt needs beside text
        for name, code, tip in (("Stop", b"\x03", "Ctrl+C: stop main.py and go to the >>> prompt"),
                                ("Restart", b"\x04", "Ctrl+D: start main.py again from the >>> prompt")):
            key = QPushButton(name)
            key.setObjectName("btn-clear-console")
            key.setToolTip(tip)
            key.clicked.connect(lambda _on=False, code=code: self.send_requested.emit(code))
            key.hide()
            head.addWidget(key)
            self._keys.append(key)
        self._python = False
        clear = QPushButton("Clear")
        clear.setObjectName("btn-clear-console")
        clear.clicked.connect(self.clear)
        head.addWidget(clear)
        lay.addLayout(head)
        self._note = QLabel()
        self._note.setWordWrap(True)
        self._note.setProperty("simRole", "muted")
        self._note.hide()
        lay.addWidget(self._note)
        self._chosen = False  # whether the person picked the rate
        self._sketch_baud = None
        self._link_note = ""

        self.view = QPlainTextEdit()
        self.view.setObjectName("serial-console")
        self.view.setReadOnly(True)
        self.view.setMaximumBlockCount(4000)
        self.view.setFont(theme.mono_font(10))
        self.view.setPlaceholderText("Serial output from the sketch appears here…")
        lay.addWidget(self.view, 1)

        row = QHBoxLayout()
        row.setSpacing(6)
        self.eol = QComboBox()
        self.eol.addItem("No line ending", "")
        self.eol.addItem("Newline \\n", "\n")
        self.eol.addItem("Carriage return \\r", "\r")
        self.eol.addItem("Both \\r\\n", "\r\n")
        self.eol.setToolTip("Line ending appended to sent text")
        row.addWidget(self.eol)
        self.input = QLineEdit()
        self.input.setPlaceholderText("Send to the sketch…")
        self.input.returnPressed.connect(self._send)
        row.addWidget(self.input, 1)
        self.send_button = QPushButton("Send")
        self.send_button.setProperty("look", "key")
        self.send_button.setObjectName("btn-serial-send")
        self.send_button.clicked.connect(self._send)
        row.addWidget(self.send_button)
        lay.addLayout(row)
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self._last_cr = False

    def set_send_enabled(self, enabled: bool) -> None:
        for widget in (self.input, self.send_button, *self._keys):
            widget.setEnabled(enabled)

    def set_python(self, python: bool) -> None:
        """MicroPython has a >>> prompt here, where Enter is a carriage return and an empty line ends a block."""
        if python != self._python:
            self._python = python
            self.eol.setCurrentIndex(self.eol.findData("\r" if python else ""))
            self.input.setPlaceholderText("Python for the >>> prompt…" if python else "Send to the sketch…")
            for key in self._keys:
                key.setVisible(python)

    def _send(self) -> None:
        text = self.input.text()
        if not text and not self._python:
            return
        text += str(self.eol.currentData() or "")
        self.send_requested.emit(text.encode("utf-8", "replace"))
        self.input.clear()

    def append_bytes(self, data: bytes) -> None:
        text = self._decoder.decode(data)
        if self._python:
            text = _TERMINAL.sub("", text)
        if not text:
            return
        if self._last_cr and text.startswith("\n"):
            text = text[1:]
        self._last_cr = text.endswith("\r")
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        bar = self.view.verticalScrollBar()
        at_bottom = bar.value() >= bar.maximum() - 4
        cursor = self.view.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(text)
        if cursor.position() > 262144:
            head = QTextCursor(self.view.document())
            head.setPosition(cursor.position() - 262144, QTextCursor.MoveMode.KeepAnchor)
            head.removeSelectedText()
        if at_bottom:
            self.view.setTextCursor(cursor)
            self.view.ensureCursorVisible()

    def clear(self) -> None:
        self.view.clear()
        self._decoder.reset()
        self._last_cr = False

    @property
    def rate(self) -> int:
        return self.baud.currentData()

    def _choose_baud(self) -> None:
        self._chosen = True
        self._decoder.reset()
        self._show_note()

    def set_baud(self, baud: float | None) -> None:
        """The rate that the sketch uses now."""
        self._sketch_baud = rate_name(baud, MONITOR_BAUD_RATES) if baud else None
        if not self._chosen and self._sketch_baud in MONITOR_BAUD_RATES:
            self.baud.setCurrentIndex(MONITOR_BAUD_RATES.index(self._sketch_baud))
        self._show_note()

    def set_link_note(self, text: str) -> None:
        """What keeps the wired serial line to another board from working."""
        self._link_note = text
        self._show_note()

    def _show_note(self) -> None:
        wrong = self._sketch_baud and self._sketch_baud != self.rate
        text = "\n".join(filter(None, (
            f"The sketch uses {self._sketch_baud} baud, so text at {self.rate} is unreadable." if wrong else "",
            self._link_note)))
        self._note.setText(text)
        self._note.setVisible(bool(text))


class SteadyLabel(QLabel):
    """A wrapped label that keeps the room its longest text needed, so live values never push the layout around."""

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self.setWordWrap(True)
        self.setMinimumWidth(1)  # a long word never makes its panel wider than there is room

    def setText(self, text) -> None:
        if text != self.text():
            super().setText(text)
            self._hold(self.minimumHeight())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self._hold(0)

    def settle(self) -> None:
        """Give back the held room, for when the text now describes something else."""
        self._hold(0)

    def _hold(self, floor):
        if (height := max(floor, self.heightForWidth(self.width()))) != self.minimumHeight():
            self.setMinimumHeight(height)


SLIDERS = {"pot": ("percent", "{:.0f}%"), "ldr": ("lux", "Light {:.0f}%"), "photoresistor": ("lux", "Light {:.0f}%"),
           "flex": ("bend", "Bent {:.0f}°"), "force": ("force", "{:.1f} N"), "gas": ("ppm", "{:.0f} ppm"), "gas-mq214": ("ppm", "Methane {:.0f} ppm"),
           **{part.KIND: ("ppm", f"{part.GAS} {{:.0f}} {part.UNIT}") for part in GAS_SERIES},
           "phototransistor": ("lux", "Light {:.0f}%"), "photodiode": ("lux", "Light {:.0f}%"), "tilt": ("tilt", "Leans {:.0f}°"),
           "tmp36": ("celsius", "{:.1f} °C"), "soil": ("moisture", "Moisture {:.0f}%")}
METER_LEADS = {"V": "V and COM go to both sides of what you measure.",
               "A": "The current runs from 10A to COM, so put the meter in line with the part.",
               "W": "10A and COM go in line with the part, and V to its other side."}
CAPACITOR_CARE = "Check its voltage rating and which way round it is, then press Reset."
BEYOND_ESP = "Needs an Uno. The ESP32 emulator reads its pins every few milliseconds, too slowly for this part."
# A library that drives the bus by itself does not go through the ESP32 core, so nothing of it arrives.
ESP_BUS = {"I2C": "Nothing has arrived from the ESP32. Check its SDA and SCL pins, and that the sketch uses Wire.",
           "SPI": "Nothing has arrived from the ESP32. Check its SCK and MOSI pins, and that the library uses the SPI "
                  "class. Software SPI and TFT_eSPI do not reach this part."}


# ── Component controls ───────────────────────────────────────────────────────
class EmptyNote(QLabel):
    """Tells in the middle of a container why nothing is in it, and what puts something there."""

    def __init__(self, over, text):
        super().__init__(text, over)
        self.setProperty("simRole", "muted")
        self.setWordWrap(True)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        over.installEventFilter(self)
        self._fit()

    def _fit(self) -> None:
        self.setGeometry(self.parentWidget().rect().adjusted(24, 24, -24, -24))

    def eventFilter(self, _over, event) -> bool:
        if event.type() == QEvent.Type.Resize:
            self._fit()
        return False


class PartsPanel(QWidget):
    """Live controls for groups of components (buttons, sliders, sensor values), under an optional ``top`` widget."""

    interact = Signal(str, bool)              # part_id, pressed
    hold = Signal(str)                        # part_id of a button to keep down, or to let go
    prop_changed = Signal(str, str, object)   # part_id, prop name, value
    property_requested = Signal(str)          # open the full property dialog

    def __init__(self, parent=None, *, top=None):
        super().__init__(parent)
        theme.no_background(self)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        theme.no_background(self.scroll)
        self.scroll.viewport().setAutoFillBackground(False)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(self.scroll)

        self._holder = QWidget()
        holder_layout = QVBoxLayout(self._holder)
        holder_layout.setContentsMargins(10, 8, 10, 10)
        holder_layout.setSpacing(8)
        if top is not None:
            holder_layout.addWidget(top)
        self._lay = QVBoxLayout()
        self._lay.setSpacing(8)
        holder_layout.addLayout(self._lay)
        holder_layout.addStretch(1)
        self.groups: tuple = ()
        self._updaters: list = []
        self._made: dict = {}  # the part, its card and what brings the card up to date
        self.cards: dict = {}
        self._marked: tuple = ()
        self._editable = True
        self.board_title = str  # the window's name for a board
        self.keys_of = None  # makes the fields for the keys of a part's buttons and switches
        self.scroll.setWidget(self._holder)
        # QScrollArea::setWidget turns autoFillBackground on; keep the glass visible.
        theme.no_background(self._holder)

    def _take_all(self, kept) -> None:
        """Take everything out of the panel, and throw away what will not come back."""
        while self._lay.count():
            w = self._lay.takeAt(0).widget()
            if w is not None and w not in kept:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    @property
    def parts(self) -> list:
        """The parts that have a card, from top to bottom."""
        return [part for _, parts in self.groups for part in parts]

    def sync(self, groups) -> None:
        """Show ``(heading, parts)`` groups. A part that stays keeps its card, because an assistant adds one part after another
        and a card takes longer to make than most parts."""
        # Reopening a schematic can reuse the IDs with new component instances.
        groups = tuple((heading, tuple(parts)) for heading, parts in groups)
        if groups == self.groups:
            return
        self.groups = groups
        made = {part.id: made for part in self.parts if (made := self._made.get(part.id)) is not None and made[0] is part}
        self._take_all({card for _, card, _ in made.values()})
        self._made, self._updaters, self.cards = {}, [], {}
        for heading, parts in groups:
            if heading:
                label = QLabel(heading)
                label.setProperty("simRole", "section")
                self._lay.addWidget(label)
            for part in parts:
                everyone, self._updaters = self._updaters, []
                if part.id in made:
                    _, card, self._updaters = made[part.id]
                else:
                    card = self._make_card(part)
                    if self.keys_of is not None and (keys := self.keys_of(part.id)) is not None:
                        card.layout().addWidget(keys)
                        self._updaters.append(keys.refresh)
                    if "show_control" in part.props:
                        self._add_show_control(card, part)
                    if isinstance(part, BATTERIES):
                        self._add_charge(card, part)
                    if part.terminals() and not part.ONLY_JOINS and not isinstance(part, (MultimeterPart, OscilloscopePart, *WIRELESS)):
                        self._add_reading(card, part)
                self._made[part.id] = part, card, self._updaters
                self.cards[part.id] = card
                self._updaters = everyone + self._updaters
                self._lay.addWidget(card)
        marked, self._marked = self._marked, ()
        self.mark(marked)

    def mark(self, uids) -> None:
        """Outline the cards of the parts that are selected on the circuit."""
        uids = tuple(uid for uid in uids if uid in self.cards)
        for uid in {*uids, *self._marked} & self.cards.keys():
            card = self.cards[uid]
            card.setProperty("inspected", uid in uids)
            card.style().unpolish(card)
            card.style().polish(card)
        self._marked = uids

    def reveal(self, uid) -> None:
        """Scroll until the part's card is in view, its title included."""
        if (card := self.cards.get(uid)) is None:
            return
        self._holder.layout().activate()
        self._holder.resize(self.scroll.viewport().width(),
                            max(self._holder.sizeHint().height(), self.scroll.viewport().height()))
        bar, top = self.scroll.verticalScrollBar(), max(0, card.y() - 8)
        if not bar.value() <= top <= bar.value() + self.scroll.viewport().height() - card.height() - 16:
            bar.setValue(top)

    def content_size(self, width) -> QSize:
        """The room that all cards take at this width."""
        layout = self._holder.layout()
        layout.activate()
        return QSize(width, max(layout.totalHeightForWidth(width), layout.totalMinimumSize().height()))

    def _add_show_control(self, card, part) -> None:
        """Keeps the control of a sensor on the map while something else is chosen."""
        box = QCheckBox("Show control")
        box.setToolTip("Keep its control on the map while something else is chosen")
        box.toggled.connect(lambda on, pid=part.id: self.prop_changed.emit(pid, "show_control", on))
        card.layout().addWidget(box)

        def update():
            box.blockSignals(True)
            box.setChecked(bool(part.props["show_control"]))
            box.blockSignals(False)
        self._updaters.append(update)
        update()

    def _add_charge(self, card, part) -> None:
        """How full a battery is, as a bar and in percent."""
        row = QHBoxLayout()
        row.setContentsMargins(0, 4, 0, 0)
        role = QLabel("Charge")
        role.setProperty("simRole", "muted")
        bar, value = QProgressBar(), QLabel()
        bar.setRange(0, 1000)
        bar.setTextVisible(False)
        bar.setFixedHeight(10)
        bar.setAccessibleName("Charge")
        row.addWidget(role, 5)
        row.addWidget(bar, 14)
        row.addWidget(value, 5)
        card.layout().addLayout(row)

        def update():
            full = part.fullness
            value.setText(f"{full:.1f} %")
            bar.setValue(round(full * 10))
            state = "empty" if full <= 5 else "low" if full <= LOW else ""
            if state != bar.property("charge"):
                bar.setProperty("charge", state)
                bar.style().unpolish(bar)
                bar.style().polish(bar)
        self._updaters.append(update)
        update()

    def _add_reading(self, card, part) -> None:
        """The volts, amperes and watts of a part, in the same columns on every card."""
        row = QHBoxLayout()
        row.setContentsMargins(0, 4, 0, 0)
        role = QLabel("Delivers" if part.GIVES else "Receives")
        role.setProperty("simRole", "muted")
        row.addWidget(role, 5)
        values = [QLabel("–") for _ in range(3)]
        for label, name, room in zip(values, ("Voltage", "Current", "Power"), (7, 7, 5)):  # two of them can end in AC
            label.setToolTip(name)
            label.setMinimumWidth(1)  # a longer reading never widens the panel
            row.addWidget(label, room)
        card.layout().addLayout(row)

        def update():
            reading = part.hub.measure().part(part.id) if part.live else None
            for label, text in zip(values, reading.texts() if reading is not None else "–––"):
                label.setText(text)
        self._updaters.append(update)
        update()

    def _add_setting(self, layout, part, text) -> None:
        """A button to the part's properties, for a part that is nothing without its value."""
        edit = QPushButton(text)
        edit.setProperty("look", "quiet")
        edit.setProperty("circuitEdit", True)
        edit.setEnabled(self._editable)
        edit.clicked.connect(lambda _checked, pid=part.id: self.property_requested.emit(pid))
        layout.addWidget(edit)

    def _make_card(self, part) -> QWidget:
        box = QGroupBox(f"{part.LABEL}  ·  {part.id}")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(10, 12, 10, 10)
        lay.setSpacing(6)
        kind = part.KIND

        if kind == "button":
            btn = QPushButton("Hold to press")
            btn.setToolTip("Right-click keeps it pressed, here and on the circuit.")
            btn.pressed.connect(lambda pid=part.id: self.interact.emit(pid, True))
            btn.released.connect(lambda pid=part.id: self.interact.emit(pid, False))
            btn.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            btn.customContextMenuRequested.connect(lambda _point, pid=part.id: self.hold.emit(pid))
            lay.addWidget(btn)
            status = SteadyLabel()
            status.setProperty("simRole", "muted")
            lay.addWidget(status)
            self._updaters.append(
                lambda p=part, s=status: s.setText(
                    "held down (right-click to let go)" if p.state()["held"] else
                    "pressed" if p.state()["pressed"] else "released"))
            return box

        if kind in SLIDERS:
            prop, text = SLIDERS[kind]
            field = getattr(type(part), prop)
            slider = QSlider(Qt.Orientation.Horizontal)
            scale = 1 if field.step >= 1 else 10  # a slider counts in whole steps
            slider.setRange(round(field.minimum * scale), round(field.maximum * scale))
            slider.setAccessibleName(field.label)
            slider.setValue(round(part.props[prop] * scale))
            slider.valueChanged.connect(lambda v, pid=part.id: self.prop_changed.emit(pid, prop, v / scale))
            lay.addWidget(slider)
            status = SteadyLabel()
            status.setProperty("simRole", "muted")
            lay.addWidget(status)

            def update(p=part, sl=slider, st=status):
                value = float(p.props[prop])
                if not sl.isSliderDown():
                    sl.blockSignals(True)
                    sl.setValue(round(value * scale))
                    sl.blockSignals(False)
                shown = text.format(value)
                if "ohms" in (state := p.state()):
                    size, unit = next(step for step in ((1e6, "MΩ"), (1e3, "kΩ"), (0, "Ω")) if state["ohms"] >= step[0])
                    shown += f"  →  {state['ohms'] / (size or 1):.4g} {unit}"
                elif "closed" in state:
                    shown += "  →  its legs are joined" if state["closed"] else "  →  its legs are apart"
                elif "amps" in state:
                    shown += f"  →  {amount(state['amps'], 'A')}" if p.live else ""
                elif p.live:
                    shown += f"  →  {state['volts']:.2f} V"
                    if "alarm" in state:
                        shown = f"{shown} · DO {'LOW' if state['alarm'] else 'HIGH'}" if state["powered"] else "Connect 5 V and GND"
                st.setText(shown)
            self._updaters.append(update)
            return box

        if kind in ("dht11", "dht22"):
            form = QFormLayout()
            form.setContentsMargins(0, 0, 0, 0)
            form.setSpacing(6)
            temp = number_field(QDoubleSpinBox)
            temp.setRange(-40.0, 80.0)
            temp.setDecimals(1)
            temp.setSingleStep(0.5)
            temp.setSuffix(" °C")
            temp.setValue(float(part.props.get("temperature", 24.0)))
            temp.valueChanged.connect(
                lambda v, pid=part.id: self.prop_changed.emit(pid, "temperature", float(v)))
            hum = number_field(QDoubleSpinBox)
            hum.setRange(0.0, 100.0)
            hum.setDecimals(1)
            hum.setSingleStep(1.0)
            hum.setSuffix(" %")
            hum.setValue(float(part.props.get("humidity", 55.0)))
            hum.valueChanged.connect(
                lambda v, pid=part.id: self.prop_changed.emit(pid, "humidity", float(v)))
            form.addRow("Temperature", temp)
            form.addRow("Humidity", hum)
            lay.addLayout(form)
            status = SteadyLabel()
            status.setProperty("simRole", "muted")
            lay.addWidget(status)

            def update(p=part, t=temp, h=hum, s=status):
                state = p.state()
                for box_widget, key in ((t, "temperature"), (h, "humidity")):
                    if not box_widget.hasFocus():
                        box_widget.blockSignals(True)
                        box_widget.setValue(float(state.get(key, 0.0)))
                        box_widget.blockSignals(False)
                if not p.live:
                    s.setText(IDLE)
                elif not state["powered"]:
                    s.setText("Connect 3.3 V or 5 V and GND")
                else:
                    s.setText("Tells the sketch {:g} °C and {:g} %".format(*state["reading"]))
            self._updaters.append(update)
            specs = QLabel(part.SPECS)
            specs.setProperty("simRole", "muted")
            specs.setWordWrap(True)
            lay.addWidget(specs)
            return box

        if hasattr(part, "FIELD"):
            form = QFormLayout()
            form.setContentsMargins(0, 0, 0, 0)
            dist = number_field(QDoubleSpinBox)
            dist.setRange(part.distance.minimum, part.distance.maximum)
            dist.setDecimals(1)
            dist.setSingleStep(1.0)
            dist.setSuffix(" cm")
            dist.setValue(float(part.props["distance"]))
            dist.valueChanged.connect(
                lambda v, pid=part.id: self.prop_changed.emit(pid, "distance", float(v)))
            form.addRow("Distance", dist)
            lay.addLayout(form)
            status = SteadyLabel()
            status.setProperty("simRole", "muted")
            lay.addWidget(status)

            def update(p=part, d=dist, s=status):
                state = p.state()
                if not d.hasFocus():
                    d.blockSignals(True)
                    d.setValue(state["distance"])
                    d.blockSignals(False)
                if not p.live:
                    s.setText(IDLE)
                elif not state["powered"]:
                    s.setText("XSHUT is LOW, which switches it off" if getattr(p, "shut", False) else "Connect 5 V and GND")
                elif "volts" in state:
                    s.setText(f"VO gives {state['volts']:.2f} V" + ("" if state["seen"] else ". The target is outside its field."))
                elif "mm" in state:
                    s.setText("Waits for the sketch" if not state["ranging"] else f"Measures {state['mm']} mm" if state["mm"] is not None else "Sees nothing in its reach")
                elif "motion" in state:
                    s.setText("Motion: OUT is HIGH" if state["motion"] else "No motion. Drag its target on the map.")
                elif not state["seen"]:
                    s.setText("The target is outside its field")
                else:
                    s.setText("echo pulse active" if state["echoing"] else "waiting for TRIG")
            self._updaters.append(update)
            return box

        # read-only status cards
        status = SteadyLabel()
        status.setProperty("simRole", "muted")
        lay.addWidget(status)
        if kind == "led":
            def update(p=part, s=status):
                state = p.state()
                if not p.live:
                    s.setText(f"{p.data()}\n{p.advice}")
                elif state.get("broken"):
                    s.setText("Burned out. Add a series resistor, then press Reset.")
                else:
                    level = round(state["display_brightness"] * 100)
                    unseen = " · infrared, which the eye does not see" if state["color"] == "infrared" else ""
                    s.setText("On" + unseen if level == 100 else f"On, {max(1, level)}% bright{unseen}" if state["display_brightness"]
                              else "Off")
        elif kind == "rgbled":
            def update(p=part, s=status):
                mix = p.state()["display_channels"]
                if not p.live:
                    s.setText(IDLE)
                elif p.broken:
                    s.setText("Burned out. Add a series resistor to each color, then press Reset.")
                else:  # the same scale as analogWrite(), to balance a color
                    s.setText(" · ".join(f"{name} {round(mix[pin] * 255)}" for pin, name in
                                         (("R", "Red"), ("G", "Green"), ("B", "Blue"))) if any(mix.values()) else "Off")
        elif kind in ("servo", "servo-360"):
            def update(p=part, s=status):
                state = p.state()
                prefix = "Angle " if p.KIND == "servo" else ""
                s.setText(IDLE if not p.live else f"{prefix}{servo_readout(state)}" if state["powered"]
                          else "Connect 5V and GND")
        elif kind in ("buzzer", "buzzer-active"):
            def update(p=part, s=status):
                state = p.state()
                if not p.live:
                    s.setText(IDLE)
                elif state.get("active"):
                    s.setText(f"tone {float(state.get('frequency', 0.0)):.0f} Hz")
                else:
                    s.setText("silent")
        elif kind in READOUTS:
            if kind == "inductor":
                self._add_setting(lay, part, "Set inductance and current…")
            elif kind == "drawing":
                self._add_setting(lay, part, "Draw on it…")
            elif kind == "transformer":
                self._add_setting(lay, part, "Set type, core and voltages…")

            def update(p=part, s=status, read=READOUTS[kind]):
                s.setText(read(p))
            update()
        elif kind == "resistor":
            self._add_setting(lay, part, "Set resistance and power…")

            def update(p=part, s=status):
                s.setText(p.spec())
            update()
        elif kind == "dc-supply":
            def update(p=part, s=status):
                state = p.state()
                readings = [supply_reading(state[key], unit) for key, unit in (("volts", "V"), ("amps", "A"), ("watts", "W"))]
                target, current_limit, power_limit = state["settings"]
                output = " · ".join([*readings, state["mode"]]) if state["enabled"] else "Output off"
                if not p.live:
                    output = f"Set to {supply_reading(target, 'V')}" + ("" if state["enabled"] else " · output switched off")
                elif state["enabled"]:
                    if p.warning:
                        output += f"\n{p.alert()[0]}"
                    output += f"\nPeak {peak_reading(state['peak'])} since Play"
                s.setText(f"{output}\nLimits {supply_reading(current_limit, 'A')} · {supply_reading(power_limit, 'W')}")
            update()
        elif kind == "ac-supply":
            def update(p=part, s=status):
                state = p.state()
                volts, hertz, amps = state["settings"]
                setting = f"{supply_reading(volts, 'V')} RMS · {hertz:g} Hz"
                output = " · ".join((supply_reading(state["volts"], "V"), supply_reading(state["amps"], "A"),
                                     supply_reading(state["watts"], "W"), state["mode"])) if state["enabled"] else "Output off"
                if not p.live:
                    output = f"Set to {setting}" + ("" if state["enabled"] else " · output switched off")
                s.setText(f"{output}\nLimit {supply_reading(amps, 'A')}" + (f" · {setting}" if p.live else ""))
            update()
        elif isinstance(part, DiodePart):
            def update(p=part, s=status):
                forward, backward = (value * 1000 for value in p.flow())
                s.setText("Burned out" if p.broken else IDLE if not p.live else
                          f"{forward:.1f} mA forward" if forward > .01 else
                          f"{backward:.1f} mA backward" if backward > .01 else "Blocks")
        elif isinstance(part, CAPACITORS):
            def update(p=part, s=status):
                s.setText(f"Broken. {CAPACITOR_CARE}" if p.broken else p.spec() if not p.live else
                          f"{p.spec()}\nCharged to {supply_reading(p.volts, 'V')}")
        elif isinstance(part, MultimeterPart):
            switch = QHBoxLayout()
            buttons = {}
            for mode in part.MODES:
                button = buttons[mode] = QPushButton(mode)
                button.setCheckable(True)
                button.setAccessibleName(f"Turn the switch to {mode}")
                button.clicked.connect(lambda _on, pid=part.id, to=mode: self.prop_changed.emit(pid, "mode", to))
                switch.addWidget(button)
            lay.insertLayout(0, switch)

            def update(p=part, s=status):
                mode = p.props["mode"]
                for name, button in buttons.items():
                    button.setChecked(name == mode)
                s.setText("Off" if mode == "OFF" else "Its fuse has blown. It stands 10 A. Correct the circuit, then press Reset."
                          if p.broken else f"{' '.join(p.display())}\n{METER_LEADS[mode]}")
            update()
        elif isinstance(part, WIRELESS):
            status.hide()
            card = (RouterCard(part, lambda: self.property_requested.emit(part.id), self.board_title)
                    if isinstance(part, WifiRouterPart) else PhoneCard(part))
            lay.addWidget(card)
            update = card.refresh
        elif isinstance(part, BreadboardPart):
            def update(p=part, s=status):
                s.setText(p.wiring_hint())
        elif isinstance(part, Regulator):
            def update(p=part, s=status):
                state = p.state()
                s.setText(IDLE if not p.live else "Too hot. It rests until it has cooled down." if p.resting else
                          "Connect IN to a higher voltage, and GND" if not p.is_on else
                          f"{supply_reading(state['volts'], 'V')} · {supply_reading(state['amps'], 'A')} · {state['celsius']:.0f} °C"
                          + ("" if p.output_voltage >= p.VOLTS else f"\nThe input is too low for {p.VOLTS:g} V"))
        elif kind == Lm317Part.KIND:
            def update(p=part, s=status):
                state = p.state()
                s.setText("Burned out" if p.broken else IDLE if not p.live else
                          "Too hot. It rests until it has cooled down." if p.resting else
                          f"{supply_reading(state['volts'], 'V')} · {supply_reading(state['amps'], 'A')} · {state['celsius']:.0f} °C" if p.is_on else
                          "Connect IN to a higher voltage, and put 240 Ω from OUT to ADJ and a resistor from ADJ to GND")
        elif isinstance(part, TRANSISTORS):
            def update(p=part, s=status):
                s.setText("Burned out" if p.broken else IDLE if not p.live else
                          f"Lets {amount(p.amps, 'A')} through" if p.amps > 1e-6 else "Blocks")
        elif isinstance(part, BATTERIES):
            def update(p=part, s=status):
                s.setText("Damaged. Correct the circuit, then press Reset." if p.broken else p.spec() if not p.live else
                          "Switched off" if not p.is_on else f"{supply_reading(p.state()['volts'], 'V')} at {amount(p.amps, 'A')}")
        elif isinstance(part, MOTORS):
            def update(p=part, s=status):
                rpm = p.state()["rpm"]
                s.setText("Burned out" if p.broken else IDLE if not p.live else
                          f"{abs(rpm):.0f} rpm {'forward' if rpm > 0 else 'backward'}" if abs(rpm) >= .5 else "Stands still")
        elif isinstance(part, RELAYS):
            def update(p=part, s=status):
                on = p.state()["on"]
                s.setText(IDLE if not p.live else "Connect 5 V and GND" if not p.powered else
                          "On: COM connects to NO" if on == ("",) else f"On: {', '.join(on)}" if on else "Off: COM connects to NC")
        elif kind == "slide-switch":
            def update(p=part, s=status):
                s.setText(f"C connects to {'1' if p.props['position'] == 'left' else '2'}. A click on it moves the slider.")
        elif kind == "seven-segment":
            def update(p=part, s=status):
                lit = [name for name, light in zip(SEGMENTS, p.state()["segments"]) if light > .02]
                s.setText("Burned out. Give each segment its own resistor, then press Reset." if p.broken else
                          f"{p.data()}\n{p.advice} for a segment" if not p.live else f"Lit: {' '.join(lit)}" if lit else "Off")
        elif kind == "seven-segment-clock":
            def update(p=part, s=status):
                s.setText(IDLE if not p.live else "HT16K33 · I²C 0x70" if p.powered else "Connect 5 V and GND")
        elif kind == "ir-receiver":
            def update(p=part, s=status):
                command = p.state()["command"]
                s.setText(IDLE if not p.live else "Connect 5 V and GND" if not p.powered else
                          "Waits for the IR remote" if command is None else f"Last command 0x{command:02X}")
        elif kind == "ir-remote":
            def update(p=part, s=status):
                s.setText(f"Sends {p.key}" if p.key else "Hold a key on the map while the simulation runs.")
        elif kind == "function-generator":
            def update(p=part, s=status):
                state = p.state()
                s.setText(p.spec() if state["enabled"] else f"{p.spec()}\nOutput off")
        elif kind == "oscilloscope":
            def update(p=part, s=status):
                state = p.state()
                s.setText("Damaged. It stands 300 V. Correct the circuit, then press Reset." if p.broken else IDLE if not p.live else
                          "\n".join(f"{pin}  {text}" for pin, (_, text) in state["picture"].items())
                          or "Connect its GND to the circuit's GND, and CH1 or CH2 to what you want to see")
        elif kind == "oled":
            def update(p=part, s=status):
                s.setText(IDLE if not p.live else "SSD1306 · I²C" if p.powered else "Connect 3.3 V or 5 V and GND")
        elif kind == "tft-gmt130":
            def update(p=part, s=status):
                s.setText(IDLE if not p.live else "Connect 3.3 V and GND" if not p.powered else
                          f"ST7789 · 240×240 · SPI\n{p.refresh_rate} Hz refresh rate · {p.fps} FPS" + (
                    "\nThe backlight is off. BLK is LOW." if p.backlight < .02 else
                    "\nIt has no CS pin, so a real one needs SPI_MODE3." if p.low_clock else ""))
        elif kind in ("lcd", "lcd-i2c"):
            def update(p=part, s=status):
                bus = f" · I²C {p.props['address']}" if p.KIND == "lcd-i2c" else ""
                s.setText(IDLE if not p.live else "Connect 5 V and GND" if not p.powered else
                          f"HD44780 · {p.cols_n}×{p.rows_n}{bus}"
                          + ("" if p.contrast > .3 else "\nNo contrast. Turn the blue trimmer back." if p.KIND == "lcd-i2c" else "\nNo contrast. Bring VO closer to GND."))
        else:
            def update(p=part, s=status):
                s.setText("")
        if part.FAST_SIGNALS:
            status.setWordWrap(True)

            def limited(p=part, s=status, usual=update):
                if p.beyond_esp:
                    s.setText(ESP_BUS.get(p.ESP_BUS, BEYOND_ESP) if p.live or not p.ESP_BUS else IDLE)
                else:
                    usual()
            update = limited
        self._updaters.append(update)
        return box

    def set_editable(self, editable: bool) -> None:
        if editable != self._editable:
            self._editable = editable
            for button in self._holder.findChildren(QPushButton):
                if button.property("circuitEdit"):
                    button.setEnabled(editable)

    def refresh(self) -> None:
        for updater in self._updaters:
            try:
                updater()
            except Exception:
                pass


# ── Properties dialog ────────────────────────────────────────────────────────
def number_field(kind):
    """A field for a number. Qt puts its text on the edge of a styled field, whatever the padding, so it moves here."""
    field = kind()
    field.lineEdit().setTextMargins(8, 0, 8, 0)
    return field


class FolderField(QLineEdit):
    """A folder or drive to type or to choose. Empty stands for the ``usual`` one."""

    def __init__(self, folder: str, usual: Path):
        super().__init__(folder)
        self._usual = usual
        self.setPlaceholderText(str(usual))
        self.setToolTip(f"Empty: {usual}")
        browse = self.addAction(icon("project", theme.muted_color(), size=16), QLineEdit.ActionPosition.TrailingPosition)
        browse.setToolTip("Choose a drive or folder")
        browse.triggered.connect(self._browse)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        # The end of a long path says more than its start.
        self.setPlaceholderText(self.fontMetrics().elidedText(str(self._usual), Qt.TextElideMode.ElideLeft, self.width() - 44))

    def _browse(self) -> None:
        start = self.text().strip() or str(next(place for place in (self._usual, *self._usual.parents) if place.is_dir()))
        chosen = QFileDialog.getExistingDirectory(self.window(), "Keep the card's file in", start)
        if chosen:
            self.setText(chosen)
            self.editingFinished.emit()


class NoteField(QPlainTextEdit):
    """Words of several lines. Like the field of one line, it says when they are complete: after a pause, or as it is left."""

    editingFinished = Signal()

    def __init__(self, words: str):
        super().__init__(words)
        self.setProperty("look", "field")
        self.setTabChangesFocus(True)
        self.setFixedHeight(84)
        self._pause = QTimer(self, singleShot=True, interval=350)
        self._pause.timeout.connect(self.editingFinished)
        self.textChanged.connect(self._typed)

    def _typed(self) -> None:
        if len(self.text()) > NOTE_LIMIT:
            self.setText(self.text()[:NOTE_LIMIT])
            self.moveCursor(QTextCursor.MoveOperation.End)
        elif not self.signalsBlocked():
            self._pause.start()

    @property
    def waits(self) -> bool:
        """Whether it has words that it did not hand on yet."""
        return self._pause.isActive()

    def text(self) -> str:
        return self.toPlainText()

    def setText(self, words: str) -> None:
        self.setPlainText(words)

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        self._pause.stop()
        self.editingFinished.emit()


def property_editor(pd, current, part=None) -> QWidget:
    """The field for one property of a part, with its value now."""
    if pd.ptype == "choice":
        editor = QComboBox()
        editor.addItems([choice_text(choice) for choice in pd.choices])
        editor.setCurrentText(choice_text(current))
    elif pd.ptype == "bool":
        editor = QComboBox()
        editor.addItems(["False", "True"])
        editor.setCurrentText("True" if current else "False")
    elif pd.ptype == "int":
        editor = number_field(QSpinBox)
        editor.setRange(int(pd.minimum if pd.minimum is not None else -9999),
                        int(pd.maximum if pd.maximum is not None else 9999))
        editor.setSpecialValueText(pd.lowest)
        editor.setValue(int(current))
    elif pd.ptype == "note":
        editor = NoteField(str(current))
    elif pd.ptype in ("str", "folder"):
        editor = FolderField(str(current), part.usual_folder()) if pd.ptype == "folder" else QLineEdit(str(current))
        editor.setMaxLength(TEXT_LIMIT)
    else:
        editor = number_field(QDoubleSpinBox)
        editor.setRange(float(pd.minimum if pd.minimum is not None else -1e6),
                        float(pd.maximum if pd.maximum is not None else 1e6))
        editor.setSingleStep(float(pd.step or 1.0))
        editor.setDecimals(3 if pd.step == .001 else 2)
        editor.setSpecialValueText(pd.lowest)
        editor.setValue(float(current))
    if isinstance(editor, QComboBox):
        editor.setMaxVisibleItems(16)
        rows = QListView(editor)
        rows.setUniformItemSizes(True)
        rows.setSpacing(1)
        rows.setWordWrap(False)
        editor.setView(rows)
        editor.ensurePolished()
        install_combo_popup(editor)
    return editor


def property_value(pd, editor):
    """What a person put into ``property_editor``'s field."""
    if pd.ptype == "choice":
        value = editor.currentText()
        if isinstance(pd.default, int):
            value = int(value)
        elif isinstance(pd.default, float):
            value = float(value)
    elif pd.ptype == "bool":
        value = editor.currentText() == "True"
    elif pd.ptype in ("int", "float"):
        value = editor.value()
    else:
        value = editor.text()
    return value


class PropertyDialog(SheetDialog):
    """Edits a part's declared properties; writes through to the part."""

    def __init__(self, part, parent=None, *, focus_property=None):
        super().__init__(parent)
        self.part = part
        self.setWindowTitle(f"{part.LABEL} — properties")
        self.setModal(True)
        self.setMinimumWidth(340)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(12)
        form = QFormLayout()
        form.setSpacing(10)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._editors = {}
        self.values: dict = {}
        for name, pd in sorted(part.prop_defs().items(), key=lambda kv: kv[1].label):
            if pd.ptype == "data":
                continue
            current = part.props.get(name, pd.default)
            editor = property_editor(pd, current, part)
            form.addRow(pd.label, editor)
            self._editors[name] = (pd, editor)
        for name in part.LEADS:
            self._editors[name][1].activated.connect(lambda *_, name=name: self._bring_along(name))
        lay.addLayout(form)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        apply_btn = QPushButton("Apply")
        apply_btn.setProperty("role", "primary")
        apply_btn.setDefault(True)
        apply_btn.clicked.connect(self._apply)
        buttons.addWidget(cancel)
        buttons.addWidget(apply_btn)
        lay.addLayout(buttons)
        if focus_property in self._editors:
            editor = self._editors[focus_property][1]
            editor.setFocus()
            if isinstance(editor, QDoubleSpinBox):
                editor.selectAll()

    def _bring_along(self, name) -> None:
        """Fill in what the chosen value usually comes with."""
        values = {other: property_value(*editor) for other, editor in self._editors.items()}
        for other, value in self.part.follow(name, values).items():
            self._editors[other][1].setValue(value)

    def _apply(self) -> None:
        values = {}
        for name, (pd, editor) in self._editors.items():
            values[name] = property_value(pd, editor)
        self.values = values
        self.accept()
