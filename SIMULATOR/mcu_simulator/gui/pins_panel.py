"""The Pins page: what each header pin of the selected board is wired to and doing."""

from __future__ import annotations

import time
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import QFrame, QScrollArea, QSizePolicy, QToolTip, QVBoxLayout, QWidget

from gui import theme
from gui.canvas_items import servo_readout
from sim.avr.attiny import ATtiny
from sim.avr.machine import ATmega328P, UNO_RESET, UNO_VIN
from sim.parts.basic import BreadboardPart
from sim.parts.sensors import _ServoMotor
from sim.pinhub import JUNCTION, MCU, board_pin, native_pin

RAILS = ("GND", "5V", "3V3", "VIN")
SINGLE_SIGNAL = ("led", "button", "servo", "servo-360", "buzzer", "buzzer-active", "pot", "ldr", "dht11", "dht22", "photoresistor", "flex",
                 "force", "ping", "pir", "ir-receiver", "phototransistor", "photodiode", "tilt", "tmp36", "soil", "ir-distance", "neopixel", "light-bulb",
                 "vibration-motor")
PWM_HOLD = .6  # keeps a fade steady while it passes fully off or fully on, which are plain LOW and HIGH


@dataclass(frozen=True)
class Reading:
    """What a pin is doing: a line of words, a short value and how far its bar is filled."""
    doing: str = ""
    value: str = ""
    level: float | None = None  # 0 to 1 draws a bar
    high: bool | None = None    # a digital level draws a dot
    note: str = ""


def pin_connections(hub, uid, pins, title) -> dict:
    """Name what the wires, breadboards and resistors on each pin lead to. ``title`` names a part or board."""
    found = {}
    for pin in pins:
        start = hub.term_net.get((MCU, board_pin(uid, pin)))
        if start is None:
            continue
        names, seen, queue, passive = [], {start}, [(hub.nets[start], ())], []
        for net, through in queue:
            members = sorted(net.members, key=str)
            rail = next((native_pin(key) for kind, key in members
                         if kind == MCU and native_pin(key) in RAILS), None)
            if rail is None and any(hub._part_terminals.get(kind, {}).get(key, {}).get("rail")
                                    for kind, key in members):
                rail = "DC supply"
            if rail is not None:
                if not through:
                    names.append("3.3V" if rail == "3V3" else rail)
                else:
                    passive.append(f"{through[-1].resistance_label()} to {'3.3V' if rail == '3V3' else rail}")
                continue  # everything shares the supplies, so the path ends here
            for kind, key in members:
                if kind == JUNCTION or (kind == MCU and key == board_pin(uid, pin)):
                    continue
                if kind == MCU:
                    other = key[0] if isinstance(key, tuple) else MCU
                    bare = native_pin(key)
                    # Only an AVR board has a reset pin here, and only the Uno a VIN.
                    names_of = (ATmega328P if board_pin(other, UNO_VIN) in hub.mcu else ATtiny).PINS if (
                        board_pin(other, UNO_RESET) in hub.mcu) else {}
                    label = names_of[bare].label.lstrip("~") if bare in names_of else str(bare)
                    name = f"Pin {label}" if other == uid else f"{title(other)} pin {label}"
                else:
                    part = hub._parts.get(kind)
                    if part is None:
                        continue
                    if part.KIND == "resistor":
                        far = hub.term_net.get((kind, "2" if key == "1" else "1"))
                        if far is not None and far not in seen:
                            seen.add(far)
                            queue.append((hub.nets[far], (*through, part)))
                        passive.append(f"Resistor {part.resistance_label()}")
                        continue
                    if isinstance(part, BreadboardPart):
                        passive.append("Breadboard")
                        continue
                    name = title(kind)
                    if part.KIND not in SINGLE_SIGNAL:
                        name += f" {key}"
                if through:
                    name += " via " + " + ".join(part.resistance_label() for part in through)
                if name not in names:
                    names.append(name)
        # A pull-up or pull-down only matters when nothing else is on the pin.
        if not names:
            names = [name for name in passive if " to " in name][:1] or passive[:1]
        if names:
            found[pin] = tuple(names)
    return found


def wired_servo(hub, uid, pin):
    net = hub.nets.get(hub.term_net.get((MCU, board_pin(uid, pin))))
    for kind, key in net.members if net is not None else ():
        part = hub._parts.get(kind)
        if key == "SIG" and isinstance(part, _ServoMotor):
            return part
    return None


def analog_signal(hub, net, volts, full_scale):
    """Whether a pin's volts say more than HIGH or LOW: a sensor drives it, or they lie between the two."""
    return net.pwm is None and (.2 < volts < full_scale - .2 or any(
        kind in hub._parts and hub._parts[kind].terminals()[key].get("kind") == "analog" for kind, key in net.members))


def pin_reading(info, hub, uid, pin, *, analog=False, full_scale=5.0) -> Reading:
    """Describe one pin of a running board in plain words."""
    mode, duty = info["mode"], info.get("duty")
    if info.get("pressed"):
        return Reading("Button pressed", "LOW", high=False)
    servo = wired_servo(hub, uid, pin) if mode == "out" else None
    if servo is not None and not servo.broken and servo.pulse_us is not None:
        state = servo.state()
        turning = "rpm" in state
        return Reading(f"Servo pulses, {servo.pulse_us / 1000:.2f} ms", servo_readout(state),
                       None if turning else state["angle"] / 180)
    if mode == "out":
        if duty is not None:
            frequency = info.get("freq") or 0
            value = info.get("pwm_value")
            return Reading("PWM output" + (f", {value} of 255" if value is not None else ""),
                           f"{duty * 100:.0f}%", duty, note=f"{frequency:.0f} Hz" if frequency else "")
        return Reading("Output", "HIGH" if info["level"] else "LOW", high=bool(info["level"]))
    net = hub.nets.get(hub.term_net.get((MCU, board_pin(uid, pin))))
    volts = hub.pin_voltage(board_pin(uid, pin))
    if net is not None and not net.shorted and (net.analog is not None and (analog or analog_signal(hub, net, volts, full_scale))
                                                or analog and net.loose is not None):
        return Reading("Analog input", f"{volts:.2f} V", max(0.0, min(1.0, volts / full_scale)))
    words = {"pullup": "Input, pulled up", "pulldown": "Input, pulled down"}.get(mode, "Input")
    high = bool(hub.mcu_input_level(board_pin(uid, pin)))
    return Reading(words, "HIGH" if high else "LOW", high=high)


class _PinList(QWidget):
    """Paints rows of a fixed size, so changing values never move anything."""

    ROW, GAP, CHIP, HEADER = 46, 6, 24, 26
    VALUE = 134  # the width kept for a pin's value, bar included

    def __init__(self, panel):
        super().__init__()
        self.panel = panel
        self._places = {}
        theme.no_background(self)
        self.setMouseTracking(True)
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def _font(self, size, weight=QFont.Weight.Normal):
        font = QFont(self.font())
        font.setPixelSize(size)
        font.setWeight(weight)
        return font

    def _chips(self, width):
        """Lay the unused pins out in columns as wide as the longest name."""
        names = [self.panel.pin_label(pin) for pin in self.panel.unused]
        metrics = QFontMetricsF(self._font(11))
        cell = max((metrics.horizontalAdvance(name) for name in names), default=0) + 18
        columns = max(1, int((width + 5) // (cell + 5)))
        return (width + 5) / columns - 5, columns

    def heightForWidth(self, width):
        used, unused = len(self.panel.used), len(self.panel.unused)
        rows = -(-unused // self._chips(width)[1])
        return round((self.HEADER + used * (self.ROW + self.GAP) + 6 if used else 0)
                     + (self.HEADER + rows * (self.CHIP + 5) if unused else 0)) + 4

    def sizeHint(self):
        width = max(260, self.width())
        return QSize(260, self.heightForWidth(width))

    minimumSizeHint = sizeHint

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip:
            pin = next((pin for pin, rect in self._places.items() if rect.contains(event.pos())), None)
            if pin is None:
                QToolTip.hideText()
            else:
                QToolTip.showText(event.globalPos(), self.panel.pin_details(pin), self)
            return True
        return super().event(event)

    def paintEvent(self, _event):
        panel, width = self.panel, self.width()
        ink = QColor(theme.Theme.TEXT_BRIGHT if theme.glass_is_light() else theme.Theme.TEXT)
        dim, accent = QColor(theme.Theme.TEXT_DIM), QColor(theme.accent())
        well, rim = theme.tile_color(), QColor(ink)
        well.setAlpha(120)
        rim.setAlpha(38)
        faint = QColor(ink)
        faint.setAlpha(34)
        self._places = {}
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        y = 0.0

        def text(rect, words, font, color, alignment=Qt.AlignmentFlag.AlignLeft):
            painter.setFont(font)
            painter.setPen(color)
            words = QFontMetricsF(font).elidedText(words, Qt.TextElideMode.ElideRight, rect.width())
            painter.drawText(rect, alignment | Qt.AlignmentFlag.AlignVCenter, words)

        def heading(words, extra=""):
            font = self._font(11, QFont.Weight.DemiBold)
            text(QRectF(2, y, width - 4, self.HEADER - 4), words, font, dim)
            if extra:
                start = QFontMetricsF(font).horizontalAdvance(words) + 14
                text(QRectF(start, y, width - start - 2, self.HEADER - 4), extra, self._font(11), dim,
                     Qt.AlignmentFlag.AlignRight)

        if panel.used:
            heading("In use", panel.hint)
            y += self.HEADER
        for pin in panel.used:
            row = QRectF(.5, y + .5, width - 1, self.ROW - 1)
            self._places[pin] = row
            painter.setPen(QPen(rim, 1))
            painter.setBrush(well)
            painter.drawRoundedRect(row, 9, 9)
            badge = QRectF(9, y + 10, 40, self.ROW - 20)
            painter.setPen(QPen(accent, 1.2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(badge, 7, 7)
            text(badge, panel.short_label(pin), self._font(12, QFont.Weight.Bold), ink, Qt.AlignmentFlag.AlignHCenter)
            reading = panel.readings.get(pin) or Reading()
            left = badge.right() + 11
            value = QRectF(width - self.VALUE - 12, y, self.VALUE, self.ROW)
            words = QRectF(left, y + 5, value.left() - left - 10, 19)
            name = ", ".join(panel.connections.get(pin, ())) or panel.on_board(pin) or "Not wired"
            if not reading.doing:
                words.setHeight(self.ROW - 10)
            text(words, name, self._font(13, QFont.Weight.DemiBold), ink)
            if reading.doing:
                text(words.translated(0, 18), reading.doing, self._font(11), dim)
            if reading.level is not None:
                bar = QRectF(value.left(), row.center().y() - 3.5, 68, 7)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(faint)
                painter.drawRoundedRect(bar, 3.5, 3.5)
                if reading.level > .004:
                    painter.save()
                    painter.setClipRect(QRectF(bar.left(), bar.top(), bar.width() * reading.level, bar.height()))
                    painter.setBrush(accent)
                    painter.drawRoundedRect(bar, 3.5, 3.5)
                    painter.restore()
                value.setLeft(bar.right() + 6)
            elif reading.high is not None:
                painter.setPen(QPen(accent if reading.high else dim, 1.4))
                painter.setBrush(accent if reading.high else Qt.BrushStyle.NoBrush)
                painter.drawEllipse(QRectF(value.right() - 56, row.center().y() - 4, 8, 8))
                value.setLeft(value.right() - 44)
            text(value, reading.value, self._font(13, QFont.Weight.DemiBold), ink, Qt.AlignmentFlag.AlignRight)
            y += self.ROW + self.GAP
        if panel.used:
            y += 6
        if panel.unused:
            heading("Not used" if panel.used else "No pins used yet")
            y += self.HEADER
            cell, columns = self._chips(width)
            for index, pin in enumerate(panel.unused):
                line, column = divmod(index, columns)
                chip = QRectF(column * (cell + 5), y + line * (self.CHIP + 5), cell, self.CHIP)
                self._places[pin] = chip
                painter.setPen(QPen(faint, 1))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(chip.adjusted(.5, .5, -.5, -.5), 6, 6)
                text(chip, panel.pin_label(pin), self._font(11), dim, Qt.AlignmentFlag.AlignHCenter)
        painter.end()


class PinsPanel(QWidget):
    """The pins in use on the selected board, with the others listed quietly below them."""

    def __init__(self, parent=None):
        super().__init__(parent)
        theme.no_background(self)
        self.used, self.unused = (), ()
        self.connections, self.readings = {}, {}
        self.hint = ""
        self._pins, self._board, self._avr = (), None, ATmega328P
        self._run = None
        self._configured = set()
        self._pwm_seen = {}
        self._drawn = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 6, 4, 10)
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        theme.no_background(self.scroll)
        self.scroll.viewport().setAutoFillBackground(False)
        self.list = _PinList(self)
        self.scroll.setWidget(self.list)
        theme.no_background(self.list)
        layout.addWidget(self.scroll)

    def set_board(self, board, avr=ATmega328P, *, empty=False) -> None:
        """Show an ESP32 ``board``, or the Uno when it is None."""
        self._board, self._avr = board, avr
        self._pins = () if empty else tuple(board.gpio_pins) if board else tuple(sorted(avr.PINS))
        self._run = None
        self._configured.clear()
        self._pwm_seen.clear()
        self.connections, self.readings, self.hint = {}, {}, ""
        self._arrange()

    def short_label(self, pin) -> str:
        return str(pin) if self._board else self._avr.PINS[pin].label.lstrip("~")

    def on_board(self, pin) -> str:
        """What a pin of the micro:bit is joined to on the board itself."""
        return "" if self._board else getattr(self._avr, "ON_BOARD", {}).get(pin, "")

    def pin_label(self, pin) -> str:
        return f"GPIO {pin}" if self._board else self._avr.PINS[pin].label.lstrip("~")

    def pin_details(self, pin) -> str:
        """The tooltip, which also holds the chip's own names for the pin."""
        lines = [self.pin_label(pin) if self._board else f"Pin {self.short_label(pin)}"]
        if self._board:
            tx, rx = self._board.uart_pins
            if pin in (tx, rx):
                lines[0] += " · serial " + ("TX" if pin == tx else "RX")
        else:
            info = self._avr.PINS[pin]
            if info.label.startswith("~"):
                lines[0] += " · can do PWM"
            if info.alts:
                lines.append(f"Chip name: {info.alts}")
        if names := self.connections.get(pin):
            lines.append(f"Wired to {', '.join(names)}")
        if (reading := self.readings.get(pin)) is not None:
            lines.append(" · ".join(filter(None, (reading.doing, reading.value, reading.note))))
        return "\n".join(lines)

    def _arrange(self) -> None:
        used = tuple(pin for pin in self._pins if pin in self.connections or pin in self._configured)
        if used != self.used or len(used) + len(self.unused) != len(self._pins):
            self.used = used
            self.unused = tuple(pin for pin in self._pins if pin not in used)
            self.list.updateGeometry()
            self.list.update()

    def refresh(self, connections, infos=None, hub=None, *, board_id=MCU, run=None, hint="") -> None:
        """Take the wiring, plus the live state of every pin while the board runs."""
        if run != self._run:
            self._run = run
            self._configured.clear()
            self._pwm_seen.clear()
        readings = {}
        now = time.monotonic()
        if infos is not None:
            for pin in self._pins:
                info = infos(pin)
                if info["mode"] == "out" or (info["mode"] == "pullup" and not self._board):
                    self._configured.add(pin)
            full_scale = hub.logic_volts.get(board_id, 5.0)
            for pin in self._pins:
                if pin in connections or pin in self._configured:
                    info = infos(pin)
                    if info["mode"] == "out" and info.get("duty") is not None:
                        self._pwm_seen[pin] = now
                    elif info["mode"] == "out" and now - self._pwm_seen.get(pin, -1) < PWM_HOLD:
                        info = info | {"duty": float(info["level"]), "pwm_value": 255 * info["level"]}
                    readings[pin] = pin_reading(info, hub, board_id, pin, full_scale=full_scale,
                                                analog=self._board is None and pin in self._avr.ANALOG_PINS.values())
        self.connections, self.readings, self.hint = connections, readings, hint
        self._arrange()
        drawn = (connections, readings, hint)
        if drawn != self._drawn:
            self._drawn = drawn
            self.list.update()
