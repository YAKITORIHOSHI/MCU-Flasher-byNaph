"""Draw the circuit's electrical nets in the native schematic viewport."""

from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import lru_cache
from math import hypot

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainterPath, QPen, QTransform
from PySide6.QtSvg import QSvgRenderer

from gui.canvas_items import MODEL_ART
from gui.schematic_layout import LANDSCAPE, Layout, area, bounds
from gui.schematic_routes import (CHOICES, LEAD, Link, Tree, attach, blocked, crossings, dots, follow, join, length, on_tree,
                                  overlaps, shift, trim)
from gui.wire_routes import SEARCH_STEPS, project_on_segment, route_via, route_wire
from main.qt.sketch_tools.wiring_scene import Segment, _label, _trace_paths
from sim.avr.machine import BOARD_PINS, UNO_3V3, UNO_GROUND, UNO_RESET, UNO_VCC, UNO_VIN
from sim.parts.basic import RESISTIVE_SENSORS, BreadboardPart, ResistorPart
from sim.parts.batteries import BATTERIES, PenlightPart
from sim.parts.capacitors import CAPACITORS
from sim.parts.coils import BARE_RELAYS, StepperDriverPart, StepperPart, StepperSetPart, VibrationMotorPart
from sim.parts.diodes import DIODES
from sim.parts.analog import Regulator
from sim.parts.inductors import InductorPart
from sim.parts.transformers import TransformerPart
from sim.parts.instruments import FunctionGeneratorPart
from sim.parts.integrated import SUPPLIES, ACSupply, DCSupply, LogicIC
from sim.parts.keypads import KEYPADS
from sim.parts.motors import MOTORS, RELAYS
from sim.parts.neopixels import NEOPIXELS
from sim.parts.segments import SevenSegmentPart
from sim.parts.switches import DIP_SWITCHES
from sim.parts.transistors import TRANSISTORS, Lm317Part
from sim.parts.wireless import WIRELESS
from sim.pinhub import MCU, board_pin

PITCH = 14
HEADER = 25
PIN_LENGTH = 16
SNAP = PITCH / 2
GROUND_SIZE = 20
SYMBOL_SIZE = 38
NEAR, FAR = 150, 240  # power goes by wire to a pin this near, unless its way gets this long. Elsewhere it gets a mark
MARK_DROP, FLAG_HEIGHT = 12, 13
LIES, CROSSES, BENDS = 600, 60, 12  # how much length a wire on something else, a crossing and a bend are worth
WORTH = 30  # a wire only takes another way that is better by this much
CROWDED = 80  # a drawing with this many joined pins compares fewer ways for each wire: twice as fast, and as easy to read
TRIES, WORK = 12, 3000  # this many wires are tried after a move, and fewer where the drawing has so many runs that each takes long
SERVO_SIZE = 20
SERVO_KINDS = ("servo", "servo-360")
TRANSFORMER = QRectF(-28, -24, 56, 48)

_SHORT = {"V+": "OUT", "V~": "L"}  # what the drawing prints at the pin of a regulator and an AC supply

_SYMBOL_ART = MODEL_ART / "ELECTRONIC-SYMBOLS" / "SVG"
_LEAD_ART = {
    "resistor": "Resistor-IEEE-Standard",
    "led": "Diode-COM-LED",
    "diode": "Diode-COM-Standard",
    "diode-signal": "Diode-COM-Standard",
    "diode-schottky": "Diode-COM-Shottky",
    "diode-zener": "Diode-COM-Zener",
    "diode-tvs": "Diode-COM-Zener",
    **{part.KIND: f"Capacitor-IEEE-{'P' if part.POLARIZED else 'NonP'}olarized" for part in CAPACITORS},
    "inductor": "Inductor-COM-Air",
    "light-bulb": "Miscellaneous-COM-Lamp-Incandescent",
    "photodiode": "Diode-COM-Photodiode",
    "phototransistor": "Transistor-COM-Phototransitor",
    "button": "Switch-COM-Pushbutton-NO",
    "tilt": "Switch-COM-SPST",
    "slide-switch": "Switch-COM-SPDT",
    "npn": "Transistor-COM-BJT-NPN",
    "pnp": "Transistor-COM-BJT-PNP",
    "tip120": "Transistor-COM-Darlington-NPN",
    **dict.fromkeys(("nmos", "nmos-small"), "Transistor-COM-MOSFET-N-Enhancement"),
    **dict.fromkeys(("pmos", "pmos-small"), "Transistor-COM-MOSFET-P-Enhancement"),
    "photoresistor": "Resistor-IEEE-Photoresistor",
    "flex": "Resistor-IEEE-Rheostat",
    "force": "Resistor-IEEE-Rheostat",
    "battery-9v": "Source-COM-Battery-Multiple",
    "battery-aa": "Source-COM-Battery-Single",
    "battery-aaa": "Source-COM-Battery-Single",
    "battery-cr2032": "Source-COM-Battery-Single",
    **{motor.KIND: "Motor-COM-DC" for motor in (*MOTORS, VibrationMotorPart)},
    "pot": "Resistor-IEEE-Potentiometer",
    **dict.fromkeys(("buzzer", "buzzer-active"), "Audio-COM-Buzzer"),
    DCSupply.KIND: "Source-COM-DC",
    ACSupply.KIND: "Source-COM-AC",
    FunctionGeneratorPart.KIND: "Source-COM-AC",
}
# Where a symbol's pins are, from its middle, when they are not on its left, right and bottom side in that order.
_LEADS = {
    "slide-switch": {"C": (-1, 0), "1": (1, -.5), "2": (1, .5)},
    "phototransistor": {"C": (1 / 3, -1), "E": (1 / 3, 1)},
    **{kind: {"B": (-1, 0), up: (1 / 3, -1), down: (1 / 3, 1)} for kind, up, down in (("npn", "C", "E"), ("pnp", "E", "C"), ("tip120", "C", "E"))},
    **{kind: {"G": (-1, 0), up: (1 / 3, -1), down: (1 / 3, 1)} for kind, up, down in (("nmos", "D", "S"), ("pmos", "S", "D"), ("nmos-small", "D", "S"), ("pmos-small", "S", "D"))},
}
_MODULE_ART = {"ldr": "Resistor-IEEE-Photoresistor", "rgbled": "Diode-COM-LED", "usb-cable": "Connector-COM-USB"}

_PIN_LABELS = {
    UNO_3V3: "3.3V", UNO_RESET: "RESET", 0: "D0 / RX", 1: "D1 / TX",
    11: "D11 / MOSI", 12: "D12 / MISO", 13: "D13 / SCK", 18: "A4 / SDA", 19: "A5 / SCL",
}
_UNO_POWER = (UNO_VIN, UNO_VCC, UNO_3V3, UNO_RESET, UNO_GROUND)  # on the left, where supplies come in
_REFERENCES = {"resistor": "R", "ldr": "R", "pot": "R", "led": "D", "rgbled": "D",
               **{diode.KIND: "D" for diode in DIODES}, **{capacitor.KIND: "C" for capacitor in CAPACITORS},
               "button": "SW", "slide-switch": "SW", "servo": "M", "servo-360": "M", "buzzer": "BZ", "buzzer-active": "BZ", "header-8": "J",
               **{part.KIND: "R" for part in RESISTIVE_SENSORS}, **{part.KIND: "Q" for part in TRANSISTORS},
               "inductor": "L", "transformer": "T", "light-bulb": "LA", "photodiode": "D", "phototransistor": "Q", "usb-cable": "JP",
               **{part.KIND: "SW" for part in (*DIP_SWITCHES, *KEYPADS)}, "tilt": "SW", **{part.KIND: "D" for part in NEOPIXELS},
               **{part.KIND: "M" for part in (*MOTORS, VibrationMotorPart, StepperPart, StepperSetPart)}, **{part.KIND: "K" for part in (*RELAYS, *BARE_RELAYS)},
               **{part.KIND: "BT" for part in BATTERIES}, FunctionGeneratorPart.KIND: "V",
               **{supply.KIND: "V" for supply in SUPPLIES}}


@lru_cache(maxsize=64)
def _symbol_svg(name, ink):
    try:
        svg = (_SYMBOL_ART / f"{name}.svg").read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    # Recolor black strokes and inherited fills while keeping the artwork vector in PDFs.
    svg = svg.replace("<svg ", f'<svg fill="{ink}" ', 1).replace('stroke="#000"', f'stroke="{ink}"')
    renderer = QSvgRenderer(svg.encode("utf-8"))
    return renderer if renderer.isValid() else None


def _paint_ground(painter, x, y, ink):
    if (svg := _symbol_svg("Ground-COM-General", ink.name())) is not None:
        svg.render(painter, QRectF(x - GROUND_SIZE / 2, y, GROUND_SIZE, GROUND_SIZE))
        return
    painter.setPen(QPen(ink, 1.5))
    for row, width in enumerate((7, 4, 1)):
        painter.drawLine(QPointF(x - width, y + 3 * row), QPointF(x + width, y + 3 * row))


def _paint_transformer(painter, ink, winds):
    """Two windings with their dots, the one for the lower voltage with fewer turns, and between them the lines of the core:
    none for air, one for iron, two for sheets of iron, and two dashed ones for ferrite. An autotransformer has one winding
    with a tap."""
    kind, core, inverted = winds
    top, bottom, bumps = TRANSFORMER.top(), TRANSFORMER.bottom(), 4
    high = (bottom - top) / bumps

    def winding(x, way, start, end, turns=bumps):
        """Its turns bulge this way, and its ends lead to these edges."""
        path = QPainterPath(QPointF(start, top))
        path.lineTo(x, top)
        first = -turns * high / 2
        path.lineTo(x, first)
        for number in range(turns):
            path.arcTo(QRectF(x - high / 2, first + number * high, high, high), 90, -180 * way)
        path.lineTo(x, bottom)
        path.lineTo(end, bottom)
        painter.drawPath(path)

    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(ink, 1.5))
    middle, left, right = 0.0, TRANSFORMER.left(), TRANSFORMER.right()
    if kind.startswith("tap "):
        way = 1 if kind == "tap right" else -1  # the side of its tap. The core is on the other one
        winding(0, way, -way * right, left)
        painter.drawLine(QPointF(0, 0), QPointF(way * right, 0))
        middle = -way * 9.0
    else:
        winding(-13, 1, left, left, 2 if kind == "up" else bumps)
        winding(13, -1, right, right, 2 if kind == "down" else bumps)
        if kind == "tapped":
            painter.drawLine(QPointF(13, 0), QPointF(right, 0))
        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(ink)
        for x, low in ((-18, False), (18, inverted)):
            painter.drawEllipse(QPointF(x, (bottom - 6) if low else (top + 6)), 1.9, 1.9)
        painter.restore()
    if core != "Air":
        pen = QPen(ink, 1.5)
        if core == "Ferrite":
            pen.setDashPattern((3, 2))
        painter.setPen(pen)
        for x in (0.0,) if core == "Iron" else (-2.2, 2.2):
            painter.drawLine(QPointF(middle + x, top + 1), QPointF(middle + x, bottom - 1))


def _flag_font():
    font = QFont()
    font.setPixelSize(9)
    font.setWeight(QFont.Weight.DemiBold)
    return font


@lru_cache(maxsize=256)
def _flag_width(label):
    return QFontMetricsF(_flag_font()).horizontalAdvance(label)


def _way_out(points) -> tuple[int, int]:
    """The direction in which a wire ends."""
    (ax, ay), (bx, by) = points[-2:]
    return (bx > ax) - (bx < ax), (by > ay) - (by < ay)


@lru_cache(maxsize=4096)
def _mark_rect_at(x, y, dx, dy, reach, half):
    return QRectF(QPointF(x - (half if dy else 0), y - (half if dx else 0)),
                  QPointF(x + (half if dy else dx * reach), y + (half if dx else dy * reach))).normalized()


_ALIGN = {1: Qt.AlignmentFlag.AlignLeft, -1: Qt.AlignmentFlag.AlignRight}


@contextmanager
def _along(painter, origin, toward):
    """Draw text along the line from `origin` toward a point, turned to read upward on vertical lines.

    Yields 1 when that direction runs with the text and -1 when it runs against it."""
    painter.save()
    painter.translate(origin)
    way = toward - origin
    vertical = abs(way.y()) > abs(way.x())
    if vertical:
        painter.rotate(-90)
    try:
        yield (1 if way.y() < 0 else -1) if vertical else (1 if way.x() > 0 else -1)
    finally:
        painter.restore()


def _beside(ahead, gap, width, top, height):
    return QRectF(gap if ahead > 0 else -gap - width, top, width, height)


@dataclass(frozen=True)
class _Pin:
    key: tuple
    label: str
    edge: QPointF
    direction: QPointF
    number: str = ""


@dataclass
class _Symbol:
    title: str
    kind: str
    body: QRectF
    pins: list[_Pin]
    position: QPointF = field(default_factory=QPointF)
    rotation: int = 0
    mirror: int = 1
    base_rotation: int = 0  # before anything turned it
    icsp_y: float | None = None
    uid: str = ""
    winds: tuple = ()  # of a transformer: its type, its core, and whether its dots are on opposite ends

    @property
    def ic(self):
        return self.kind.startswith("ic-")

    @property
    def boxed(self):
        return self.kind not in _LEAD_ART and self.kind not in SERVO_KINDS and not self.winds

    @property
    def headed(self):
        """Whether the title sits in a header strip inside the box."""
        return self.boxed and not self.ic and self.rotation == 0

    def title_align(self):
        if self.headed:
            return Qt.AlignmentFlag.AlignLeft
        if self.rotation % 180:
            return Qt.AlignmentFlag.AlignRight if self.position.x() < 0 else Qt.AlignmentFlag.AlignLeft
        return Qt.AlignmentFlag.AlignHCenter

    def transform(self):
        return QTransform().translate(self.position.x(), self.position.y()).rotate(self.rotation).scale(self.mirror, 1)

    @property
    def rect(self):
        return self.transform().mapRect(self.body)

    def title_rect(self):
        rect = self.rect
        if self.headed:
            return QRectF(rect.left() + 7, rect.top(), rect.width() - 14, HEADER)
        width = max(rect.width(), 142)
        if self.rotation % 180:
            width = 142
            x = rect.left() - width - 8 if self.position.x() < 0 else rect.right() + 8
            return QRectF(x, rect.center().y() - 9, width, 18)
        return QRectF(rect.center().x() - width / 2, rect.top() - 21, width, 18)

    def terminal(self, pin):
        transform = self.transform()
        length = 57 + pin.edge.x() if self.kind in SERVO_KINDS else PIN_LENGTH
        edge = transform.map(pin.edge)
        point = transform.map(pin.edge + pin.direction * length)
        return edge, point


def _boxed_symbol(title, kind, left, right, width, *, icsp_start=None):
    header = 0 if kind.startswith("ic-") else HEADER
    height = header + max(len(left), len(right)) * PITCH + 8
    rect = QRectF(-width / 2, -height / 2, width, height)
    pins = []
    for side, rows in ((-1, left), (1, right)):
        for row, record in enumerate(rows):
            if record is not None:
                key, label, number = record
                edge = QPointF(side * width / 2, rect.top() + header + (row + .8) * PITCH)
                pins.append(_Pin(key, label, edge, QPointF(side, 0), number))
    icsp_y = rect.top() + header + (icsp_start - .2) * PITCH if icsp_start is not None else None
    return _Symbol(title, kind, rect, pins, icsp_y=icsp_y)


def _board_symbol(board):
    uid = board.uid
    if board.esp or board.buttons:
        seen = set()
        rows = ([], [])
        for pad in board.pads():
            if pad.terminal in seen:
                continue
            seen.add(pad.terminal)
            rows[pad.pos.x() > board.width() / 2].append(
                ((MCU, board_pin(uid, pad.terminal)), pad.label.replace("LED column ", "COL"), ""))
        return _boxed_symbol(board.title, "board", *rows, 196 if board.buttons else 172)

    if board.chip:
        rows = [[((MCU, board_pin(uid, pad.terminal)), pad.label.split(" · ")[1], pad.label.split(" · ")[0])
                 for pad in board.pads() if (pad.pos.y() > 30) == left] for left in (True, False)]
        return _boxed_symbol(board.title, "board", *rows, 132)

    def header(pins):
        return [((MCU, board_pin(uid, pin)), _PIN_LABELS.get(pin, BOARD_PINS[pin].name if pin in BOARD_PINS else pin), "")
                for pin in pins]

    icsp = [((MCU, board_pin(uid, f"ICSP{number}")), label, str(number))
            for number, (label, _) in enumerate(board.ICSP_PINS, 1)]
    power = header(_UNO_POWER)
    return _boxed_symbol(board.title, "uno", [*power, None, None, *icsp], header(BOARD_PINS), 156, icsp_start=len(power) + 2)


def _device_symbol(part, reference):
    kind = "battery-9v" if isinstance(part, PenlightPart) and part.count > 1 and not part.parallel else part.KIND  # drawn as several cells
    if isinstance(part, LogicIC):
        pads = [((part.id, f"NC{number}" if label == "NC" else part.terminal_name(number)), label, str(number))
                for number, label in enumerate(part.MODEL.pins, 1)]
        half = len(pads) // 2
        model = part.MODEL.asset.rsplit("_", 1)[-1]
        return _boxed_symbol(f"{reference} · {model}", kind, pads[:half], pads[half:][::-1], 116)
    if isinstance(part, Regulator):
        pads = {pin: ((part.id, pin), label, str(number)) for number, (pin, label) in enumerate(part.PINS, 1)}
        return _boxed_symbol(f"{reference} · {part.LABEL.partition(' ')[0]}", "ic-regulator", [pads["VCC"], pads["GND"]], [pads["V+"]], 90)
    if isinstance(part, Lm317Part):
        pads = {pin: ((part.id, pin), label, str(number)) for number, (pin, label) in enumerate(part.PINS, 1)}
        return _boxed_symbol(f"{reference} · LM317", "ic-regulator", [pads["IN"], pads["ADJ"]], [pads["OUT"]], 90)
    name = part.spec().partition(",")[0] if isinstance(part, (ResistorPart, InductorPart, TransformerPart, *BATTERIES, *CAPACITORS)) else part.LABEL
    title = f"{reference} · {name}"
    if kind in SERVO_KINDS:
        pins = []
        for pin, y in zip(("SIG", "VCC", "GND"), (-12, 0, 12)):
            x = -(SERVO_SIZE ** 2 - y ** 2) ** .5
            pins.append(_Pin((part.id, pin), pin, QPointF(x, y), QPointF(-1, 0)))
        size = SERVO_SIZE
        return _Symbol(title, kind, QRectF(-size, -size, size * 2, size * 2), pins)
    if isinstance(part, TransformerPart):
        x, y = TRANSFORMER.right(), TRANSFORMER.bottom()
        spots = {"P1": (-x, -y), "P2": (-x, y), "S1": (x, -y), "CT": (x, 0), "S2": (x, y)}
        if part.shares:  # its tap is where the lower voltage is
            spots["S1" if part.ratio >= 1 else "P1"] = (x if part.ratio >= 1 else -x, 0)
        pins = [_Pin((part.id, key), key, QPointF(*spots[key]), QPointF(1 if spots[key][0] > 0 else -1, 0), info["label"].split(" ")[0])
                for key, info in part.terminals().items()]
        kinds = ("tap left" if part.ratio < 1 else "tap right") if part.shares else "tapped" if part.tapped else (
            "down" if part.ratio > 1 else "up" if part.ratio < 1 else "two")
        return _Symbol(title, kind, TRANSFORMER.adjusted(0, -10, 0, 10), pins, winds=(kinds, part.props["core"], part.inverted))
    if kind in _LEAD_ART:
        half = SYMBOL_SIZE / 2
        keys = part.terminals()
        if (leads := _LEADS.get(kind)) is not None:
            pins = [_Pin((part.id, key), key, QPointF(x, y) * half, QPointF(0, y) if abs(y) == 1 else QPointF(x, 0))
                    for key, (x, y) in leads.items()]
            return _Symbol(title, kind, QRectF(-half, -half, SYMBOL_SIZE, SYMBOL_SIZE), pins)
        if kind == "pot":
            keys = ("VCC", "GND", "W")
        elif part.GIVES or getattr(part, "POLARIZED", False):
            keys = reversed(keys)  # the symbol has its plus on the right
        elif kind == "button":
            # Both legs of a side are one contact, so the symbol shows the one that has a wire.
            wired = part.hub.wired if part.hub is not None else ()
            keys = [second if (part.id, second) in wired and (part.id, first) not in wired else first
                    for first, second in (("P", "P2"), ("C", "C2"))[:1 if part.grounded else 2]]
        pins = [_Pin((part.id, key), key, direction * half, direction)
                for key, direction in zip(keys, (QPointF(-1, 0), QPointF(1, 0), QPointF(0, 1)))]
        return _Symbol(title, kind, QRectF(-half, -half, SYMBOL_SIZE, SYMBOL_SIZE), pins,
                       rotation=90 if kind == "button" else 0, base_rotation=90 if kind == "button" else 0)
    if isinstance(part, (*RELAYS, *BARE_RELAYS, SevenSegmentPart, StepperDriverPart, *DIP_SWITCHES, *KEYPADS)):  # its contacts are on the other side
        sides = [], []
        contacts = ("B",) if isinstance(part, DIP_SWITCHES) else ("C",) if isinstance(part, KEYPADS) else ("NO", "COM", "NC") if kind != "uln2003" else ("A", "B", "C", "D")
        for key in part.terminals():
            sides[key.startswith(contacts)].append(((part.id, key), key, ""))
        return _boxed_symbol(title, kind, *sides, max(138, 20 + QFontMetricsF(QFont()).horizontalAdvance(title)))
    names = {"V+": "VCC"} if kind == "usb-cable" else {}
    width = max(138, 20 + QFontMetricsF(QFont()).horizontalAdvance(title)) if names else 138
    return _boxed_symbol(title, kind, [((part.id, key), names.get(key, key), "") for key in part.terminals()], [], width)


def references(circuit) -> dict[str, str]:
    """What the schematic calls each board and part, such as U1, R2 and D1. A breadboard has no symbol and no number."""
    names = {uid: board.reference for uid, board in circuit.boards.items()}
    counts = Counter({"U": max((int(name[1:]) for name in names.values()), default=0)})
    for uid, item in circuit.part_items.items():
        if not isinstance(item.part, BreadboardPart) and not item.part.ONLY_WORDS:
            prefix = _REFERENCES.get(item.part.KIND, "U")
            counts[prefix] += 1
            names[uid] = f"{prefix}{counts[prefix]}"
    return names


def drawn_from(circuit, terminal_nets):
    """Everything in the circuit that the schematic shows. Where things lie on the map is not part of it."""
    return ([(uid, board.board_key) for uid, board in circuit.boards.items()],
            [(uid, item.part.serialize()) for uid, item in circuit.part_items.items()],
            [(uid, ends, circuit.wire_items[uid].color_override) for uid, ends in circuit.wire_signatures.items()],
            [*circuit._joints], terminal_nets, circuit.schematic_layout)


class CircuitSchematic:
    def __init__(self, circuit, terminal_nets, layout=None):
        boards = [_board_symbol(board) for board in circuit.boards.values()]
        for uid, symbol in zip(circuit.boards, boards):
            symbol.uid = uid
        parts = [item.part for item in circuit.part_items.values()  # nothing joins a wireless part to the drawing
                 if item.part.terminals() and not isinstance(item.part, (BreadboardPart, *WIRELESS))]
        devices, names = [], references(circuit)
        for part in parts:
            devices.append(_device_symbol(part, names[part.id]))
            devices[-1].uid = part.id
        self.symbols = boards + devices
        visible_pins = {pin.key for symbol in self.symbols for pin in symbol.pins}
        grouped = defaultdict(set)
        colors = defaultdict(set)
        direct = defaultdict(set)
        # A pin in a breadboard is connected just as one with a wire.
        for uid, ends in (*circuit.wire_signatures.items(), *((None, joint) for joint in circuit._joints)):
            attachments = []
            for end in ends:
                engine_pin = circuit._to_engine(end)
                endpoint = (MCU, board_pin(*end)) if end[0] in circuit.boards and end[1].startswith("ICSP") else engine_pin
                if (net := terminal_nets.get(engine_pin)) is None:
                    continue
                if endpoint in visible_pins:
                    grouped[str(net)].add(endpoint)
                    attachments.append(endpoint)
                if uid is not None and (color := circuit.wire_items[uid].color_override) is not None:
                    colors[str(net)].add(color.name())
            if len(attachments) == 2:
                a, b = attachments
                direct[a].add(b)
                direct[b].add(a)

        # Visit pins in symbol order so a rebuild has the same layout and routes.
        self.nets = {net: [] for net, ends in grouped.items() if len(ends) > 1}
        self.pin_nets = {key: net for net, ends in grouped.items() if net in self.nets for key in ends}
        ground_pins = [(MCU, board_pin(uid, UNO_GROUND)) for uid in circuit.boards]
        ground_pins.extend((part.id, "GND") for part in parts
                           if isinstance(part, (*SUPPLIES, Regulator, FunctionGeneratorPart, *BATTERIES)) and getattr(part, "grounded", True))
        self.ground_nets = {str(terminal_nets[pin]) for pin in ground_pins if pin in terminal_nets} & self.nets.keys()
        supply_pins = [(MCU, board_pin(uid, pin)) for uid in circuit.boards for pin in (UNO_VIN, UNO_VCC, UNO_3V3)]
        supply_pins.extend((part.id, next(iter(part.terminals()))) for part in parts if part.GIVES)
        supply_pins.extend((part.id, "V+") for part in parts if isinstance(part, Regulator))
        supply_pins.extend((part.id, "OUT") for part in parts if isinstance(part, Lm317Part))
        supply_nets = self.ground_nets | {str(terminal_nets[pin]) for pin in supply_pins if pin in terminal_nets}
        self._supply_nets = supply_nets
        # Only one net can have the ground sign without a wire: a supply that is not joined to the board has its own ground.
        self._ground = max(self.ground_nets, key=lambda net: (any(self.pin_nets.get(pin) == net for pin in ground_pins[:len(circuit.boards)]),
                                                              len(grouped[net]), net), default=None)
        givers = {part.id for part in parts if part.GIVES or isinstance(part, (*SUPPLIES, Regulator, Lm317Part, *BATTERIES))}
        Layout(boards, devices, self.pin_nets, supply_nets, {self._ground}, direct, givers).arrange()
        self._by_uid = {symbol.uid: symbol for symbol in self.symbols}
        for symbol in self.symbols:
            for pin in symbol.pins:
                if (net := self.pin_nets.get(pin.key)) is not None:
                    self.nets[net].append(pin.key)
        self.names = {}
        self.colors = {net: values.pop() for net, values in colors.items() if len(values) == 1}
        self.trees = {}
        self._steps = iter(range(SEARCH_STEPS))
        self._crowded = sum(map(len, self.nets.values())) >= CROWDED
        self._live = False  # a drag in progress compares fewer routes to keep up with the pointer
        self.arranged = layout is not None
        if layout is not None:
            self._place_saved(layout["symbols"])
        self._measure()
        for index, (net, ends) in enumerate(self.nets.items()):
            board_labels = [self.pins[endpoint][1] for endpoint in ends if endpoint[0] == MCU]
            source = next((f"{names[uid]} {_SHORT.get(pin, pin)}" for uid, pin in ends if uid in givers), None) if net in supply_nets else None
            self.names[net] = "GND" if net in self.ground_nets else " / ".join(board_labels) or source or f"Net {index + 1}"
        self._name_flags(names)
        if layout is not None:
            self._restore_trees(layout["nets"])
        self._route_order = sorted(self.nets, key=lambda net: (net in supply_nets, len(self.nets[net])))
        laid = [net for net in self._route_order if net not in self.trees]
        for net in laid:
            self.trees[net] = self._route(net)
        self._untangle(laid, rounds=2)
        self._finish()
        self.status = f"{len(self.symbols)} components · {len(self.nets)} nets"
        self.notes = ()

    # ── geometry ─────────────────────────────────────────────────────────────
    def _name_flags(self, names):
        """The short name on the marks of each net that brings power. No two nets share one."""
        self._flags = {}
        for net in self.nets:
            if net in self._supply_nets and net != self._ground:
                pin = next((pin for pin in self.nets[net] if pin[0] == MCU), None)
                label = self.pins[pin][1].partition(" · ")[2] or self.pins[pin][1] if pin else self.names[net]
                if label == "GND" or label in self._flags.values():
                    pin = pin or min(self.nets[net], key=lambda key: key[1] != "GND")
                    owner = next(symbol.uid for symbol in self.symbols for own in symbol.pins if own.key == pin)
                    label = f"{names[owner]} {label}"
                while label in self._flags.values():
                    label += "'"
                self._flags[net] = label

    def _mark(self, net, pin, others):
        """The short wire from a pin to a mark of its own: a ground sign, or the name of its supply."""
        tip, exit = self._anchors[pin]
        if net == self._ground and tip[1] == exit[1]:
            x, y = exit
            spot = x - GROUND_SIZE / 2, y + 1, x + GROUND_SIZE / 2, y + MARK_DROP + GROUND_SIZE
            wires = [*others, *(pair for own, pair in self._stubs.items() if own != pin)]
            if not any(left < spot[2] and right > spot[0] and top < spot[3] and low > spot[1]
                       for left, top, right, low in (*self._bodies, *self._marks_of(net, pin))) \
                    and not any(blocked(a, b, [spot]) for a, b in wires):
                return [tip, exit, (x, y + MARK_DROP)]
        return [tip, exit]

    def _mark_rect(self, net, points):
        """What the mark at the end of this wire covers."""
        (x, y), (dx, dy) = points[-1], _way_out(points)
        reach, half = (GROUND_SIZE * .8, GROUND_SIZE / 2) if net == self._ground else (
            _flag_width(self._flags[net]) + 14, FLAG_HEIGHT / 2)
        return _mark_rect_at(x, y, dx, dy, reach, half)

    def _marks_of(self, without=None, pin=None):
        """The room that marks take, which no other wire may run through. A net that is still to be drawn may need all of its marks."""
        marks = [(net, link.pin, link.points) for net, tree in self.trees.items() for link in tree.links if link.mark]
        marks += [(net, own, self._anchors[own]) for net in self._flags.keys() | {self._ground} - {None} if net not in self.trees
                  for own in self.nets[net]]
        return [self._mark_rect(net, points).getCoords() for net, own, points in marks
                if net != without or pin is not None and own != pin]

    def _measure(self):
        """Refresh pin positions and obstacles after symbols move."""
        self.pins = {}
        self._anchors = {}
        self._stubs = {}
        self._bodies = []
        for symbol in self.symbols:
            left, top, right, bottom = symbol.rect.getCoords()
            for pin in symbol.pins:
                edge, point = symbol.terminal(pin)
                # Leave room for unconnected pin circles and pin numbers beside routed traces.
                lead = point - edge
                exit = point + lead * (LEAD / lead.manhattanLength())
                label = f"{pin.number} · {pin.label}" if pin.number else pin.label
                self.pins[pin.key] = point.toTuple(), label
                self._anchors[pin.key] = point.toTuple(), exit.toTuple()
                self._stubs[pin.key] = edge.toTuple(), point.toTuple()
                left, top = min(left, exit.x() + 4), min(top, exit.y() + 4)
                right, bottom = max(right, exit.x() - 4), max(bottom, exit.y() - 4)
            if symbol.kind == "button" and len(symbol.pins) == 1:  # its other contact ends in a ground sign
                sign = symbol.transform().mapRect(QRectF(symbol.body.right(), -GROUND_SIZE / 2, GROUND_SIZE, GROUND_SIZE)).getCoords()
                left, top, right, bottom = min(left, sign[0]), min(top, sign[1]), max(right, sign[2]), max(bottom, sign[3])
            self._bodies.append((left, top, right, bottom))
            if not symbol.headed:
                self._bodies.append(symbol.title_rect().getCoords())

    def _finish(self):
        """Rebuild everything that is painted from the current symbols and wire trees."""
        self.bounds = QRectF()
        for symbol in self.symbols:
            self.bounds = self.bounds.united(symbol.rect).united(symbol.title_rect())
            if symbol.kind == "button":
                self.bounds = self.bounds.united(symbol.rect.adjusted(-GROUND_SIZE, -GROUND_SIZE, GROUND_SIZE, GROUND_SIZE))
        for (x, y), _ in self.pins.values():
            self.bounds = self.bounds.united(QRectF(x - 3, y - 3, 6, 6))
        self.segments = []
        self.handles = []
        self.junctions = []
        self.grounds = []
        self.marks = []
        for net, tree in self.trees.items():
            for index, link in enumerate(tree.links):
                for row, (a, b) in enumerate(zip(link.points, link.points[1:])):
                    self.segments.append(Segment(a, b, net, link.pin if not row else None))
                    self.handles.append((net, index, row))
            runs = tree.segments()
            self.marks.extend((net, link.points[-1], _way_out(link.points)) for link in tree.links if link.mark)
            for link in tree.links:
                if link.mark:
                    self.bounds = self.bounds.united(self._mark_rect(net, link.points))
            if net in self.ground_nets and not tree.marked:
                tree.ground = self._ground_spot(tree, runs)
                if tree.ground is not None:
                    x, y = tree.ground
                    self.grounds.append((x, y + 12, net))
                    self.segments.append(Segment((x, y), (x, y + 12), net, None))
                    self.handles.append(None)
                    self.bounds = self.bounds.united(QRectF(x - GROUND_SIZE / 2, y + 12, GROUND_SIZE, GROUND_SIZE))
                    runs = [*runs, ((x, y), (x, y + 12))]
            stubs = [self._stubs[pin] for pin in self.nets[net]]
            self.junctions.extend((x, y, net) for x, y in dots([*runs, *stubs]))
        for edge in self.segments:
            for x, y in (edge.start, edge.end):
                self.bounds = self.bounds.united(QRectF(x - 4, y - 6, 8, 12))
        self.bounds.adjust(-14, -12, 14, 12)
        # The line at each pin is a piece of its wire, so a hop goes over that too.
        stubs = [Segment(*self._stubs[pin], net, None) for net, pins in self.nets.items() for pin in pins]
        self.upright, _, self.across = _trace_paths([*self.segments, *stubs])

    def _others(self, net):
        return [pair for other, tree in self.trees.items() if other != net for pair in tree.segments()]

    def _route(self, net):
        """Lay out one net from scratch, joining the nearest pin first."""
        first, *pending = self.nets[net]
        others = self._others(net)
        tree = Tree(first)
        if net in self._supply_nets and not self._extend(tree, pending, others, whole=True):
            # Wires for power all over the drawing hide the signals, so its pieces get marks instead.
            tree = Tree(first, [Link(first, self._mark(net, first, others), mark=True)])
        joined = {link.pin for link in tree.links}
        self._extend(tree, [pin for pin in pending if pin not in joined], others)
        return tree

    def _extend(self, tree, pending, others, *, whole=False):
        """Join these pins to the net. With `whole`, stop and say False where one of them would rather have a mark."""
        net = self.pin_nets[tree.root]

        def gap(pin, runs):
            x, y = self._anchors[pin][-1]
            return min(abs(px - x) + abs(py - y) for px, py in (project_on_segment(a, b, (x, y)) for a, b in runs))

        runs = tree.segments()
        distances = {pin: gap(pin, runs or [(self._anchors[tree.root][-1],) * 2]) for pin in pending}
        while distances:
            pin = min(distances, key=distances.get)
            distance = distances.pop(pin)
            points = None
            if net not in self._supply_nets or distance <= NEAR:
                points = self._auto_link(pin, tree, runs, others)
            added = []
            if net in self._supply_nets and (points is None or length(points) > FAR or crossings(points, others)
                                             or any(blocked(a, b, self._bodies) for a, b in zip(points[1:], points[2:]))):
                if whole:
                    return False
                if not tree.marked:
                    root = self._mark(net, tree.root, others)
                    tree.links.insert(0, Link(tree.root, root, mark=True))
                    added.extend(zip(root, root[1:]))
                points = self._mark(net, pin, others)
                tree.links.append(Link(pin, points, mark=True))
            else:
                tree.links.append(Link(pin, points))
            added.extend(zip(points, points[1:]))
            if added:
                for other in distances:
                    nearest = gap(other, added)
                    distances[other] = min(distances[other], nearest) if runs else nearest
                runs = tree.segments()
        return True

    def _auto_link(self, pin, tree, runs, others, choices=CHOICES):
        net = self.pin_nets[pin]
        bodies = [*self._bodies, *self._marks_of(net)]
        if net == self._ground:  # a wire may go on behind the name of its net, but not through a ground sign
            bodies += [self._mark_rect(net, link.points).getCoords() for link in tree.links if link.mark]
        if runs:
            return join(self._anchors[pin], runs, bodies, others, 2 if self._live or self._crowded else choices, self._steps)
        return route_wire(self._anchors[pin], self._anchors[tree.root], bodies, others, separate_tracks=True, steps=self._steps)

    def _ground_spot(self, tree, runs):
        """Keep the ground mark where it was while its wire is still there, or find it a free place."""
        def free(x, y):
            bottom = y + 12
            return not any(left < x + GROUND_SIZE / 2 and right > x - GROUND_SIZE / 2
                           and top < bottom + GROUND_SIZE and low > y for left, top, right, low in self._bodies)

        def crossings(x, y):
            return sum(a != b and min(a[0], b[0]) - 9 < x < max(a[0], b[0]) + 9 and y + 1 < max(a[1], b[1])
                       and min(a[1], b[1]) < y + 12 + GROUND_SIZE for a, b in everything)

        if tree.ground is not None and on_tree(runs, tree.ground) and free(*tree.ground):
            return tree.ground
        everything = [pair for other in self.trees.values() for pair in other.segments()]
        spots = {point for link in tree.links for point in link.points[1:-1]}
        spots.update(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) for link in tree.links
                     for a, b in zip(link.points[1:-1], link.points[2:]))
        spots = [spot for spot in spots if free(*spot)]
        return min(spots, key=lambda spot: (crossings(*spot), -spot[1], spot[0]), default=None)

    # ── editing ──────────────────────────────────────────────────────────────
    def symbol(self, uid):
        return self._by_uid.get(uid)

    def state(self):
        """A copy of the arrangement, used to preview and cancel a drag."""
        return ({uid: (QPointF(symbol.position), symbol.rotation, symbol.mirror) for uid, symbol in self._by_uid.items()},
                {net: tree.copy() for net, tree in self.trees.items()})

    def restore(self, state, *, finish=True):
        symbols, trees = state
        for uid, (position, rotation, mirror) in symbols.items():
            symbol = self._by_uid[uid]
            symbol.position, symbol.rotation, symbol.mirror = QPointF(position), rotation, mirror
        self.trees = {net: tree.copy() for net, tree in trees.items()}
        self._measure()
        if finish:
            self._finish()

    def _touching(self, uids):
        return {net for uid in uids for pin in self._by_uid[uid].pins if (net := self.pin_nets.get(pin.key)) is not None}

    def settle(self, uids, *, clear=False, live=False):
        """Reconnect the wires of symbols that moved. Each keeps its shape as long as that is no worse than another way.
        `clear` also moves other automatic wires that are in the way now."""
        self._live = live
        self._steps = iter(range(SEARCH_STEPS))
        nets = [net for net in self._route_order if net in self._touching(uids)]
        before = {net: self._trouble(self.trees[net], self._others(net))[0] for net in nets if self.trees[net].manual and not live}
        self._measure()
        for net in nets:
            self._adapt(net, self.trees[net])
        if not live:
            for net in before:
                self._free(net, before[net])
            self._untangle(nets, uids if clear else ())
        self.arranged = True
        self._finish()

    def _trouble(self, tree, others, only=None, bodies=None):
        """How hard the wires of a net, or one of them, are to follow: (what lies on something else, everything as one number)."""
        if bodies is None:
            bodies = [*self._bodies, *self._marks_of(self.pin_nets[tree.root])]
        lies = total = 0
        links = enumerate(tree.links) if only is None else ((only, tree.links[only]),)
        for index, link in links:
            runs = link.points
            inner = runs[1:-1] if tree.ends_at_root(index) else runs[1:]  # beside its pins it runs in their own room
            lies += overlaps(runs, others) + any(blocked(a, b, bodies) for a, b in zip(inner, inner[1:]))
            total += CROSSES * crossings(runs, others) + BENDS * len(runs) + length(runs)
        return lies, LIES * lies + total

    def _free(self, net, before):
        """Lay the hand-made wires of a net anew that got onto something with this move."""
        tree, others = self.trees[net], self._others(net)
        if self._trouble(tree, others)[0] <= before:
            return
        for index, link in enumerate(tree.links):
            if link.manual and self._trouble(Tree(tree.root, [link]), others)[0]:
                link.points, link.manual = self._auto_link(link.pin, tree, tree.segments(index), others), False
                self._adapt(net, tree)

    def _gains(self, net):
        """How much shorter and clearer each wire of a net could be at best. Those for power go together, because marks may do instead."""
        tree = self.trees[net]
        if tree.manual:
            return {}
        others = self._others(net)
        bodies = [*self._bodies, *self._marks_of(net)]
        found = {(net, index): self._trouble(tree, others, index, bodies)[1] - length([link.points[0], link.points[-1]]) - 2 * BENDS
                 for index, link in enumerate(tree.links) if not link.mark}
        return {(net, None): sum(found.values())} if net in self._supply_nets and found else found

    def _untangle(self, nets, uids=(), rounds=1):
        """Lay automatic wires anew where that makes the drawing clearly easier to read: these nets, those under a symbol that moved,
        and then whatever they cross. The one with the most to gain goes first, and only some are tried, because each takes time."""
        nets = {*nets, *(net for net in self.trees if uids and self._collides(self.trees[net], uids))}
        gains = {wire: gain for net in self._route_order if net in nets for wire, gain in self._gains(net).items()}
        size = sum(len(link.points) for tree in self.trees.values() for link in tree.links)
        for _ in range(rounds * max(3, min(TRIES, WORK // max(1, size)))):
            wire = max(gains, key=gains.get, default=None)
            if wire is None or gains[wire] <= WORTH:
                return
            del gains[wire]
            net, index = wire
            tree, others = self.trees[net], self._others(net)
            if index is None:
                fresh = self._route(net)
            else:
                fresh = tree.copy()
                fresh.links[index].points = self._auto_link(fresh.links[index].pin, fresh, fresh.segments(index), others, 3)
                self._adapt(net, fresh)
            if self._trouble(fresh, others)[1] + WORTH >= self._trouble(tree, others)[1]:
                continue
            fresh.ground = tree.ground
            self.trees[net] = fresh
            runs = [run for before, after in zip(tree.links, fresh.links) if before.points != after.points
                    for link in (before, after) for run in zip(link.points, link.points[1:])]
            for other in self._route_order:
                if other != net and self._touches(self.trees[other], runs):
                    gains |= self._gains(other)

    @staticmethod
    def _touches(tree, runs):
        return any(crossings(link.points, runs) or overlaps(link.points, runs) for link in tree.links)

    def _collides(self, tree, uids):
        bodies = []
        for uid in uids:
            symbol = self._by_uid[uid]
            bodies.append(symbol.rect.getCoords())
            if not symbol.headed:
                bodies.append(symbol.title_rect().getCoords())
        return any(blocked(a, b, bodies) for a, b in tree.segments())

    def _adapt(self, net, tree):
        """Keep hand-placed runs while their pins move, and route a link again only when it can no longer reach."""
        others = None
        for index, link in enumerate(tree.links):
            if link.mark:
                link.points = self._mark(net, link.pin, self._others(net))
                continue
            points = follow(link.points, self._anchors[link.pin])
            if points is not None and tree.ends_at_root(index):
                points = follow(points[::-1], self._anchors[tree.root])
                points = points and points[::-1]
            elif points is not None:
                points = attach(points, tree.segments(index))
            if points is None or len(points) < 2:
                others = self._others(net) if others is None else others
                points = self._auto_link(link.pin, tree, tree.segments(index), others)
                link.manual = False
            link.points = points

    def aligned(self, uid, position):
        """Snap a dragged symbol to the grid, or level with the pin it connects to when that is close."""
        symbol = self._by_uid[uid]
        x, y = (round(value / SNAP) * SNAP for value in position.toTuple())
        best = [SNAP - 1, SNAP - 1]
        symbol.position = QPointF(position)
        for pin in symbol.pins:
            if (net := self.pin_nets.get(pin.key)) is None:
                continue
            edge, point = symbol.terminal(pin)
            for other in self.nets[net]:
                if any(own.key == other for own in symbol.pins):
                    continue
                (tx, ty), (ex, ey) = self._anchors[other]
                for axis, gap in ((0, tx - point.x()), (1, ty - point.y())):
                    # Level pins only help when both leads run along the same direction.
                    straight = (point.y() == edge.y() and ty == ey) if axis else (point.x() == edge.x() and tx == ex)
                    if straight and abs(gap) < best[axis]:
                        best[axis] = abs(gap)
                        if axis:
                            y = position.y() + gap
                        else:
                            x = position.x() + gap
        symbol.position = QPointF(x, y)

    def turn(self, uid, *, rotation=0, mirror=False):
        symbol = self._by_uid[uid]
        if mirror:
            symbol.mirror = -symbol.mirror
        symbol.rotation = (symbol.rotation + rotation) % 360
        self.settle((uid,), clear=True)

    def drag_wire(self, net, index, row, delta):
        tree = self.trees[net]
        link = tree.links[index]
        if link.mark:
            return  # it goes with its pin
        others = self._others(net)
        routes = [shift(link.points, row, (delta[0] + step, delta[1] + step), tree.segments(index),
                        self._anchors[link.pin], self._anchors[tree.root] if tree.ends_at_root(index) else None)
                  for step in (0, 5, -5, 10, -10, 15, -15)]
        link.points = next((route for route in routes if not overlaps(route[1:-1], others)), routes[0])
        link.manual = True
        self._adapt(net, tree)
        self.arranged = True
        self._finish()

    def make_way(self, net):
        """Lay the automatic wires anew that a wire dragged by hand got in the way of."""
        self._steps = iter(range(SEARCH_STEPS))
        runs = self.trees[net].segments()
        self._untangle([other for other in self._route_order if other != net and self._touches(self.trees[other], runs)])
        self._finish()

    def reroute(self, net):
        self._steps = iter(range(SEARCH_STEPS))
        self.trees[net] = self._route(net)
        self.arranged = True
        self._finish()

    def lead(self, pin, places):
        """Lead the wire of a pin through ``places``. False when the pin has no wire of its own, because its net
        starts there and every other pin runs to it."""
        net = self.pin_nets[pin]
        tree = self.trees[net]
        if pin == tree.root and len(tree.links) == 1:  # one wire between two pins, told from its other end
            pin, places = tree.links[0].pin, places[::-1]
        index = next((index for index, link in enumerate(tree.links) if link.pin == pin), None)
        if index is None or not index and tree.links[0].mark:
            return False
        tree.links[index].mark = False  # a wire that is led by hand takes the place of a mark
        if not tree.ends_at_root(index):
            runs = tree.segments(index)
            x, y = places[-1]
            end = (min((project_on_segment(a, b, (x, y)) for a, b in runs), key=lambda spot: hypot(spot[0] - x, spot[1] - y)),)
        else:
            end = self._anchors[tree.root]
        points = route_via(self._anchors[pin], end, places)
        tree.links[index].points = points if tree.ends_at_root(index) else trim(points, tree.segments(index))
        tree.links[index].manual = True
        self._adapt(net, tree)
        self.arranged = True
        self._finish()
        return True

    def problems(self) -> list[str]:
        """What makes the drawing hard to read: things that lie on each other, and wires that cross."""
        found = []
        areas = [(symbol.uid, symbol.rect, symbol.rect.united(symbol.title_rect())) for symbol in self.symbols]
        for index, (uid, _, area) in enumerate(areas):
            found += [f"{uid} and {other} overlap" for other, _, there in areas[index + 1:] if area.intersects(there)]
        nets = [(net, [*tree.segments(), *(self._stubs[pin] for pin in self.nets[net])]) for net, tree in self.trees.items()]
        for index, (net, runs) in enumerate(nets):
            found += [f"a wire of {self.names[net]} runs over {uid}" for uid, body, _ in areas
                      if any(blocked(a, b, [body.getCoords()]) for a, b in self.trees[net].segments())]
            for other, there in nets[index + 1:]:
                names = f"{self.names[net]} and {self.names[other]}"
                if any(overlaps(pair, there) for pair in runs):
                    found.append(f"wires of {names} lie on each other")
                for a, b in runs:
                    for c, d in there:
                        if (a[0] == b[0]) != (c[0] == d[0]):
                            (x, _), (_, y) = (a, c) if a[0] == b[0] else (c, a)
                            if (min(a[0], b[0], c[0], d[0]) < x < max(a[0], b[0], c[0], d[0])
                                    and min(a[1], b[1], c[1], d[1]) < y < max(a[1], b[1], c[1], d[1])
                                    and blocked(a, b, [(x - 1, y - 1, x + 1, y + 1)])
                                    and blocked(c, d, [(x - 1, y - 1, x + 1, y + 1)])):
                                found.append(f"{names} cross at {x:g},{y:g}")
        return found

    # ── saved arrangement ────────────────────────────────────────────────────
    def _reference(self, key):
        owner, pin = key
        if owner != MCU:
            return [owner, pin]
        return list(pin) if isinstance(pin, tuple) else [MCU, pin]

    def _key(self, reference):
        uid, pin = reference
        symbol = self._by_uid.get(uid)
        if symbol is None:
            return None
        return (MCU, board_pin(uid, pin)) if symbol.kind in ("uno", "board") else (uid, pin)

    def layout(self):
        nets = []
        for tree in self.trees.values():
            entry = {"root": self._reference(tree.root),
                     "links": [{"pin": self._reference(link.pin), "route": [list(point) for point in link.points],
                                "manual": link.manual, **({"mark": True} if link.mark else {})} for link in tree.links]}
            if tree.ground is not None:
                entry["ground"] = list(tree.ground)
            nets.append(entry)
        return {"symbols": {uid: {"position": list(symbol.position.toTuple()), "rotation": symbol.rotation,
                                  "mirrored": symbol.mirror < 0} for uid, symbol in self._by_uid.items()},
                "nets": nets}

    def _place_saved(self, saved):
        placed, added = [], []
        for symbol in self.symbols:
            if (entry := saved.get(symbol.uid)) is not None:
                symbol.position = QPointF(*entry["position"])
                symbol.rotation, symbol.mirror = entry["rotation"], -1 if entry["mirrored"] else 1
                placed.append(symbol)
            else:
                added.append(symbol)

        def room(symbol):
            return area(symbol).adjusted(-24, -12, 24, 12)

        # A new component moves away from whatever occupies its automatic place: down, or to the right where that would make
        # the drawing too tall.
        frame = bounds(placed)
        for symbol in added:
            start = QPointF(symbol.position)
            for aside in (False, True):
                symbol.position = QPointF(start)
                while (other := next((other for other in placed if room(other).intersects(room(symbol))), None)) is not None:
                    if aside:
                        symbol.position.setX(symbol.position.x() + room(other).right() - room(symbol).left() + 1)
                    else:
                        symbol.position.setY(symbol.position.y() + room(other).bottom() - room(symbol).top() + 1)
                whole = frame.united(area(symbol))
                if whole.width() >= LANDSCAPE * whole.height() or frame.top() <= area(symbol).top() and area(symbol).bottom() <= frame.bottom():
                    break
            frame = whole
            placed.append(symbol)

    def _restore_trees(self, saved):
        for entry in saved:
            root = self._key(entry["root"])
            net = self.pin_nets.get(root)
            if net is None or net in self.trees:
                continue
            tree = Tree(root, ground=tuple(entry["ground"]) if "ground" in entry else None)
            joined = {root}
            for row in entry["links"]:
                pin = self._key(row["pin"])
                mark = row.get("mark", False) and net in self._supply_nets
                if self.pin_nets.get(pin) == net and (pin not in joined or mark and pin == root and not tree.links):
                    joined.add(pin)
                    tree.links.append(Link(pin, [tuple(point) for point in row["route"]], row["manual"], mark))
            self.trees[net] = tree
            self._adapt(net, tree)
            if missing := [pin for pin in self.nets[net] if pin not in joined]:
                self._extend(tree, missing, self._others(net))

    # ── reading and painting ─────────────────────────────────────────────────
    def grab(self, point, tolerance):
        """What the pointer would pick up: a wired pin, a component or a wire run."""
        x, y = point.toTuple()
        for key, ((px, py), _) in self.pins.items():
            if key in self.pin_nets and max(abs(x - px), abs(y - py)) <= tolerance:
                return "pin", key
        for symbol in reversed(self.symbols):
            if symbol.rect.contains(point) or symbol.title_rect().contains(point):
                return "symbol", symbol.uid
        best = None
        for wire, handle in zip(self.segments, self.handles):
            px, py = project_on_segment(wire.start, wire.end, (x, y))
            if handle is not None and (distance := hypot(px - x, py - y)) < tolerance:
                best, tolerance = ("wire", handle), distance
        return best

    def pin_near(self, point, tolerance):
        x, y = point.toTuple()
        gaps = ((hypot(px - x, py - y), key) for key, ((px, py), _) in self.pins.items())
        gap, key = min(gaps, key=lambda entry: entry[0])
        return key if gap <= tolerance else None

    def describe(self, net, endpoint):
        if endpoint is not None:
            label = self.pins[endpoint][1]
            if net is not None:
                return f"{label} · {self.names[net]}"
            return f"{label} · Unwired"
        return self.names.get(net, self.status)

    def wire_label(self, net):
        return self.names.get(net, "")

    def hit(self, point, tolerance):
        x, y = point.toTuple()
        for endpoint, ((px, py), _) in self.pins.items():
            if max(abs(x - px), abs(y - py)) <= tolerance:
                return self.pin_nets.get(endpoint), endpoint
        best = (None, None)
        for wire in self.segments:
            px, py = project_on_segment(wire.start, wire.end, (x, y))
            if (distance := hypot(px - x, py - y)) < tolerance:
                best, tolerance = (wire.net, wire.target), distance
        return best

    def _paint_mark(self, painter, net, spot, way, ink, colors):
        dx, dy = way
        painter.save()
        painter.translate(*spot)
        if net == self._ground:
            painter.rotate({(0, 1): 0, (0, -1): 180, (1, 0): -90, (-1, 0): 90}[way])
            _paint_ground(painter, 0, 0, ink)
        else:
            if dy:
                painter.rotate(-90)
            ahead = dx or -dy
            font = _flag_font()
            width = _flag_width(self._flags[net])
            tag = QPainterPath(QPointF(0, 0))
            for x, y in ((6, -FLAG_HEIGHT / 2), (width + 14, -FLAG_HEIGHT / 2), (width + 14, FLAG_HEIGHT / 2), (6, FLAG_HEIGHT / 2)):
                tag.lineTo(ahead * x, y)
            tag.closeSubpath()
            painter.setPen(QPen(ink, 1.1))
            painter.setBrush(QColor(colors["surface"]))
            painter.drawPath(tag)
            painter.setFont(font)
            painter.setPen(QColor(colors["ink"]))
            painter.drawText(QRectF(8 if ahead > 0 else -width - 11, -FLAG_HEIGHT / 2, width + 3, FLAG_HEIGHT),
                             Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self._flags[net])
        painter.restore()

    def paint(self, painter, colors, visible, active=None, target=None):
        def ink(net):
            return QColor(self.colors.get(net, colors["ground"] if net in self.ground_nets else colors["positive"]))

        for paths in (self.upright, self.across):
            for net, path in paths.items():
                painter.setPen(QPen(ink(net), 2.4 if active == net else 1.5))
                painter.drawPath(path)
        for x, y, net in self.junctions:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(ink(net))
            painter.drawEllipse(QPointF(x, y), 2.6, 2.6)
        for x, y, net in self.grounds:
            _paint_ground(painter, x, y, ink(net))
        for net, spot, way in self.marks:
            self._paint_mark(painter, net, spot, way, ink(net), colors)

        for symbol in self.symbols:
            rect = symbol.rect
            title = symbol.title_rect()
            if not visible.intersects(rect.united(title).adjusted(-42, -PIN_LENGTH, 42, 32)):
                continue
            svg_name = _LEAD_ART.get(symbol.kind)
            svg = _symbol_svg(svg_name, colors["ink"]) if svg_name else None
            servo = symbol.kind in SERVO_KINDS
            outline = colors["accent"] if symbol.kind == "board" else colors["ink"]
            fill = colors["body"]
            if symbol.kind == "uno":
                fill, outline = colors.get("uno", (colors["shade"], colors["accent"]))
            painter.setPen(QPen(QColor(outline), 1.35))
            painter.setBrush(QColor(fill))
            if svg is not None:
                painter.save()
                painter.setTransform(symbol.transform(), combine=True)
                svg.render(painter, symbol.body)
                if svg_name == "Motor-COM-DC":  # its letter stays upright
                    painter.setTransform(symbol.transform().inverted()[0], combine=True)
                    _label(painter, symbol.rect, "M", colors["ink"], size=15, bold=True, align=Qt.AlignmentFlag.AlignHCenter)
                if symbol.kind == "button" and len(symbol.pins) == 1:
                    # The grounded contact is opposite the pin, so its mark turns with the symbol.
                    painter.translate(symbol.body.right(), 0)
                    painter.rotate(-90)
                    _paint_ground(painter, 0, 0, QColor(colors["ink"]))
                painter.restore()
            elif symbol.winds:
                painter.save()
                painter.setTransform(symbol.transform(), combine=True)
                _paint_transformer(painter, QColor(colors["ink"]), symbol.winds)
                painter.restore()
            elif servo:
                painter.save()
                painter.setTransform(symbol.transform(), combine=True)
                motor = QPointF()
                painter.drawEllipse(motor, SERVO_SIZE, SERVO_SIZE)
                horn = QPainterPath(QPointF(-2, 5))
                horn.lineTo(20, -12)
                horn.quadTo(25, -20, 17, -18)
                horn.lineTo(-5, -4)
                horn.closeSubpath()
                painter.drawPath(horn)
                painter.drawEllipse(motor, 5, 5)
                painter.restore()
            elif symbol.boxed:
                if symbol.ic:
                    painter.setBrush(QColor(colors["surface"]))
                    painter.drawRect(rect)
                else:
                    painter.drawRoundedRect(rect, 4, 4)
                    if symbol.headed:
                        painter.setPen(QPen(QColor(colors["edge"]), 1))
                        painter.drawLine(QPointF(rect.left(), rect.top() + HEADER),
                                         QPointF(rect.right(), rect.top() + HEADER))
                module_artwork = _MODULE_ART.get(symbol.kind)
                if module_artwork and (icon := _symbol_svg(module_artwork, colors["ink"])) is not None:
                    middle = symbol.transform().map(QPointF(symbol.body.right() - 31,
                                                            (symbol.body.top() + HEADER + symbol.body.bottom()) / 2))
                    icon.render(painter, QRectF(middle.x() - 19, middle.y() - 19, 38, 38))
            _label(painter, title, symbol.title, colors["ink"], size=12, bold=True, align=symbol.title_align())
            if symbol.icsp_y is not None:
                transform = symbol.transform()
                corner = QPointF(symbol.body.left(), symbol.icsp_y)
                with _along(painter, transform.map(corner), transform.map(corner + QPointF(1, 0))) as ahead:
                    _label(painter, _beside(ahead, 7, symbol.body.width() / 2 - 10, -PITCH / 2, PITCH), "ICSP",
                           outline, size=10, bold=True, align=_ALIGN[ahead])
            for pin in symbol.pins:
                edge, point = symbol.terminal(pin)
                if pin.key not in self.pin_nets:
                    painter.setPen(QPen(QColor(colors["muted"]), 1.3))
                    painter.drawLine(edge, point)
                    painter.setBrush(QColor(colors["paper"]))
                    painter.drawEllipse(point, 1.7, 1.7)
                highlight = outline if symbol.kind == "uno" else colors["accent"]
                label_ink = highlight if pin.key == target else colors["ink"]
                if servo:
                    with _along(painter, point, edge) as ahead:
                        _label(painter, _beside(ahead, 3, 31, -13, 11), pin.label, label_ink, size=9,
                               align=Qt.AlignmentFlag.AlignHCenter)
                elif symbol.winds:
                    with _along(painter, edge, point) as ahead:
                        _label(painter, _beside(ahead, 0, PIN_LENGTH, -12, 11), pin.number, colors["muted"], size=9,
                               align=Qt.AlignmentFlag.AlignHCenter)
                elif symbol.boxed:
                    span = symbol.body.width()
                    width = span - 14 if symbol.kind in _MODULE_ART or len(symbol.pins) <= 1 else span / 2 - 7
                    label = pin.label.removeprefix("/")
                    if pin.number and not symbol.ic:
                        label = f"{pin.number}  {label}"
                    with _along(painter, edge, edge * 2 - point) as ahead:
                        area = _beside(ahead, 7, width, -PITCH / 2, PITCH)
                        _label(painter, area, label, label_ink, size=10, align=_ALIGN[ahead])
                        if pin.label.startswith("/"):
                            extent = QFontMetricsF(painter.font()).horizontalAdvance(label)
                            x = area.left() if ahead > 0 else area.right() - extent
                            painter.drawLine(QPointF(x, -5.5), QPointF(x + extent, -5.5))
                        if symbol.ic:
                            _label(painter, _beside(-ahead, 0, PIN_LENGTH, -12, 11), pin.number, colors["muted"],
                                   size=9, align=Qt.AlignmentFlag.AlignHCenter)
