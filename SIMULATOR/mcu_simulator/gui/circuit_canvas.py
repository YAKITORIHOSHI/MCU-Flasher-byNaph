"""The circuit canvas: place parts, drag them, draw wires pin-to-pin."""

from __future__ import annotations

import time
from collections import Counter, defaultdict, deque
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from heapq import heappop, heappush
from itertools import chain, combinations, count
from math import ceil, floor, hypot

from PySide6.QtCore import SIGNAL, QCoreApplication, QEvent, QObject, QPoint, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QBrush, QColor, QContextMenuEvent, QCursor, QFont, QImage, QPainter, QPainterPath, QPen, QPixmap,
                           QPixmapCache, QRegion, QTransform)
from PySide6.QtWidgets import (QApplication, QFrame, QGraphicsItem, QGraphicsPathItem,
                               QGraphicsScene, QGraphicsSimpleTextItem, QGraphicsView, QHBoxLayout, QRubberBand, QToolTip,
                               QWidget)

from gui import look, theme, wire_colors
from gui.canvas_items import (BreadboardItem, BoardItem, BridgeLayer, DCSupplyItem, DialItem, LedItem, MultimeterItem, OledItem, PartItem,
                              Repainted, ResistorItem, RgbLedItem, ServoItem, TftItem, WireItem, make_part_item, paint_pin_label)
from gui.note_items import DrawingItem
from gui.part_items import GearmotorItem, MotorItem, PotItem, SegmentItem, Trimmed
from gui.canvas_items import DATA_HOLD_SECONDS, PWM_HOLD_SECONDS, BitTrain, painter_scale, pwm_label
from gui.wire_routes import (GRID as WIRE_GRID, SEARCH_STEPS, Nearby, Settled, WirePaths, follow_joint, join_routes,
                             move_segment, project_on_segment, route_through, route_via, route_wire, segment_at,
                             slide_along, snap, snap_along, split_route, wire_paths)
from main.qt.icons import ActionButton
from sim.boards import CHIP_BOARDS
from sim.avr.machine import UNO_3V3, UNO_GROUND, UNO_VCC, UNO_VIN
from sim.esp32 import ESP_BOARDS
from sim.pinhub import JUNCTION, MCU, board_pin, native_pin, net_roots
from sim.parts import create_part  # noqa: F401  (re-export convenience)
from sim.parts.capacitors import CAPACITORS
from sim.parts.diodes import DiodePart
from sim.parts.analog import Regulator
from sim.parts.basic import RESISTIVE_SENSORS
from sim.parts.integrated import ACSupply, LogicIC
from sim.parts.keypads import KeypadPart
from sim.metering import Wave
from sim.parts.motors import MOTORS
from sim.parts.transformers import TransformerPart
from sim.parts.transistors import Transistor

NOTHING = " "  # neither charge passes
SEEN_AMPS = 1e-6
SECONDARY = "S1", "CT", "S2"  # the pins of a transformer that give

SUPPLY_TERMINALS = frozenset((UNO_VCC, UNO_3V3, UNO_VIN, "VCC", "V+", "V~", "VCCB"))
MAX_BOARDS = 8
LONGEST_WAIT = .05  # seconds that a frame waits for the engine
MAGNET = 1.5 * WIRE_GRID  # a pin this close to another part's pin goes onto it
MAP_REACH = 1_000_000  # how far the open map goes each way, over 500 screens at full size


@dataclass(frozen=True)
class TracePoint:
    uid: str
    point: tuple[float, float]


@dataclass
class TraceGesture:
    uid: str
    scene_pos: QPointF
    screen_pos: QPoint
    route: list
    index: int
    bend: bool = False
    dragging: bool = False
    added: bool = False  # a new bend that follows the pointer until the next click


@dataclass
class JointGesture:
    """A joint that a person slides along the wire it is on."""
    joint: tuple
    screen_pos: QPoint
    point: tuple  # where it was
    routes: dict  # every wire as it was
    line: tuple | None = None  # the two wires that it lies between, and the way through both


@dataclass
class DialGesture:
    item: DialItem
    control: str
    share: float  # how far the knob is turned, before its number is rounded
    screen_y: int
    circular: bool
    angle: float | None
    pressed: QPoint


@dataclass
class HandleGesture:
    """A control beside a part, or a key on it, that a person holds."""
    item: PartItem
    handle: str


class _StressBadge(QGraphicsSimpleTextItem):
    def __init__(self, alert):
        super().__init__()
        font = QFont()
        font.setPointSizeF(8.5)
        font.setWeight(QFont.Weight.DemiBold)
        self.setFont(font)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.setZValue(12)
        self.alert = None
        self.set_alert(alert)

    def set_alert(self, alert):
        if alert == self.alert:
            return
        self.alert = alert
        title, detail, _ = alert
        self.burning = title.startswith("Burning")
        self.setText(title)
        self.setToolTip(detail)
        self.setBrush(QColor("#ffe3e1" if self.burning else "#fff0c2"))

    def boundingRect(self):
        return super().boundingRect().adjusted(-6, -3, 6, 3)

    def paint(self, painter, option, widget=None):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#ff9e98" if self.burning else "#f0c76c"), 1))
        painter.setBrush(QColor("#551f28" if self.burning else "#3f2c13"))
        painter.drawRoundedRect(self.boundingRect().adjusted(.5, .5, -.5, -.5), 5, 5)
        painter.restore()
        super().paint(painter, option, widget)


def on_grid(box: QRectF) -> QRectF:
    """The box around a slanted part, with its sides on the lanes of the wires."""
    left, top = (floor((side + 1e-6) / WIRE_GRID) * WIRE_GRID for side in (box.left(), box.top()))
    right, bottom = (ceil((side - 1e-6) / WIRE_GRID) * WIRE_GRID for side in (box.right(), box.bottom()))
    return QRectF(left, top, right - left, bottom - top)


class CircuitScene(QGraphicsScene):
    part_deleted = Signal(str)                  # part_id
    part_properties = Signal(str)               # part_id
    part_interact = Signal(str, bool)           # part_id, pressed (button)
    part_hold = Signal(str, str)                # part_id of a button, and its key on a keypad, to keep down or to let go
    supply_changed = Signal(str, str, object)
    setting_chosen = Signal(str, object)       # part_id, {name: value}
    supply_properties = Signal(str, str)
    part_placed = Signal(str, QPointF, int, bool)
    placement_changed = Signal(str)
    board_reset = Signal(str, bool)             # board, on-board RESET button held
    board_button = Signal(str, str, bool)       # board, a button that its sketch reads, held
    board_edit = Signal(str)
    chip_programs = {}  # from a project file: what each ATtiny has in its memory
    inspected = Signal(str)                     # part or board clicked
    board_usb_toggled = Signal(str)
    changed = Signal()
    edited = Signal()
    charges_moved = Signal(QRectF)              # the area that they are in

    GRID = WIRE_GRID
    BOARD_CLEARANCE = 2 * GRID

    def __init__(self, parent=None, *, board_key="uno"):
        super().__init__(parent)
        self.editable = True
        self.setSceneRect(0, 0, 1600, 1000)
        self.boards = {}
        self._board_counter = 0
        self.part_items: dict[str, object] = {}
        self._stress_badges = {}
        self.still = False  # while the view draws its picture of all that does not move
        self._open_resistors = set()
        self._animated_parts: dict[str, PartItem] = {}
        self.wire_items: dict[str, WireItem] = {}
        self.wire_signatures: dict[str, tuple] = {}
        self._routes = {}
        self.resting = False  # while a circuit is read, its wires are laid once at the end
        self._settled = None  # what the present routes were worked out from, a Settled
        self._drawn_wires = WirePaths()
        self._over_wires = None  # what lies over the wires, see parts_over_wires
        self._manual_routes = {}
        self._order = None  # everything on the map from below, for the graphics card
        self._bridge_layer = BridgeLayer()
        self.addItem(self._bridge_layer)
        self._joints = ()  # what is joined without a wire: ((part, pin), (breadboard, hole)), and two pins that touch
        self._contacts = ()  # where pins of two parts touch
        self._junctions = {}
        self._junction_counter = 0
        self._flow_wires = {}
        self._flow_neighbors = {}
        self._flow_pins = ()
        self._flow_servos = ()
        self._flow_buttons = ()
        self._flow_outputs = ()
        self._flow_repeats = {}  # output of a chip: the input whose level it has
        self._flow_readings = ()
        self._flow_stores = ()
        self._flow_transistors = ()
        self._flow_waves = False  # whether there is an AC supply
        self._flow_currents = {}  # which charges a part lets through from its first pin and from its second, on AC
        self._flow_drives = None
        self._wire_styles_key = None
        self._power_flows = {}
        self._clicked = None  # the part or board under a left press, and where on the screen
        self.schematic_layout = None  # the Schematic tab's hand-made arrangement
        self._charge_flow = True
        self._elapsed = 0.0
        self._pwm_seen: dict = {}  # pin -> time a PWM value was last shown
        self._trains: dict = {}  # board pin -> the bits that it sends
        self._pings: dict = {}  # part -> its number of measurements, and when the last one was seen
        self._placement: PartItem | BoardItem | None = None
        self._wire_start = None
        self._wire_pressed = None
        self._waypoints = []
        self._preview_key = None
        self._wire_guides = (None, None)
        self._draft_pad = None
        self._trace_gesture = None
        self._joint_gesture = None
        self._temp_wire: QGraphicsPathItem | None = None
        self._cursor_pos = QPointF()
        self._pressed_button: str | None = None
        self._pressed_board_button: tuple | None = None  # the board and its button
        self._held = None  # the HandleGesture that goes on
        self._hover_pin = None  # (part or board, pad) with the box around it
        self._hover_joint = None  # the joint under the pointer, which a drag slides along its wire
        self._supply_drag = None
        self._meter_turn = 0.0  # how far the wheel has turned a multimeter's switch since it last moved
        self._wire_counter = 0
        self._route_timer = QTimer(self)
        self._route_timer.setSingleShot(True)
        self._route_timer.setInterval(16)
        self._route_timer.timeout.connect(self._route_scheduled)
        self._moved_items = set()
        self._partial_routes = False
        if board_key is not None:
            self.add_board(board_key, QPointF(80, 60))

    def addItem(self, item) -> None:
        self._order = None
        super().addItem(item)

    def removeItem(self, item) -> None:
        self._order = None
        super().removeItem(item)

    @property
    def board(self):
        return next(iter(self.boards.values()), None)

    def can_add_board(self, key: str) -> bool:
        return len(self.boards) < MAX_BOARDS and (key in CHIP_BOARDS or key in ESP_BOARDS)

    def add_board(self, key, pos=None, uid=None):
        if not self.editable or not self.can_add_board(key) or uid in self.boards or uid in self.part_items:
            return None
        if uid is None:
            while True:
                self._board_counter += 1
                uid = MCU if self._board_counter == 1 else f"{MCU}-{self._board_counter}"
                if uid not in self.part_items:
                    break
        self._board_counter = max(self._board_counter, 1 if uid == MCU else int(uid.rsplit("-", 1)[-1]))
        item = BoardItem(board_key=key, uid=uid)
        if pos is None:
            pos = self._next_free_pos((item.width(), item.height()))
        item.setPos(self.snap(pos))
        self.boards[uid] = item
        self.addItem(item)
        self._route_wires()
        self.changed.emit()
        return uid

    def remove_board(self, uid):
        if not self.editable or uid not in self.boards:
            return
        self.show_pin(None)
        self._cancel_wire()
        if self._route_timer.isActive():
            self._route_wires()
        item = self.boards.pop(uid)
        for wire in [wire for wire, ends in self.wire_signatures.items() if any(end[0] == uid for end in ends)]:
            self._remove_wire(wire)
        self.removeItem(item)
        item.deleteLater()
        self._route_wires(prune_junctions=True)
        self.changed.emit()

    # ── part management ──────────────────────────────────────────────────────
    def set_editable(self, editable: bool) -> None:
        if editable == self.editable:
            return
        self.editable = editable
        if not editable:
            self.clearSelection()
            self._cancel_wire()
            self.cancel_placement()
        for item in chain(self.boards.values(), self.part_items.values()):
            item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, editable)
        for wire in self.wire_items.values():
            if wire.isSelected():
                wire.update()  # its bends show only while they can be dragged

    def add_part(self, part, pos: QPointF | None = None, rotation: int = 0, mirrored: bool = False) -> None:
        if not self.editable:
            return
        item = make_part_item(part)
        if pos is None:
            pos = self._next_free_pos(part.SIZE)
        item.setPos(self.snap(pos))
        item.setRotation(rotation)
        item.set_mirrored(mirrored)
        part.canvas_position = item.pos().toTuple()
        self.addItem(item)
        self.part_items[part.id] = item
        if isinstance(item, (LedItem, RgbLedItem, ServoItem, OledItem, TftItem, SegmentItem, MotorItem, GearmotorItem)) or item.ANIMATED:  # drawn as often as the window can
            self._animated_parts[part.id] = item
        self._route_wires()
        self.changed.emit()

    def begin_placement(self, kind: str) -> None:
        if not self.editable:
            return
        if kind.startswith("board:"):
            key = kind.removeprefix("board:")
            if not self.can_add_board(key):
                return
            preview = BoardItem(board_key=key)
            preview.setTransformOriginPoint(preview.wire_body().center())
            name = preview.name
        else:
            part = create_part(kind, "")
            if part is None:
                return
            preview, name = make_part_item(part), part.LABEL
        self._cancel_wire()
        self.cancel_placement()
        self._placement = preview
        preview.setOpacity(0.65)
        preview.setZValue(20)
        preview.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        preview.setAcceptHoverEvents(False)
        preview.hide()
        self.addItem(preview)
        self.placement_changed.emit(name)

    def move_placement(self, point: QPointF) -> None:
        if (item := self._placement) is not None:
            item.setPos(point - item.transformOriginPoint())
            item.show()

    @property
    def placing(self) -> bool:
        return self._placement is not None

    def cancel_placement(self) -> bool:
        item, self._placement = self._placement, None
        if item is None:
            return False
        self.removeItem(item)
        item.deleteLater()
        self.placement_changed.emit("")
        return True

    def remove_part(self, part_id: str) -> None:
        if not self.editable:
            return
        if self._supply_drag is not None and self._supply_drag.item.part.id == part_id:
            self.finish_supply_drag()
        if self._route_timer.isActive():
            self._route_wires()
        item = self.part_items.pop(part_id, None)
        if item is None:
            return
        self._animated_parts.pop(part_id, None)
        self.show_pin(None)
        self._cancel_wire()
        for uid in [u for u, ends in self.wire_signatures.items() if any(end[0] == part_id for end in ends)]:
            self._remove_wire(uid)
        self.removeItem(item)
        self._route_wires(self._routes, prune_junctions=True)
        self.changed.emit()

    def _next_free_pos(self, size: tuple[int, int]) -> QPointF:
        """First free slot near the Uno: rows to its right, then rows under it.

        Keeping parts within a compact block leaves them on screen and keeps their
        wires short, instead of stretching one row across the whole canvas."""
        w, h = size
        existing = [item.mapRectToScene(item.footprint())
                    for item in self.part_items.values()]
        boards = [item.sceneBoundingRect() for item in self.boards.values()]
        board = QRectF()
        for rect in boards:
            board = board.united(rect)
        right = snap(board.right() + 50) if boards else 80
        below = snap(board.bottom() + 60) if boards else 60
        limit = right + 480
        for y in range(60, 900, 120):
            x = right if y < below or not boards else snap(board.left())
            while x + w <= limit:
                candidate = QRectF(x - 16, y - 16, w + 32, h + 32)
                if not any(candidate.intersects(rect) for rect in chain(boards, existing)):
                    return QPointF(x, y)
                x += 20
        n = len(self.part_items)
        return QPointF(right + (n % 4) * 160, 60 + (n // 4) * 140)

    def wire(self, a: tuple, b: tuple, *, waypoints=(), free: bool = False) -> str | None:
        """Add a wire between two existing terminals."""
        if not self.editable:
            return None
        a = self._norm_endpoint(a)
        b = self._norm_endpoint(b)
        if a is None or b is None or a == b:
            return None
        for uid, sig in self.wire_signatures.items():
            if sig in ((a, b), (b, a)):
                return uid
        if self._terminal_point(a) is None or self._terminal_point(b) is None:
            return None
        uid = self._insert_wire(a, b, waypoints, free=free)
        self._route_wires(None if self._route_timer.isActive() else self._routes)
        self.changed.emit()
        return uid

    def rewire(self, source, target) -> bool:
        """Move the ends of all wires on one engine terminal to another, keeping every wire."""
        if not self.editable:
            return False

        def schematic_pin(end):
            if end[0] in self.boards and end[1].startswith("ICSP"):
                return MCU, board_pin(*end)
            return self._to_engine(end) if end[0] != JUNCTION else end

        moves = {uid: tuple(end if schematic_pin(end) != source else None for end in ends)
                 for uid, ends in self.wire_signatures.items()}
        moves = {uid: ends for uid, ends in moves.items() if ends.count(None) == 1}  # skip a link between twin pads
        pads = [(uid, pad.name) for uid, item in chain(self.boards.items(), self.part_items.items())
                for pad in item.pads() if schematic_pin((uid, pad.name)) == target]
        if not moves or not pads or any(schematic_pin(end) == target for ends in moves.values() for end in ends if end):
            return False
        used = {end for ends in self.wire_signatures.values() for end in ends}
        for uid, ends in moves.items():
            other = QPointF(*self._terminal_point(next(end for end in ends if end is not None)))
            # Prefer a free pad, then the nearest one, when a pin has several such as GND.
            pad = min(pads, key=lambda pad: (pad in used, (QPointF(*self._terminal_point(pad)) - other).manhattanLength()))
            used.add(pad)
            color = self.wire_items[uid].color_override
            self._remove_wire(uid)
            self._insert_wire(*(pad if end is None else end for end in ends), color=color)
        self._route_wires(self._routes, prune_junctions=True)
        self.changed.emit()
        return True

    def pads_of(self, terminal) -> list[tuple]:
        """The pads of the map that are one terminal of the engine, such as every GND of a board."""
        return [(uid, pad.name) for uid, item in chain(self.boards.items(), self.part_items.items())
                for pad in item.pads() if self._to_engine((uid, pad.name)) == terminal]

    def wire_terminals(self, source, target) -> str | None:
        """Wire two terminals of the engine by the pads that are free and closest to each other."""
        used = {end for ends in self.wire_signatures.values() for end in ends}

        def far(pair):
            a, b = (QPointF(*self._terminal_point(pad)) for pad in pair)
            return sum(pad in used for pad in pair), (a - b).manhattanLength()

        pairs = [(a, b) for a in self.pads_of(source) for b in self.pads_of(target)]
        return self.wire(*min(pairs, key=far)) if pairs else None

    def wire_between(self, source, target) -> str | None:
        """The wire that joins these two terminals of the engine."""
        wanted = {source, target}
        return next((uid for uid, ends in self.wire_signatures.items()
                     if {end if end[0] == JUNCTION else self._to_engine(end) for end in ends} == wanted), None)

    def wired_to(self, uid) -> list[str]:
        """The parts and boards that wires or a breadboard's holes join to this one, also through junctions."""
        links = {}
        for a, b in chain(self.wire_signatures.values(), self._joints):
            for near, far in ((a, b), (b, a)):
                links.setdefault(near if near[0] == JUNCTION else near[0], []).append(far)
        found, seen, queue = [], {uid}, list(links.get(uid, ()))
        while queue:
            end = queue.pop(0)
            key = end if end[0] == JUNCTION else end[0]
            if key not in seen:
                seen.add(key)
                if key == end:
                    queue.extend(links[key])
                else:
                    found.append(key)
        return found

    def _insert_wire(self, a, b, waypoints=(), color: QColor | None = None, *, free=False) -> str:
        self._wire_styles_key = None
        self._wire_counter += 1
        uid = f"w{self._wire_counter:03d}"
        item = WireItem(uid, f"{self._terminal_label(a)} ↔ {self._terminal_label(b)}")
        item.color_override = color
        self.addItem(item)
        self.wire_items[uid] = item
        self.wire_signatures[uid] = (a, b)
        if free:
            self._manual_routes[uid] = route_through(self._terminal_point(a), self._terminal_point(b), waypoints)
        elif waypoints:
            self._manual_routes[uid] = route_via(self._anchor(a), self._anchor(b), waypoints)
        return uid

    def lead_wire(self, uid, places) -> None:
        """Lead a wire through ``places``, or let it find its own way when there are none."""
        if places:
            self._manual_routes[uid] = route_via(*map(self._anchor, self.wire_signatures[uid]), places)
        else:
            self._manual_routes.pop(uid, None)
        self._route_wires({other: route for other, route in self._routes.items() if other != uid})
        self.edited.emit()

    def _norm_endpoint(self, endpoint: tuple) -> tuple | None:
        kind, key = endpoint
        if not isinstance(kind, str):
            return None
        return (kind, str(key))

    def remove_wire(self, uid: str) -> None:
        self._delete_wires((uid,))

    def _delete_wires(self, uids) -> None:
        if not self.editable:
            return
        self._cancel_wire()
        if self._route_timer.isActive():
            self._route_wires()
        removed = [self._remove_wire(uid) for uid in uids]
        if any(removed):
            self._route_wires(self._routes, prune_junctions=True)
            self.changed.emit()

    def _remove_wire(self, uid: str) -> bool:
        self._wire_styles_key = None
        item = self.wire_items.pop(uid, None)
        if item is not None:
            self.removeItem(item)
        self.wire_signatures.pop(uid, None)
        self._manual_routes.pop(uid, None)
        return item is not None

    def _pad_item(self, endpoint):
        return self.boards.get(endpoint[0]) or self.part_items.get(endpoint[0])

    def _terminal_point(self, endpoint):
        if endpoint[0] == JUNCTION:
            return self._junctions.get(endpoint)
        item = self._pad_item(endpoint)
        pad = item.pad_named(endpoint[1]) if item is not None else None
        if pad is not None:
            point = item.mapToScene(pad.pos)
            return round(point.x(), 6) + 0.0, round(point.y(), 6) + 0.0  # a turn by 45° leaves tiny remainders
        return None

    def _terminal_label(self, endpoint):
        if endpoint[0] == JUNCTION:
            return "Junction"
        item = self._pad_item(endpoint)
        pad = item.pad_named(endpoint[1])
        label = pad.label or pad.name
        if isinstance(item, BoardItem):
            return f"{item.reference} · {label}" if len(self.boards) > 1 else label
        return f"{item.part.LABEL} · {label}"

    def engine_wires(self) -> list[tuple]:
        """[(endpoint, endpoint), ...] in the hub's format, with the pins in breadboard holes."""
        roots, owners = self.nets(), defaultdict(set)
        for (uid, pin), root in roots.items():
            if uid != JUNCTION and not isinstance(self.part_items.get(uid), BreadboardItem):
                owners[root].add((MCU, pin[0]) if isinstance(pin, tuple) else uid)
        # A pin alone in its strip counts as one without a wire, so a button's free side still closes to ground.
        return [*self._engine_ends(self.wire_signatures.values()),
                *(ends for ends in self._engine_ends(self._joints) if len(owners[roots[ends[0]]]) > 1)]

    def _engine_ends(self, pairs):
        return ((self._to_engine(a), self._to_engine(b)) for a, b in pairs)

    def nets(self) -> dict:
        """Every connected terminal with the net it is always on. A button that is down joins nothing here."""
        links = (((pid, a), (pid, b)) for pid, item in self.part_items.items() for a, b in item.part.fixed_connections())
        return net_roots(chain(self._engine_ends(chain(self.wire_signatures.values(), self._joints)), links))

    def plugged(self, engine_pin) -> bool:
        """Whether this pin stands in a breadboard or touches another one."""
        return any(self._to_engine(pin) == engine_pin for joint in self._joints for pin in joint)

    def in_holes(self) -> tuple:
        """The joints between a pin and a breadboard."""
        return tuple(joint for joint in self._joints if isinstance(self.part_items.get(joint[1][0]), BreadboardItem))

    def _find_joints(self) -> tuple:
        breadboards = self.breadboards()
        holes = tuple(((uid, pad.name), hole) for uid, item in chain(self.boards.items(), self.part_items.items()) if item.fits_holes()
                      for pad in item.pads() if (hole := self.hole_under(item.mapToScene(pad.pos), breadboards)) is not None
                      ) if breadboards else ()
        return holes + self._find_contacts({pin for pin, _ in holes})

    def _find_contacts(self, plugged) -> tuple:
        """Pins of two parts, or of a part and a board, that lie on each other. They conduct as if they were soldered."""
        spots = defaultdict(list)
        for uid, item in chain(self.boards.items(), self.part_items.items()):
            if not isinstance(item, BreadboardItem):
                for pad in item.pads():
                    x, y = item.mapToScene(pad.pos).toTuple()
                    spots[round(x), round(y)].append((uid, pad.name))
        touching = {spot: pins for spot, pins in spots.items() if len({uid for uid, _ in pins}) > 1 and plugged.isdisjoint(pins)}
        self._contacts = tuple(touching)
        return tuple((pin, pins[0]) for pins in touching.values() for pin in pins[1:])

    def breadboards(self) -> list[tuple[str, BreadboardItem]]:
        return [(uid, item) for uid, item in self.part_items.items() if isinstance(item, BreadboardItem)]

    @staticmethod
    def hole_under(point: QPointF, breadboards) -> tuple[str, str] | None:
        """The breadboard and its hole that a pin at this point of the map stands in."""
        for uid, board in breadboards:
            local = board.mapFromScene(point)
            if (hole := board.hole_near(local)) is not None and (hole.pos - local).manhattanLength() < .5:
                return uid, hole.name
        return None

    def _to_engine(self, endpoint: tuple) -> tuple:
        kind, key = endpoint
        if kind in self.boards:
            return (MCU, board_pin(kind, self.boards[kind].pad_named(key).terminal))
        return (kind, key)

    def update_power_flows(self) -> None:
        self._flow_wires = {uid: tuple(map(self._to_engine, ends))
                            for uid, ends in self.wire_signatures.items()}
        self._index_flows()
        self._wire_styles_key = None
        self._refresh_power_flows()

    def _index_flows(self) -> None:
        """List where a charge can go from each terminal, with the buttons as they are now."""
        neighbors = defaultdict(list)
        for start, end in chain(self._flow_wires.values(), self._engine_ends(self._joints)):
            neighbors[start].append((end, "", 0))
            neighbors[end].append((start, "", 0))
        for item in self.part_items.values():
            part = item.part
            for first, second in part.internal_connections():
                a, b = (part.id, first), (part.id, second)
                neighbors[a].append((b, "", 0))
                neighbors[b].append((a, "", 0))
            # Which charges a part lets through from its first pin to its second, and which the other way.
            pins, there, back = (part.terminals(), "+−", "+−") if part.KIND == "resistor" or isinstance(part, (*RESISTIVE_SENSORS, *MOTORS)) else (
                ("A", "K"), "+", "−") if isinstance(part, DiodePart) else (
                part.conductors()[part.LOAD][:2] if part.conductors() else (), NOTHING, NOTHING) if isinstance(part, Transistor) else (
                part.terminals(), *(self._flow_currents.get(part.id) or (NOTHING, NOTHING))) if isinstance(part, CAPACITORS) else (
                ("P1", "P2"), NOTHING, NOTHING) if isinstance(part, TransformerPart) else ((), "", "")
            there, back = self._flow_currents.get(part.id) or (there, back)
            a, b = ((part.id, pin) for pin in pins) if pins else (None, None)
            if a in neighbors and b in neighbors and not part.broken:
                weight = 1 if isinstance(part, DiodePart) else 3  # a diode holds the net behind it, a resistor only leads there
                neighbors[a].append((b, there, weight))
                neighbors[b].append((a, back, weight))
        self._flow_neighbors = neighbors
        self._flow_waves = any(isinstance(item.part, ACSupply) for item in self.part_items.values())
        self._flow_transistors = tuple(item.part for item in self.part_items.values() if isinstance(item.part, Transistor))
        self._flow_transformers = tuple(item.part for item in self.part_items.values() if isinstance(item.part, TransformerPart))
        self._flow_stores = tuple(item.part for item in self.part_items.values() if isinstance(item.part, CAPACITORS))
        self._flow_pins = tuple(point for point in neighbors if point[0] == MCU or (
            point[0] in self.part_items and ((part := self.part_items[point[0]].part).GIVES
                                             or isinstance(part, Regulator) and point[1] == "V+"
                                             or isinstance(part, TransformerPart) and point[1] in SECONDARY)))
        self._flow_servos = tuple(item.part for item in self.part_items.values()
                                  if isinstance(item, ServoItem) and (item.part.id, "SIG") in neighbors)
        self._flow_buttons = tuple(item.part for item in self.part_items.values()
                                   if item.part.KIND == "button" and (item.part.id, "P") in neighbors)
        self._flow_outputs = tuple(
            (item.part, pin) for item in self.part_items.values() for pin in item.part.terminals()
            if (item.part.id, pin) in neighbors and (isinstance(item.part, LogicIC) or pin in item.part.READINGS)
            and item.part.KIND not in ("button", "dht11", "dht22") and not isinstance(item.part, KeypadPart))  # these only pull their wire down
        self._flow_repeats = {(part.id, out): (part.id, pin) for part, _ in self._flow_outputs if isinstance(part, LogicIC)
                              for pin in part.terminals() if (out := part.repeats(pin)) is not None}
        self._flow_readings = self._reading_paths()
        self._flow_drives = None

    def _data_trains(self, hub) -> dict:
        """The bits on each net that a board sent bytes on a moment ago."""
        fresh, hub.sent = hub.sent, {}
        now = int(self._elapsed * WireItem.CHARGE_SPEED / WireItem.MARKER_SPACING)
        for point, bits in fresh.items():
            if point not in self._trains:
                self._trains[point] = BitTrain(bits, now)
            self._trains[point].bits, self._trains[point].heard = bits, self._elapsed
        for point, train in list(self._trains.items()):
            if self._elapsed - train.heard > DATA_HOLD_SECONDS:
                del self._trains[point]
            train.advance(now)
        return {hub.term_net[point]: train for point, train in self._trains.items() if point in hub.term_net}

    def _reading_paths(self) -> tuple:
        """Each board pin that a part is read on, with the wires between them and which way each leads to the board."""
        nets = self.nets()
        held = {nets[point] for point in nets if native_pin(point[1]) in (UNO_VCC, UNO_3V3, UNO_GROUND, UNO_VIN)
                or point[0] in self.part_items and ((part := self.part_items[point[0]].part).GIVES or isinstance(part, Regulator))}
        between = defaultdict(list)
        for uid, (start, end) in self._flow_wires.items():
            between[start, end].append((uid, 1))
            between[end, start].append((uid, -1))
        paths = []
        for item in self.part_items.values():
            for sender in ((item.part.id, pin) for pin in item.part.READINGS):
                if sender not in nets or nets[sender] in held:
                    continue
                before, remaining = {sender: None}, deque((sender,))
                while remaining:
                    point = remaining.popleft()
                    for end, lets, _ in self._flow_neighbors[point]:
                        if end not in before and lets in ("", "+−") and nets.get(end) not in held:
                            before[end] = point
                            remaining.append(end)
                for pin in before:
                    if pin[0] == MCU:
                        path, end = {}, pin
                        while (start := before[end]) is not None:
                            path.update(between[start, end])
                            end = start
                        paths.append((pin, path))
        return tuple(paths)

    def _half_waves(self, hub) -> dict:
        """The sign at both ends of every AC supply and of every secondary winding now, and what each part lets through in this
        half of the wave.

        The wave is shown slowed down, so that eyes can follow it: 60 Hz changes sides about three times in a second.
        """
        def grounded(point) -> bool:
            net = hub.nets.get(hub.term_net.get(point))
            return net is not None and any(native_pin(pin) == UNO_GROUND and end != point[0] for end, pin in net.members)

        signs, currents = {}, {}
        measured = hub.measure() if hub.measure is not None else None
        half = 0
        for uid, item in self.part_items.items():
            supply = item.part
            if not isinstance(supply, ACSupply) or not supply.levels:
                continue
            half = int(2 * self._elapsed * min(supply.props["frequency"], 1000) ** (1 / 3) / 2.6) % 2
            line, neutral = ((uid, pin) for pin in supply.terminals())
            halves = measured.edge(uid).halves() if measured is not None else (0.0, 0.0)
            rests = max(map(abs, halves)) > SEEN_AMPS and abs(halves[half]) <= SEEN_AMPS
            signs[line] = None if rests else "+−"[half]
            signs[neutral] = "−" if grounded(neutral) else None if rests else "−+"[half]
        for part in self._flow_transformers:
            gives = dict.fromkeys(SECONDARY, 0.0)
            for (top, bottom), pieces in zip(part.halves, list(part.waves().values())[1:]):
                amps = Wave([piece[0] for piece in pieces], [piece[2] for piece in pieces]).halves()[half]
                for pin, out in (top, amps), (bottom, -amps):
                    gives[pin] = gives.get(pin, 0.0) + out
            for pin in part.terminals():
                if pin in SECONDARY:
                    signs[part.id, pin] = "−" if grounded((part.id, pin)) else None if abs(gives[pin]) <= SEEN_AMPS else "−+"[gives[pin] > 0]
        for uid, halves in hub.half_waves().items():
            amps = halves[half]
            currents[uid] = ("+", "−") if amps > SEEN_AMPS else ("−", "+") if amps < -SEEN_AMPS else (NOTHING, NOTHING)
        return signs, currents

    def _refresh_power_flows(self, hub=None) -> None:
        if not self._charge_flow:
            return
        if hub is not None and not hub.live:
            self._power_flows.clear()
            self._pwm_seen.clear()
            self._pings.clear()
            self._trains.clear()
            hub.sent.clear()
            self._flow_drives = None
            return
        trains = self._data_trains(hub) if hub is not None else {}
        pulse_values = {}
        if hub is not None:
            for servo in self._flow_servos:
                duty = servo.signal_duty(self._elapsed)
                if duty is not None:
                    pulse_values[hub.term_net[(servo.id, "SIG")]] = pwm_label(duty)
        alternating, currents = self._half_waves(hub) if hub is not None and self._flow_waves else ({}, {})
        if hub is not None:
            for part in self._flow_transistors:
                currents.setdefault(part.id, ("+", "−") if part.amps > SEEN_AMPS else (NOTHING, NOTHING))
        if currents != self._flow_currents:
            self._flow_currents = currents
            self._index_flows()
        drives, pulls = [], []
        for store in self._flow_stores if hub is not None else ():
            if abs(store.volts) > .2:  # a charged capacitor keeps its side of the circuit going
                signs = "+−" if store.volts > 0 else "−+"
                pulls += [((store.id, pin), hub.term_net.get((store.id, pin)), sign)
                          for pin, sign in zip(store.terminals(), signs)]
        for part, pin in self._flow_outputs if hub is not None else ():
            net = hub.term_net.get((part.id, pin))
            level, pulse = part.shows(pin)
            if pin == "ECHO":  # its pulses are over in milliseconds, so a measurement shows for a moment
                pings, since = self._pings.get(part.id, (0, -1.0))
                if part.pings != pings:
                    pings, since = self._pings[part.id] = part.pings, self._elapsed
                level = level or self._elapsed - since <= PWM_HOLD_SECONDS
                if level:
                    pulse_values[hub.term_net.get((part.id, "TRIG"))] = "+"
            elif pin in part.READINGS:
                level = hub.volts((part.id, pin)) > .05
            train = trains.get(hub.term_net.get(self._flow_repeats.get((part.id, pin))))
            if train is not None and part.lets_through(pin):
                drives.append(((part.id, pin), net, train))
            elif level is not None:
                label = None if not level or net is None or hub.nets[net].shorted else pwm_label(pulse[0]) if pulse else "+"
                drives.append(((part.id, pin), net, label))

        def below(uid) -> bool:
            """Whether this supply gives a voltage below the ground."""
            plus = hub.nets.get(hub.term_net.get((uid, "V+"))) if hub is not None else None
            return plus is not None and plus.grounded and not plus.shorted and self.part_items[uid].part.STACKS

        for button in self._flow_buttons:
            if button.is_down and button.grounded:
                drives.append(((button.id, "P"), hub and hub.term_net.get((button.id, "P")), "−"))
        for point in self._flow_pins:
            pin = point[1]
            net = hub.term_net.get(point) if hub is not None else None
            terminal = native_pin(pin)
            if point in self._trains:
                label = self._trains[point]
            elif terminal == "V+":
                supply = self.part_items[point[0]].part
                if below(point[0]):
                    continue  # its plus is on the ground of others
                label = "+" if supply.pin_drive(terminal)[0] or supply.STACKS and supply.is_on and hub is not None and not supply.broken else None
            elif point in alternating:
                if (label := alternating[point]) is None:
                    continue  # nothing flows in this half of the wave, so a charged capacitor may show
            elif point[0] != MCU and pin in SECONDARY:
                continue
            elif terminal == "V~":
                label = None
            elif terminal in (UNO_VCC, UNO_3V3):
                if hub is not None and not (hub.mcu[pin]["mode"] == "out" and hub.mcu[pin]["level"]):
                    continue  # nothing comes out of it, so it shows what other parts bring here
                label = "+"
            elif terminal == UNO_GROUND:
                if point[0] in self.part_items and not getattr(self.part_items[point[0]].part, "grounded", True) and not below(point[0]):
                    continue  # a battery that stands on another one
                label = "−"
            elif hub is not None and hub.mcu[pin]["mode"] == "out":
                state = hub.mcu[pin]
                # A PWM output shows its analogWrite() value, 0 to 255, instead of "+".
                if state["pwm_value"] is not None:
                    label = str(state["pwm_value"])
                    self._pwm_seen[pin] = self._elapsed
                elif state["duty"] is not None:
                    label = pwm_label(state["duty"])
                    self._pwm_seen[pin] = self._elapsed
                elif net in pulse_values:
                    label = pulse_values[net]  # Servo pulses: their duty cycle on the same scale
                elif self._elapsed - self._pwm_seen.get(pin, -1.0) <= PWM_HOLD_SECONDS:
                    # analogWrite(0) and analogWrite(255) switch the pin to plain LOW and HIGH.
                    label = "255" if state["level"] else "0"
                else:
                    label = "+" if state["level"] else None
            elif hub is not None and (hub.mcu[pin]["pull"] or hub.mcu[pin]["mode"] == "pulldown"):
                pulls.append((point, net, "−" if hub.mcu[pin]["mode"] == "pulldown" else "+"))
                continue
            else:
                continue
            if net is not None and hub.nets[net].shorted:
                label = None
            drives.append((point, net, label))
        if (drives, pulls) == self._flow_drives:
            return
        self._flow_drives = drives, pulls

        driven_nets = {net for _, net, _ in drives if net is not None}
        closest = {}
        # A bench supply feeds the boards too, so it goes first. A pin's own weak pull-up only shows where nothing
        # stronger leads to its net.
        for sources in ([drive for drive in drives if drive[0] in self._flow_pins and drive[0][0] != MCU], drives, [pull for pull in pulls if pull[1] not in driven_nets]):
            # A charge fills the wires that it is on before it goes through a part.
            order = count()
            ahead = [(0, 0, next(order), point, label) for point, _, label in sources if label is not None]
            while ahead:
                parts, steps, _, start, label = heappop(ahead)
                if start in closest:
                    continue
                closest[start] = label, (parts, steps)
                for end, lets, weight in self._flow_neighbors[start]:
                    if end in closest or lets and (("−" if label == "−" else "+") not in lets or hub is not None
                                                   and hub.term_net.get(end) in driven_nets):
                        continue
                    heappush(ahead, (parts + weight, steps + 1, next(order), end, label))

        self._power_flows.clear()
        for uid, (start, end) in self._flow_wires.items():
            if start in closest and end in closest:
                label, a = closest[start]
                end_label, b = closest[end]
                if label == end_label:
                    self._power_flows[uid] = label, (b > a) - (b < a)
        for pin, path in self._flow_readings:
            if hub is not None and hub.mcu.get(pin[1], {}).get("mode") != "out":
                self._power_flows.update((uid, (self._power_flows[uid][0], direction))
                                         for uid, direction in path.items() if uid in self._power_flows)

    # ── live updates ─────────────────────────────────────────────────────────
    def refresh_stress(self, alerts, exposure):
        """Warn beside a part while it burns. A part that has broken shows burn marks and no label."""
        open_resistors = set()
        burning = set()
        for uid, item in chain(self.part_items.items(), self.boards.items()):
            title, detail, broken = alerts.get(uid, ("", "", False))
            item.set_stress(exposure.get(uid, 0.0), broken, detail)
            if broken:
                if isinstance(item, ResistorItem):
                    open_resistors.add(uid)
                continue
            if not title:
                continue
            burning.add(uid)
            badge = self._stress_badges.get(uid)
            if badge is None:
                badge = self._stress_badges[uid] = _StressBadge(alerts[uid])
                self.addItem(badge)
                self.update()  # a label with a fixed size is not in what Qt reports as changed
            elif badge.alert != alerts[uid]:
                badge.set_alert(alerts[uid])
                self.update()
            body = item.mapRectToScene(item.wire_body())
            if uid in self.boards:              # above the board, clear of the parts beside it
                badge.setPos(body.topLeft())
                badge.setTransform(QTransform.fromTranslate(6, -badge.boundingRect().bottom() - 4))
            else:
                badge.setPos(body.topRight() + QPointF(9, -9))
        for uid in self._stress_badges.keys() - burning:
            self.removeItem(self._stress_badges.pop(uid))
            self.update()
        if open_resistors != self._open_resistors:
            self._open_resistors = open_resistors
            self.update_power_flows()

    def refresh_parts(self) -> None:
        for part_id, item in self.part_items.items():
            if part_id not in self._animated_parts:
                item.refresh()

    def refresh_animation(self, cycles: int | None) -> None:
        """``cycles`` is the present time, or None while the circuit's own process looks at the lights."""
        for item in self._animated_parts.values():
            if cycles is not None and hasattr(item.part, "sample_light"):
                item.part.sample_light(cycles)
            item.refresh()

    def refresh_wires(self, hub, elapsed: float | None = None) -> None:
        """Keep topology colors and refresh the separate signal markers."""
        if elapsed is not None:
            if elapsed < self._elapsed:
                self._pwm_seen.clear()
                self._pings.clear()
                self._trains.clear()
            self._elapsed = elapsed
        styles_key = (hub, hub.wire_style_revision, theme.Theme.active_theme)
        if styles_key != self._wire_styles_key:
            self._index_flows()
            self._refresh_wire_styles(hub)
            self._wire_styles_key = styles_key
        if not self._charge_flow:
            return
        self._refresh_power_flows(hub)
        self._set_flows(self._power_flows)

    def _set_flows(self, flows) -> None:
        area = QRectF()
        for uid, wire in self.wire_items.items():
            if wire.set_flow(flows.get(uid), self._elapsed):
                area |= wire.boundingRect()
        if not area.isNull():
            self.charges_moved.emit(area)

    def set_charge_flow(self, enabled: bool) -> None:
        if enabled != self._charge_flow:
            self._charge_flow = enabled
            self._flow_drives = None
            self._pwm_seen.clear()
            if not enabled:
                self._power_flows.clear()
                self._set_flows({})
            self.update()

    def _refresh_wire_styles(self, hub) -> None:
        """Color each wire by what it is wired to. A button or a changing level never changes its color."""
        roots, terminals = self.nets(), defaultdict(set)
        for (_, pin), root in roots.items():
            terminals[root].add(native_pin(pin))
        for uid, ends in self.wire_signatures.items():
            end = self._to_engine(ends[0])
            net, names = hub.nets.get(hub.term_net.get(end)), terminals[roots[end]]
            self.wire_items[uid].set_net_style({"short": bool(net and net.shorted), "ground": UNO_GROUND in names,
                                                "power": not names.isdisjoint(SUPPLY_TERMINALS)})

    # The map is drawn on one of two ways. A QPainter gets the items from Qt and then everything that lies over them from
    # `drawForeground`. The graphics card, `gui/map_surface.py`, asks for the same pieces one by one.
    def drawForeground(self, painter: QPainter, rect: QRectF) -> None:
        super().drawForeground(painter, rect)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.paint_marks(painter, rect)
        if not self.still:
            self.paint_charges(painter, rect)
        for wire in self.items(rect, Qt.ItemSelectionMode.IntersectsItemBoundingRect, Qt.SortOrder.AscendingOrder):
            if isinstance(wire, WireItem):
                wire.paint_contacts(painter, self._routes[wire.uid], self.editable and wire.isSelected())
        self.paint_front(painter, rect)
        painter.restore()

    def in_order(self) -> list:
        """The parts, boards and wires from the lowest to the highest."""
        if self._order is None:
            self._order = [item for item in self.items(Qt.SortOrder.AscendingOrder) if isinstance(item, Repainted)]
        return self._order

    def wire_route(self, item):
        return self._routes.get(item.uid) if isinstance(item, WireItem) else None

    def flowing_wires(self) -> list:
        return [wire for wire in self.wire_items.values() if wire.flows] if self._charge_flow else []

    def charges_come(self) -> float:
        """How far the charges have gone since the start."""
        return self._elapsed * WireItem.CHARGE_SPEED

    def warnings(self) -> list:
        return list(self._stress_badges.values())

    def marks(self) -> tuple:
        """What `paint_marks` draws, to tell whether it has to be drawn again. A wire that is being drawn always has."""
        return self._wire_guides, self._draft_pad, self._contacts, object() if self._temp_wire is not None else None

    def paint_marks(self, painter, rect: QRectF) -> None:
        """What lies over the parts and under the ends of the wires."""
        if (draft := self._temp_wire) is not None and not isinstance(painter, QPainter):  # Qt has drawn it for a QPainter
            painter.setPen(draft.pen())
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(draft.path())
        x, y = self._wire_guides
        if x is not None or y is not None:
            guide_color = QColor(theme.accent())
            guide_color.setAlphaF(.42)
            guide_pen = QPen(guide_color, 1)
            guide_pen.setCosmetic(True)
            painter.setPen(guide_pen)
            if x is not None:
                painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
            if y is not None:
                painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
        if self._draft_pad is not None:
            part_id, hole = self._draft_pad
            self.part_items[part_id].paint_strip(painter, hole, QColor(theme.ok_color()))
        painter.setPen(QPen(QColor("#6f7a82"), 1))
        painter.setBrush(QColor("#d3dade"))
        for x, y in self._contacts:
            if rect.contains(QPointF(x, y)):
                painter.drawEllipse(QPointF(x, y), 2.9, 2.9)

    def paint_front(self, painter, rect: QRectF) -> None:
        """What lies over everything else: the pin under the pointer, and the controls of the parts."""
        if self._hover_pin is not None:
            item, pad = self._hover_pin
            self._paint_on(painter, item, item.paint_pin_focus, pad)
            if isinstance(item, PartItem):  # a board has its names printed beside the pins
                view = next(iter(self.views()), None)
                paint_pin_label(painter, item, pad, view.mapToScene(view.viewport().rect()).boundingRect() if view else rect)
        for item in self.part_items.values():
            if getattr(item, "control_shown", False) and not theme.is_paper() and item.sceneBoundingRect().intersects(rect):
                self._paint_on(painter, item, item.paint_control)
        if (point := self._junctions.get(self._hover_joint)) is not None:
            painter.setPen(QPen(QColor(theme.accent()), 1.6))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(*point), 6.5, 6.5)

    def paint_charges(self, painter: QPainter, rect: QRectF) -> None:
        """The charges on the wires, which are all that moves in most circuits."""
        if not self._charge_flow:
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if self._stress_badges:                 # moving charges must not cover a warning's text
            view = painter.worldTransform()
            to_scene, _ = view.inverted()
            around = QPainterPath()
            around.addRect(rect)
            for area in self.warning_labels(view):
                label = QPainterPath()
                label.addRect(to_scene.mapRect(area))
                around -= label
            painter.setClipPath(around, Qt.ClipOperation.IntersectClip)
        self.place_charges(painter, rect, painter_scale(painter))
        painter.restore()

    def warning_labels(self, view) -> list[QRectF]:
        """Where the warnings beside overloaded parts are, in the pixels of this view."""
        return [badge.deviceTransform(view).mapRect(badge.boundingRect()) for badge in self._stress_badges.values()]

    def place_charges(self, painter, rect: QRectF, scale: float) -> None:
        for wire in self.wire_items.values() if self._charge_flow else ():
            if wire.boundingRect().intersects(rect):
                wire.paint_flow(painter, rect, scale)

    @staticmethod
    def _paint_on(painter, item, paint, *args) -> None:
        """Paint a piece of an item, in the item's own coordinates, over everything else."""
        painter.save()
        painter.setOpacity(item.opacity())
        painter.setTransform(item.sceneTransform(), True)
        paint(painter, *args)
        painter.restore()

    def _route_wires(self, fixed=None, *, prune_junctions: bool = False, moving: bool = False, fresh: bool = False) -> None:
        """Lay the wires. ``fixed`` has routes that stay. While something is ``moving`` with the pointer, only what moves with it
        is worked out, and the rest once it rests. ``fresh`` lets every wire find its way anew, also where nothing changed."""
        if self.resting:
            return
        moving = moving or self._partial_routes
        joints = self._joints if moving else self._find_joints()
        replugged, self._joints = joints != self._joints, joints
        self._lay_wires(fixed, prune_junctions, moving, None if fresh else self._settled)
        if replugged:
            self.changed.emit()

    def _lay_wires(self, fixed, prune_junctions: bool, moving: bool, settled) -> None:
        self._route_timer.stop()
        self._preview_key = None
        used = {end for pair in self.wire_signatures.values() for end in pair}
        self._junctions = {end: point for end, point in self._junctions.items() if end in used}
        routes = {uid: points for uid, points in (fixed or {}).items() if uid in self.wire_items}
        for uid, saved in self._manual_routes.items():
            if uid not in routes:
                a, b = map(self._terminal_point, self.wire_signatures[uid])
                routes[uid] = saved if saved[0] == a and saved[-1] == b else route_through(a, b, saved[1:-1])
        pending = []
        for uid, (start, finish) in self.wire_signatures.items():
            if uid not in routes:
                a, b = self._anchor(start), self._anchor(finish)
                pending.append((abs(a[-1][0] - b[-1][0]) + abs(a[-1][1] - b[-1][1]), uid, a, b))
        if pending or not moving:
            obstacles, steps = self._wire_obstacles(), iter(range(SEARCH_STEPS))
            pins = [self._terminal_point((uid, pad.name)) for uid, item in self.part_items.items()
                    if not isinstance(item, BreadboardItem) for pad in item.pads()]
        if pending:
            nearby = Nearby(settled, routes, self.wire_signatures, obstacles, pins)
            stay = {uid: nearby.old_route(uid, self.wire_signatures[uid], a[0], b[0]) for _, uid, a, b in pending}
            # Short connections claim the direct lanes; long ones detour around them.
            for _distance, uid, a, b in sorted(pending, key=lambda entry: entry[0]):
                if stay[uid] is not None and not nearby.reaches(stay[uid], self.wire_signatures[uid]):
                    routes[uid] = stay[uid]
                    continue
                ends, earlier, own = set(self.wire_signatures[uid]), [], []
                for other, route in routes.items():
                    (earlier if ends.isdisjoint(self.wire_signatures[other]) else own).extend(zip(route, route[1:]))
                routes[uid] = route_wire(a, b, obstacles, earlier, own=own, pins=pins, steps=steps)
                nearby.replaced(stay[uid], routes[uid], self.wire_signatures[uid])
        self._routes = routes
        if prune_junctions:
            self._collapse_junctions(routes)
        if not moving:
            self._settled = Settled(dict(self.wire_signatures), set(obstacles), set(pins), dict(routes))
        drawn, hopping = self._drawn_wires, set(self._drawn_wires.bridges)
        redrawn = drawn.update(routes, self.wire_signatures, self._junctions)
        for uid in redrawn:
            self.wire_items[uid].set_trace(drawn.paths[uid], drawn.junctions.get(uid, ()), drawn.bridges.get(uid))
        if hopping != drawn.bridges.keys() or not redrawn.isdisjoint(hopping):
            self._bridge_layer.show_bridges(self.wire_items.values())
        self._over_wires = None
        for wire in self.wire_items.values():
            wire.uncover()

    def parts_over_wires(self) -> list:
        """The bodies that hide the wires under them, for `WireItem.lie_under`. Only a wire with charges on it asks."""
        if self._over_wires is None:
            self._over_wires = []
            for item in self.part_items.values():
                if not isinstance(item, BreadboardItem) and not item.part.ONLY_WORDS:
                    body = item.body()
                    self._over_wires.append((item.mapRectToScene(item.wire_body()), item.mapRectToScene(body.controlPointRect()),
                                             body, item.sceneTransform().inverted()[0]))
        return self._over_wires

    def _collapse_junctions(self, routes) -> None:
        if not self._junctions:
            return
        incident = defaultdict(dict)
        for uid, ends in self.wire_signatures.items():
            for end in ends:
                if end in self._junctions:
                    incident[end][uid] = None

        pending = deque(self._junctions)
        while pending:
            joint = pending.popleft()
            if joint not in self._junctions or len(incident[joint]) > 2:
                continue
            del self._junctions[joint]
            ends, arms = [], []
            manual, color = False, None
            for uid in incident.pop(joint):
                a, b = self.wire_signatures[uid]
                opposite = a if b == joint else b
                path = routes.pop(uid)
                ends.append(opposite)
                arms.append(path if b == joint else path[::-1])
                manual |= uid in self._manual_routes
                if color is None:
                    color = self.wire_items[uid].color_override
                self._remove_wire(uid)
                if opposite in self._junctions:
                    incident[opposite].pop(uid)
                    pending.append(opposite)
            if len(ends) == 2 and ends[0] != ends[1]:
                # Preserve the path through the old splice so an elbow can round again.
                uid = self._insert_wire(*ends, color=color)
                routes[uid] = join_routes(arms[0], arms[1][::-1])
                if manual:
                    self._manual_routes[uid] = routes[uid]
                for end in ends:
                    if end in self._junctions:
                        incident[end][uid] = None

    def _wire_obstacles(self):
        margin = self.BOARD_CLEARANCE
        bodies = [board.mapRectToScene(board.wire_body()).adjusted(-margin, -margin, margin, margin)
                  for board in self.boards.values()]
        bodies.extend(on_grid(item.mapRectToScene(item.routing_body())) for item in self.part_items.values()
                      if not isinstance(item, BreadboardItem) and not item.part.ONLY_WORDS)
        return [(box.left(), box.top(), box.right(), box.bottom()) for box in bodies]

    def _anchor(self, endpoint):
        if endpoint[0] == JUNCTION:
            return (self._junctions[endpoint],)
        item = self._pad_item(endpoint)
        point = self._terminal_point(endpoint)
        if isinstance(item, BreadboardItem):
            return (point,)
        x, y = point
        if isinstance(item, BoardItem):
            return tuple(item.mapToScene(pos).toTuple() for pos in
                         item.wire_stub(item.pad_named(endpoint[1]), self.BOARD_CLEARANCE))

        body = on_grid(item.mapRectToScene(item.routing_body()))
        if not (body.left() < x < body.right() and body.top() < y < body.bottom()):
            return (point,)
        exits = ((body.left(), y), (body.right(), y), (x, body.top()), (x, body.bottom()))
        return point, min(exits, key=lambda exit: abs(x - exit[0]) + abs(y - exit[1]))

    def schedule_wire_layout(self, item=None) -> None:
        if item is not None and item is self._placement:
            return
        if item is not None:
            self._moved_items.add(item)
        if not self._route_timer.isActive():
            self._route_timer.start()

    def _route_scheduled(self) -> None:
        moved, self._moved_items = self._moved_items, set()
        dragging = bool(QApplication.mouseButtons() & Qt.MouseButton.LeftButton)
        if not (moved and dragging and (self._routes or not self.wire_items)):
            self._partial_routes = False
            self._route_wires()
            return
        # Follow moving contacts during the drag and run the obstacle router on drop.
        ids = {item.uid if isinstance(item, BoardItem) else item.part.id for item in moved}
        fixed = {}
        for uid, ends in self.wire_signatures.items():
            if any(end[0] in ids for end in ends):
                if uid in self._manual_routes:
                    first, last = map(self._terminal_point, ends)
                    fixed[uid] = route_through(first, last, self._manual_routes[uid][1:-1])
                else:
                    first, last = map(self._anchor, ends)
                    fixed[uid] = route_via(first, last, ())
            else:
                fixed[uid] = self._routes[uid]
        self._partial_routes = True
        self._route_wires(fixed)

    def snap(self, pos: QPointF) -> QPointF:
        return QPointF(snap(pos.x()), snap(pos.y()))

    def seat(self, item, pos: QPointF) -> QPointF:
        """Where an item lands that is moved to ``pos``: on the grid, and with its pins in the holes under them."""
        pos = self.snap(pos)
        if item is self._placement:
            return self._onto_holes(item, pos)
        if self.mouseGrabberItem() is not None and item.isSelected():
            if isinstance(item, BreadboardItem):
                self._carry(item, pos - item.pos())
            elif not any(isinstance(other, BreadboardItem) for other in self.selectedItems()):
                return self._onto_holes(item, pos)
        return pos

    def _onto_holes(self, item, pos: QPointF) -> QPointF:
        """The place next to ``pos`` where most pins of a part meet a hole of the breadboard under it, or the pins beside it."""
        shifts = Counter()
        for board in self.part_items.values() if item.fits_holes() else ():
            if isinstance(board, BreadboardItem):
                for pad in item.pads():
                    point = item.mapToScene(pad.pos) - item.pos() + pos
                    if (hole := board.hole_near(board.mapFromScene(point))) is not None:
                        shift = board.mapToScene(hole.pos) - point
                        shifts[round(shift.x(), 3), round(shift.y(), 3)] += 1
        if not shifts:
            shifts = self._pins_beside(item, pos)
        if not shifts:
            return pos
        return self.snap(pos + QPointF(*max(shifts, key=lambda shift: (shifts[shift], -abs(shift[0]) - abs(shift[1])))))

    def _pins_beside(self, item, pos: QPointF) -> Counter:
        """How far to move a part so that its pins lie on those of its neighbors, which joins them."""
        shifts = Counter()
        if isinstance(item, BreadboardItem):
            return shifts
        near = item.sceneBoundingRect().translated(pos - item.pos()).adjusted(-MAGNET, -MAGNET, MAGNET, MAGNET)
        own = [(item.mapToScene(pad.pos) - item.pos() + pos).toTuple() for pad in item.pads()]
        for other in chain(self.boards.values(), self.part_items.values()):
            if other is item or other.isSelected() and item.isSelected() or isinstance(other, BreadboardItem) or not near.intersects(
                    other.sceneBoundingRect()):
                continue
            for pad in other.pads():
                x, y = other.mapToScene(pad.pos).toTuple()
                for px, py in own:
                    if max(abs(x - px), abs(y - py)) <= MAGNET:
                        shifts[round(x - px, 3), round(y - py, 3)] += 1
        return shifts

    def _carry(self, board, shift: QPointF) -> None:
        """Take along what is plugged into a breadboard that a person drags."""
        # shortcut: turning a breadboard leaves its parts where they are, turn them with it if anybody asks
        first = {}
        for (uid, _), (breadboard, _) in self.in_holes():
            first.setdefault(uid, breadboard)
        for uid, breadboard in first.items():
            rider = self._pad_item((uid, ""))
            if breadboard == board.part.id and rider is not None and not rider.isSelected():
                rider.moveBy(shift.x(), shift.y())

    # ── hit-testing ──────────────────────────────────────────────────────────
    def pad_hit(self, scene_pos: QPointF):
        """The closest pin in reach of a point. Of two in the same place, the one on top."""
        hits = []
        for item in self.items(scene_pos):
            if isinstance(item, (PartItem, BoardItem)):
                pad = item.pad_at(item.mapFromScene(scene_pos))
                if pad is not None:
                    hits.append(((item.mapToScene(pad.pos) - scene_pos).manhattanLength(), len(hits), item, pad))
        return min(hits)[2:] if hits else (None, None)

    def pin_at(self, scene_pos: QPointF):
        """The pin that a press here wires, which is the one that shows a box."""
        item, pad = self.pad_hit(scene_pos)
        if (pad is not None and self.editable and self._wire_start is None
                and (item.mapToScene(pad.pos) - scene_pos).manhattanLength() > 5
                and self._trace_at(scene_pos) is not None):
            return None, None  # beside the pin itself, a wire is what the person sees and takes
        return item, pad

    def show_pin(self, scene_pos: QPointF | None) -> None:
        """Move the box to the pin under the pointer, or take it away. A joint gets a ring."""
        hit = joint = None
        if scene_pos is not None and self._placement is None:
            item, pad = self.pin_at(scene_pos)
            hit = (item, pad) if pad is not None else None
            if hit is None and self.editable and not self._blocks_wire(self.item_at_part(scene_pos), scene_pos):
                joint = self.joint_at(scene_pos)
        if (hit, joint) != (self._hover_pin, self._hover_joint):
            self._hover_pin, self._hover_joint = hit, joint
            self.update()

    def joint_at(self, scene_pos: QPointF):
        return next((joint for joint, point in self._junctions.items()
                     if (scene_pos - QPointF(*point)).manhattanLength() <= 7), None)

    def item_at_part(self, scene_pos: QPointF):
        return next((item for item in self.items(scene_pos) if isinstance(item, PartItem)), None)

    def handle_under(self, scene_pos: QPointF):
        """The control or key that a press takes hold of, as (item, handle). A control lies over everything else."""
        shown = [item for item in self.part_items.values() if getattr(item, "control_shown", False)]
        for item in (*reversed(shown), *filter(None, [self.item_at_part(scene_pos)])):
            if (handle := item.handle_at(item.mapFromScene(scene_pos))) is not None:
                return item, handle
        return None, None

    def _move_handle(self, scene_pos) -> None:
        item = self._held.item
        self._set_values(item, item.settings_at(self._held.handle, item.mapFromScene(scene_pos)))

    def _set_values(self, item, values) -> None:
        for name, value in values.items():
            if value != item.part.props.get(name):
                self.supply_changed.emit(item.part.id, name, value)

    def _let_go(self) -> None:
        held, self._held = self._held, None
        if held is not None and held.handle != "grip":
            for name, value in held.item.LETS_GO.items():
                self.supply_changed.emit(held.item.part.id, name, value)

    def board_control_at(self, scene_pos: QPointF):
        """The board whose USB plug or button is under a point, and which one. A board can stand on a breadboard."""
        board = next((item for item in self.items(scene_pos) if isinstance(item, (PartItem, BoardItem))), None)
        if self._wire_start is None and isinstance(board, BoardItem):
            local = board.mapFromScene(scene_pos)
            if board.reset_button_rect().contains(local):
                return board, "reset"
            if board.usb_hit_rect().contains(local):
                return board, "usb"
            if not self.editable and (name := board.button_at(local)):  # while stopped, a click there takes hold of the board
                return board, name
        return None, None

    def _blocks_wire(self, item, scene_pos):
        return (item is not None and not isinstance(item, BreadboardItem)
                and item.wire_body().contains(item.mapFromScene(scene_pos)))

    def _trace_at(self, scene_pos: QPointF):
        best = None
        rank = (True, float("inf"))
        for item in self.items(scene_pos):
            if not isinstance(item, WireItem):
                continue
            point, candidate = item.branch_point(scene_pos, self._routes[item.uid])
            priority = (not item.bridge_contains(scene_pos), candidate)
            if point is not None and priority < rank:
                best = TracePoint(item.uid, point)
                rank = priority
        return best

    def _snap_trace(self, trace: TracePoint) -> TracePoint:
        route = self._routes[trace.uid]
        index = segment_at(route, trace.point)
        if index is None:
            return trace
        start, end = route[index:index + 2]
        return TracePoint(trace.uid, snap_along(start, end, trace.point))

    def _target_at(self, scene_pos: QPointF, *, snap_trace: bool = True):
        if self._route_timer.isActive():
            self._route_wires()
        item, pad = self.pad_hit(scene_pos)
        if item is not None:
            return (item.uid if isinstance(item, BoardItem) else item.part.id, pad.name)
        part = self.item_at_part(scene_pos)
        if self._blocks_wire(part, scene_pos):
            return None
        if (joint := self.joint_at(scene_pos)) is not None:
            return joint
        trace = self._trace_at(scene_pos)
        return self._snap_trace(trace) if trace is not None and snap_trace else trace

    def _bend_at(self, scene_pos):
        for wire in self.selectedItems():
            if isinstance(wire, WireItem):
                route = self._routes[wire.uid]
                for index in range(1, len(route) - 1):
                    if (QPointF(*route[index]) - scene_pos).manhattanLength() <= 6:
                        return wire.uid, index
        return None

    # ── input ────────────────────────────────────────────────────────────────
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            scene_pos = event.scenePos()
            if (item := self._placement) is not None:
                self.move_placement(scene_pos)
                if isinstance(item, BoardItem):
                    kind, rotation, mirrored = f"board:{item.board_key}", 0, False
                else:
                    kind, rotation, mirrored = item.part.KIND, int(item.rotation()), item.mirrored
                position = item.pos()
                self.cancel_placement()
                self.part_placed.emit(kind, position, rotation, mirrored)
                event.accept()
                return
            if (gesture := self._trace_gesture) is not None and gesture.added:
                gesture.added = False  # it stays where the button comes up
                self.mouseMoveEvent(event)
                return
            if self._wire_start is None and not event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                item, handle = self.handle_under(scene_pos)
                if item is not None:
                    self._held = HandleGesture(item, handle)
                    if handle != "grip":
                        self._move_handle(scene_pos)
                    event.accept()
                    return
            part_item = self.item_at_part(scene_pos)
            board, control = self.board_control_at(scene_pos)
            if control == "usb":
                self.board_usb_toggled.emit(board.uid)
                event.accept()
                return
            if control == "reset":
                board.set_reset_pressed(True)
                self.board_reset.emit(board.uid, True)
                event.accept()
                return
            if control:
                self.hold_board_button(board, control, True)
                self._pressed_board_button = board, control
                event.accept()
                return
            if (self.editable and self._wire_start is None and part_item is not None
                    and event.modifiers() & Qt.KeyboardModifier.ControlModifier):
                part_item.setSelected(not part_item.isSelected())
                event.accept()
                return
            pin = self.pin_at(scene_pos)[1] if self.editable else None
            if self.editable and self._wire_start is None and pin is None:
                if (bend := self._bend_at(scene_pos)) is not None:
                    uid, index = bend
                    self._trace_gesture = TraceGesture(uid, scene_pos, event.screenPos(), self._routes[uid], index,
                                                       bend=True)
                    event.accept()
                    return
            if self._wire_start is None and pin is None and isinstance(part_item, MultimeterItem):
                if (mode := part_item.mode_at(part_item.mapFromScene(scene_pos))) is not None:
                    self.supply_changed.emit(part_item.part.id, "mode", mode)
                    event.accept()
                    return
            if self._wire_start is None and pin is None and isinstance(part_item, DialItem):
                local = part_item.mapFromScene(scene_pos)
                control = part_item.control_at(local)
                if control is not None:
                    angle = None if control == "enabled" else part_item.dial_angle(control, local)
                    self._supply_drag = DialGesture(part_item, control, 0.0 if control == "enabled" else part_item.dial_share(control),
                                                    event.screenPos().y(), angle is not None, angle, event.screenPos())
                    part_item.show_setting(control if control != "enabled" else None)
                    event.accept()
                    return
            target = self._target_at(scene_pos, snap_trace=self._wire_start is not None) if self.editable else None
            if self._wire_start is not None:
                if target is not None:
                    self._finish_wire(target)
                else:
                    self._waypoints.append(self._waypoint(scene_pos))
                    self._cursor_pos = scene_pos
                    self._draw_temp_wire()
                event.accept()
                return
            if target is not None:
                if pin is None and not isinstance(target, TracePoint) and target[0] != JUNCTION:
                    target = self._trace_at(scene_pos)
                self.clearSelection()
                if isinstance(target, TracePoint):
                    self.wire_items[target.uid].setSelected(True)
                    route = self._routes[target.uid]
                    index = segment_at(route, target.point)
                    if index is not None:
                        self._trace_gesture = TraceGesture(target.uid, scene_pos, event.screenPos(), route, index)
                elif target[0] == JUNCTION:
                    if (trace := self._trace_at(scene_pos)) is not None:
                        self.wire_items[trace.uid].setSelected(True)
                    self._joint_gesture = JointGesture(target, event.screenPos(), self._junctions[target], dict(self._routes))
                else:
                    self._begin_wire(target, event)
                event.accept()
                return
            if part_item is not None and part_item.part.KIND == "button":
                self.part_interact.emit(part_item.part.id, True)
                self._pressed_button = part_item.part.id
                if not self.editable:  # while stopped, a pushbutton also opens and moves like any other part
                    event.accept()
                    return
            board = next((item for item in self.items(scene_pos) if isinstance(item, BoardItem)), None)
            if self.editable:
                super().mousePressEvent(event)
            else:  # nothing moves now, but a drag from empty space still moves the map
                event.setAccepted(part_item is not None or board is not None)
                if not event.isAccepted():
                    self.clearSelection()
            if part_item is not None or board is not None:
                self._clicked = part_item.part.id if part_item is not None else board.uid, event.screenPos()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        self.show_pin(event.scenePos() if self._wire_start is not None or not event.buttons() else None)
        if self._held is not None:
            if self._held.handle in ("grip", "touch"):
                self._move_handle(event.scenePos())
            event.accept()
            return
        if (gesture := self._supply_drag) is not None:
            if gesture.control != "enabled":
                self._move_supply_dial(gesture, event)
            event.accept()
            return
        if self._placement is not None:
            self.move_placement(event.scenePos())
            event.accept()
            return
        if (gesture := self._trace_gesture) is not None:
            if not gesture.dragging:
                movement = (event.screenPos() - gesture.screen_pos).manhattanLength()
                gesture.dragging = movement >= QApplication.startDragDistance()
            if gesture.dragging:
                index = gesture.index
                route = gesture.route
                first, second = route[index:index + 2]
                if gesture.bend:
                    previous = route[index - 1]
                    position = self._aligned_wire_point(event.scenePos(), previous, second)
                    self._show_wire_alignment(position, previous, second)
                    moved = route_through(route[0], route[-1], [*route[1:index], position, *route[index + 1:-1]])
                elif first[0] != second[0] and first[1] != second[1]:
                    position = self._aligned_wire_point(event.scenePos(), first, second)
                    self._show_wire_alignment(position, first, second)
                    moved = route_through(route[0], route[-1], [*route[1:index + 1], position, *route[index + 1:-1]])
                else:
                    delta = event.scenePos() - gesture.scene_pos
                    moved = move_segment(route, index, delta.x(), delta.y())
                if moved != self._routes[gesture.uid]:
                    self._route_wires({**self._routes, gesture.uid: moved}, moving=True)
            event.accept()
            return
        if (gesture := self._joint_gesture) is not None:
            if gesture.line is None and ((event.screenPos() - gesture.screen_pos).manhattanLength()
                                         >= QApplication.startDragDistance()):
                gesture.line = self._line_through(gesture.joint, event.scenePos().toTuple())
            if gesture.line is not None:
                self._slide_joint(gesture, event.scenePos().toTuple())
            event.accept()
            return
        if self._wire_start is not None:
            self._cursor_pos = event.scenePos()
            self._draw_temp_wire()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._partial_routes:
            self._partial_routes = False
            self.schedule_wire_layout()
        if event.button() == Qt.MouseButton.LeftButton:
            if self._held is not None:
                self._let_go()
                event.accept()
                return
            if (gesture := self._supply_drag) is not None:
                item, control = gesture.item, gesture.control
                if control == "enabled":
                    if item.control_at(item.mapFromScene(event.scenePos())) == control:
                        self.supply_changed.emit(item.part.id, control, not item.part.props[control])
                else:
                    self._move_supply_dial(gesture, event)
                self.finish_supply_drag(linger=control != "enabled")
                if (not isinstance(item, DCSupplyItem)
                        and (event.screenPos() - gesture.pressed).manhattanLength() < QApplication.startDragDistance()):
                    self._choose(item)
                event.accept()
                return
            if (gesture := self._trace_gesture) is not None and not gesture.added:
                self._trace_gesture = None
                self._show_wire_alignment()
                if gesture.dragging:
                    route = self._routes[gesture.uid]
                    if route != gesture.route:
                        self._manual_routes[gesture.uid] = route
                        self.edited.emit()
                event.accept()
                return
            if (gesture := self._joint_gesture) is not None:
                self._joint_gesture = None
                if gesture.point != self._junctions[gesture.joint]:
                    self._settle_joint(gesture)
                event.accept()
                return
            if self._wire_start is not None:
                pressed, self._wire_pressed = self._wire_pressed, None
                if (pressed is not None and (event.screenPos() - pressed).manhattanLength()
                        >= QApplication.startDragDistance()):
                    target = self._target_at(event.scenePos())
                    if target is not None and target != self._wire_start:
                        self._finish_wire(target)
                event.accept()
                return
            if self._pressed_button is not None:
                self.part_interact.emit(self._pressed_button, False)
                self._pressed_button = None
                if self._clicked is None:
                    event.accept()
                    return
            if self.release_board_buttons() or self.release_board_reset():
                event.accept()
                return
        super().mouseReleaseEvent(event)
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self.editable:
            self.edited.emit()
        clicked, self._clicked = self._clicked, None
        # Dragging a part into place is not a click, so it leaves the panel on the right alone.
        if clicked is not None and (event.screenPos() - clicked[1]).manhattanLength() < QApplication.startDragDistance():
            item = self.part_items.get(clicked[0]) or self.boards.get(clicked[0])
            if isinstance(item, PartItem):
                self._set_values(item, item.click_settings(item.mapFromScene(event.scenePos())))
            if not self.editable and item is not None:  # a run locks the circuit, but the part that the Inspector shows is still outlined
                self._choose(item)
            else:
                self.inspected.emit(clicked[0])

    def _choose(self, item) -> None:
        self.clearSelection()
        item.setSelected(True)
        self.inspected.emit(item.part.id if isinstance(item, PartItem) else item.uid)

    def pins_changed(self, item) -> None:
        """A part has other pins now, such as a relay board with fewer channels. Its lost pins lose their wires."""
        names = {pad.name for pad in item.pads()}
        lost = [uid for uid, ends in self.wire_signatures.items()
                if any(end[0] == item.part.id and end[1] not in names for end in ends)]
        for uid in lost:  # before any wire is laid again: these have no end to reach
            self._remove_wire(uid)
        if lost:
            self._cancel_wire()
            self._route_wires(prune_junctions=True)
            self.changed.emit()
        self.schedule_wire_layout(item)

    def finish_supply_drag(self, *, linger=False) -> None:
        self._let_go()
        if (gesture := self._supply_drag) is not None:
            self._supply_drag = None
            gesture.item.show_setting(gesture.control if linger else None, linger=linger)

    def _move_supply_dial(self, gesture, event):
        item, control = gesture.item, gesture.control
        if gesture.circular:
            angle = item.dial_angle(control, item.mapFromScene(event.scenePos()))
            previous, gesture.angle = gesture.angle, angle
            if previous is None or angle is None:
                return
            degrees = (angle - previous + 180) % 360 - 180
            delta = degrees / item.KNOB_SWEEP
        else:
            y = event.screenPos().y()
            delta = (gesture.screen_y - y) * item.dial_step(control)
            gesture.screen_y = y
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            delta *= .1
        if delta:
            gesture.share = min(1.0, max(0.0, gesture.share + delta))
            self._set_supply_dial(item, control, item.dial_value(control, gesture.share))

    def _set_supply_dial(self, item, control, value):
        if value != item.part.props[control]:
            self.supply_changed.emit(item.part.id, control, value)
            if isinstance(item, (PotItem, Trimmed)):  # they have no screen for it, so name the new setting beside the pointer
                QToolTip.showText(QCursor.pos(), item.setting_text(control))

    def scroll_supply_dial(self, scene_pos, steps):
        if self._placement is not None or self._wire_start is not None or self._supply_drag is not None:
            return False
        item = self.item_at_part(scene_pos)
        if isinstance(item, MultimeterItem) and item.mode_at(item.mapFromScene(scene_pos)) is not None:
            self._meter_turn += steps
            if abs(self._meter_turn) >= 1 - 1e-6:
                self.supply_changed.emit(item.part.id, "mode", item.next_mode(1 if self._meter_turn > 0 else -1))
                self._meter_turn = 0.0
            return True
        if not isinstance(item, DialItem):
            return False
        control = item.control_at(item.mapFromScene(scene_pos))
        if control is None or control == "enabled":
            return False
        self._set_supply_dial(item, control, item.scroll_setting(control, steps))
        return True

    def hold_board_button(self, board, name, down) -> None:
        """Push a button that the board's sketch reads, or let it come up."""
        board.set_button(name, down)
        self.board_button.emit(board.uid, name, down)

    def release_board_buttons(self, *, all=False) -> bool:
        """Let go of the board's button under the mouse, or of every one that is down."""
        pressed, self._pressed_board_button = self._pressed_board_button, None
        held = [(board, name) for board in self.boards.values() for name in board.held_buttons] if all else [pressed] if pressed else []
        for board, name in held:
            self.hold_board_button(board, name, False)
        return bool(held)

    def release_board_reset(self) -> bool:
        board = next((board for board in self.boards.values() if board.reset_pressed), None)
        if board is None:
            return False
        board.set_reset_pressed(False)
        self.board_reset.emit(board.uid, False)
        return True

    def mouseDoubleClickEvent(self, event):
        if self.board_control_at(event.scenePos())[0] is not None:
            self.mousePressEvent(event)  # two quick clicks are two clicks on a plug or a button
            return
        item = self.item_at_part(event.scenePos())
        if self._wire_start is None and (self.handle_under(event.scenePos())[0] is not None or item is not None
                                         and item.click_settings(item.mapFromScene(event.scenePos()))):
            self.mousePressEvent(event)  # two quick clicks on a key or a switch are two clicks
            return
        if self._wire_start is None and isinstance(item, DialItem):
            control = item.control_at(item.mapFromScene(event.scenePos()))
            if control == "enabled":
                self.mousePressEvent(event)
                return
            if control is not None:
                self.finish_supply_drag()
                item.show_setting(None)
                self.supply_properties.emit(item.part.id, control)
                event.accept()
                return
        if (self.editable and self._wire_start is None and self.pin_at(event.scenePos())[1] is None
                and self._trace_at(event.scenePos()) is not None and not self._blocks_wire(item, event.scenePos())):
            self.clearSelection()
            self._begin_wire(self.joint_at(event.scenePos()) or self._snap_trace(self._trace_at(event.scenePos())), event)
            event.accept()
            return
        if item is not None and (self.editable or isinstance(item, ResistorItem) or item.part.GIVES):
            self.part_properties.emit(item.part.id)
            event.accept()
            return
        board = next((item for item in self.items(event.scenePos()) if isinstance(item, BoardItem)), None)
        if board is not None and board.pad_at(board.mapFromScene(event.scenePos())) is None:
            self.board_edit.emit(board.uid)
            event.accept()
            return
        if not self.editable:
            self.mousePressEvent(event)
            return
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event):
        if (not self.editable and (item := self.item_at_part(event.scenePos())) is not None
                and (key := item.hold_at(item.mapFromScene(event.scenePos()))) is not None):
            self.part_hold.emit(item.part.id, key)
        board, control = self.board_control_at(event.scenePos())
        if control in getattr(board, "buttons", ()):
            self.hold_board_button(board, control, control not in board.held_buttons)
        if not self.editable or self.cancel_placement() or self._cancel_wire():
            event.accept()
            return
        from main.qt.combo_popup import GlassMenu

        scene_pos = event.scenePos()
        item = self.item_at_part(scene_pos)
        trace = self._trace_at(scene_pos)
        parent = event.widget()
        board = next((item for item in self.items(scene_pos) if isinstance(item, BoardItem)), None)
        if item is None and board is not None and trace is None:
            menu = GlassMenu(parent)
            edit = menu.addAction("Edit sketch")
            usb = menu.addAction(f"{board.usb_action()} (U)") if not board.chip else None
            remove = menu.addAction("Delete board")
            chosen = menu.exec(event.screenPos())
            menu.deleteLater()
            if chosen is edit:
                self.board_edit.emit(board.uid)
            elif chosen is remove:
                self.part_deleted.emit(board.uid)
            elif usb is not None and chosen is usb:
                self.board_usb_toggled.emit(board.uid)
            event.accept()
            return
        if item is not None and (trace is None or self._blocks_wire(item, scene_pos)):
            menu = GlassMenu(parent)
            choices = {}
            for words, (name, value) in item.menu_settings().items():
                choices[act := menu.addAction(words)] = {name: value}
                act.setCheckable(True)
                act.setChecked(item.part.props[name] == value)
            if choices:
                menu.addSeparator()
            act_prop = menu.addAction("Draw on it" if isinstance(item, DrawingItem) else f"Properties — {item.part.LABEL}") if item.part.prop_defs() else None
            clockwise = menu.addAction(f"Rotate {item.TURN}° clockwise (R)")
            counterclockwise = menu.addAction(f"Rotate {item.TURN}° counterclockwise (Shift+R)")
            mirror = menu.addAction("Mirror horizontally (M)")
            menu.addSeparator()
            act_del = menu.addAction("Delete part")
            chosen = menu.exec(event.screenPos())
            menu.deleteLater()
            if chosen is act_del:
                self.part_deleted.emit(item.part.id)
            elif chosen in choices:
                self.setting_chosen.emit(item.part.id, choices[chosen])
            elif chosen is not None and chosen is act_prop:
                self.part_properties.emit(item.part.id)
            elif chosen in (clockwise, counterclockwise):
                self._rotate_part(item, item.TURN if chosen is clockwise else -item.TURN)
                self.edited.emit()
            elif chosen is mirror:
                self._mirror_part(item)
                self.edited.emit()
            event.accept()
            return
        if trace is not None:
            wire = self.wire_items[trace.uid]
            start = self._target_at(scene_pos)
            menu = GlassMenu(parent)
            act_joint = menu.addAction("Add joint")
            act_branch = menu.addAction("Branch from here")
            act_branch.setEnabled(isinstance(start, TracePoint) or (start is not None and start[0] == JUNCTION))
            menu.addSeparator()
            colors, act_edit_colors = wire_colors.add_menu(menu, wire.color_override)
            menu.addSeparator()
            act_straighten = menu.addAction("Straighten wire")
            act_del = menu.addAction("Delete wire")
            chosen = menu.exec(event.screenPos())
            menu.deleteLater()
            if chosen is act_joint:
                self._add_bend(trace, event)
            elif chosen is act_branch:
                self._begin_wire(start, event)
                self._wire_pressed = None
            elif chosen is act_del:
                self.remove_wire(trace.uid)
            elif chosen is act_straighten:
                self.lead_wire(trace.uid, ())
            elif chosen in colors:
                wire.color_override = colors[chosen]
                self._wire_styles_key = None
                wire.update()
                self.edited.emit()
            elif chosen is act_edit_colors:
                dialog = wire_colors.WireColorsDialog(parent)
                dialog.exec()
                dialog.deleteLater()
            event.accept()
            return
        super().contextMenuEvent(event)

    def keyPressEvent(self, event):
        if not self.editable:
            super().keyPressEvent(event)
            return
        if event.key() == Qt.Key.Key_Escape and (self.cancel_placement() or self._cancel_wire()):
            event.accept()
            return
        if self._wire_start is not None and event.key() == Qt.Key.Key_Backspace:
            if self._waypoints:
                self._waypoints.pop()
                self._draw_temp_wire()
            event.accept()
            return
        rotating = event.key() == Qt.Key.Key_R and event.modifiers() in (
            Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier)
        mirroring = event.key() == Qt.Key.Key_M and event.modifiers() == Qt.KeyboardModifier.NoModifier
        if self._wire_start is None and (rotating or mirroring):
            candidates = [self._placement] if self._placement is not None else self.selectedItems()
            items = [item for item in candidates if isinstance(item, PartItem)]
            for item in items:
                if mirroring:
                    self._mirror_part(item)
                else:
                    self._rotate_part(item, -item.TURN if event.modifiers() == Qt.KeyboardModifier.ShiftModifier else item.TURN)
            if items and self._placement is None:
                self.edited.emit()
            event.accept()
            return
        if self._placement is not None:
            event.accept()
            return
        if event.key() == Qt.Key.Key_U and not event.modifiers():
            for item in self.selectedItems():
                if isinstance(item, BoardItem):
                    self.board_usb_toggled.emit(item.uid)
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            selected = self.selectedItems()
            self._delete_wires(item.uid for item in selected if isinstance(item, WireItem))
            for item in selected:
                if isinstance(item, PartItem):
                    self.part_deleted.emit(item.part.id)
                elif isinstance(item, BoardItem):
                    self.part_deleted.emit(item.uid)
            event.accept()
            return
        super().keyPressEvent(event)

    def _rotate_part(self, item, angle):
        item.setRotation((item.rotation() + (-angle if item.mirrored else angle)) % 360)
        item.setPos(self._onto_holes(item, item.pos()))

    def _mirror_part(self, item):
        item.set_mirrored(not item.mirrored)
        item.setPos(self._onto_holes(item, item.pos()))

    # ── wire rubber band ─────────────────────────────────────────────────────
    def _aligned_wire_point(self, cursor, *neighbors):
        point = []
        for axis, coordinate in enumerate(cursor.toTuple()):
            nearby = min((end[axis] for end in neighbors), key=lambda value: abs(coordinate - value))
            point.append(nearby if abs(coordinate - nearby) < WIRE_GRID else snap(coordinate))
        return tuple(point)

    def _show_wire_alignment(self, point=None, *neighbors):
        guides = tuple(point[axis] if point is not None and any(
            point != end and point[axis] == end[axis] for end in neighbors) else None for axis in (0, 1))
        if guides != self._wire_guides:
            self._wire_guides = guides
            self.update()

    def _waypoint(self, cursor):
        start = self._wire_start
        origin = self._waypoints[-1] if self._waypoints else (
            start.point if isinstance(start, TracePoint) else self._terminal_point(start))
        return self._aligned_wire_point(cursor, origin)

    def _add_bend(self, trace, event) -> None:
        """Give the wire one more turn here. It follows the pointer until the next click."""
        route = self._routes[trace.uid]
        if (index := segment_at(route, trace.point)) is None:
            return
        self.clearSelection()
        self.wire_items[trace.uid].setSelected(True)  # so that all its bends show
        self._trace_gesture = TraceGesture(trace.uid, event.scenePos(), event.screenPos(), [*route[:index + 1], trace.point, *route[index + 1:]],
                                           index + 1, bend=True, dragging=True, added=True)

    def _begin_wire(self, start, event) -> None:
        """Lead a new wire away from a pin, a joint, or a place on a wire, which gets a joint when the new one is connected."""
        self._wire_start = start
        self._wire_pressed = event.screenPos()
        self._cursor_pos = event.scenePos()
        self._draw_temp_wire()

    def _draw_temp_wire(self) -> None:
        start = self._wire_start
        if start is None:
            return
        target = self._target_at(self._cursor_pos)
        cursor = self._waypoint(self._cursor_pos)
        color = theme.ok_color()
        key = (target if target is not None else cursor, tuple(self._waypoints), color)
        if key == self._preview_key:
            return
        self._preview_key = key
        draft_pad = (target if isinstance(target, tuple)
                     and isinstance(self.part_items.get(target[0]), BreadboardItem) else None)
        if draft_pad != self._draft_pad:
            self._draft_pad = draft_pad
            self.update()
        if self._temp_wire is None:
            self._temp_wire = QGraphicsPathItem()
            self._temp_wire.setZValue(20)
            self.addItem(self._temp_wire)
        first = start.point if isinstance(start, TracePoint) else self._terminal_point(start)
        last = (target.point if isinstance(target, TracePoint) else self._terminal_point(target)) if target else cursor
        self._show_wire_alignment(last, self._waypoints[-1] if self._waypoints else first)
        points = route_through(first, last, self._waypoints)
        uid = "preview"
        paths, _, _ = wire_paths({uid: points}, {uid: (start, target)}, {})
        path = paths[uid]
        if isinstance(start, TracePoint) or start[0] == JUNCTION:  # the joint it comes from
            path.addEllipse(QPointF(*first), 4, 4)
        if target is not None and target != start:
            path.addEllipse(QPointF(*last), 4, 4)
        pen = QPen(QColor(color), 2.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        self._temp_wire.setPath(path)
        self._temp_wire.setPen(pen)
        self._temp_wire.show()

    def _finish_wire(self, target) -> None:
        start, waypoints = self._wire_start, tuple(self._waypoints)
        self._cancel_wire()
        if uid := self._connect(start, target, waypoints, free=True):
            self.clearSelection()
            self.wire_items[uid].setSelected(True)

    def _connect(self, start, finish, waypoints=(), *, free=False) -> str | None:
        if start == finish or (isinstance(start, TracePoint) and isinstance(finish, TracePoint)
                               and start.uid == finish.uid):
            return
        fixed = dict(self._routes)
        endpoints = []
        cuts = {}
        for target in (start, finish):
            if not isinstance(target, TracePoint):
                if self._terminal_point(target) is None:
                    return
                endpoints.append(target)
                continue
            halves = split_route(fixed.get(target.uid, ()), target.point)
            if halves is None:
                return
            a, b = self.wire_signatures[target.uid]
            left, right = halves
            if len(left) == 1 or len(right) == 1:
                endpoints.append(a if len(left) == 1 else b)
            else:
                endpoints.append(target)
                cuts[target] = a, b, left, right
        if endpoints[0] == endpoints[1]:
            return
        if not cuts:
            return self.wire(*endpoints, waypoints=waypoints, free=free)
        for index, target in enumerate(endpoints):
            if isinstance(target, TracePoint):
                a, b, left, right = cuts[target]
                self._junction_counter += 1
                junction = (JUNCTION, str(self._junction_counter))
                self._junctions[junction] = target.point
                manual = target.uid in self._manual_routes
                color = self.wire_items[target.uid].color_override
                self._remove_wire(target.uid)
                first = self._insert_wire(a, junction, color=color)
                second = self._insert_wire(junction, b, color=color)
                fixed[first], fixed[second] = left, right
                if manual:
                    self._manual_routes[first], self._manual_routes[second] = left, right
                endpoints[index] = junction
        uid = self._insert_wire(*endpoints, waypoints=waypoints, free=free)
        self._route_wires(fixed)
        self.changed.emit()
        return uid

    # ── joints ───────────────────────────────────────────────────────────────
    def _arms(self, joint, routes) -> dict:
        """Every wire at a joint, as a route that starts there."""
        return {uid: routes[uid] if a == joint else routes[uid][::-1]
                for uid, (a, b) in self.wire_signatures.items() if joint in (a, b)}

    def _line_through(self, joint, near) -> tuple | None:
        """The two wires at a joint that are one line, and the way along both: what a drag slides the joint along.

        That is the pair which goes straight through. At a corner it is the first two, the halves of the wire that was cut.
        """
        arms = self._arms(joint, self._routes)
        towards = {uid: tuple((end > start) - (end < start) for start, end in zip(*arm[:2])) for uid, arm in arms.items()}
        pairs = [(first, second) for first, second in combinations(arms, 2)
                 if towards[first] == tuple(-way for way in towards[second])] or [tuple(arms)[:2]]
        lines = [(*pair, join_routes(arms[pair[0]][::-1], arms[pair[1]])) for pair in pairs if len(pair) == 2]

        def distance(line):
            return min(hypot(near[0] - x, near[1] - y) for x, y in (
                project_on_segment(a, b, near) for a, b in zip(line[2], line[2][1:])))
        return min(lines, key=distance, default=None)

    def _slide_joint(self, gesture, near) -> None:
        first, second, line = gesture.line
        point = slide_along(line, near)
        if point is None or point == self._junctions[gesture.joint]:
            return
        before, after = split_route(line, point)
        routes = dict(gesture.routes)
        for uid, arm in self._arms(gesture.joint, gesture.routes).items():
            arm = before[::-1] if uid == first else after if uid == second else follow_joint(arm, point)
            routes[uid] = arm if self.wire_signatures[uid][0] == gesture.joint else arm[::-1]
        self._junctions[gesture.joint] = point
        self._route_wires(routes, moving=True)

    def _settle_joint(self, gesture) -> None:
        """Keep the joint where it was dropped. A wire that would lie on the line it leaves finds a way of its own."""
        routes, line = dict(self._routes), gesture.line[:2]
        arms = self._arms(gesture.joint, routes)
        towards = {uid: tuple((end > start) - (end < start) for start, end in zip(*arm[:2])) for uid, arm in arms.items()}
        for uid in arms:
            if uid in self._manual_routes and (uid in line or towards[uid] not in {towards[other] for other in line}):
                self._manual_routes[uid] = routes[uid]
            elif uid not in line:
                self._manual_routes.pop(uid, None)
                del routes[uid]
        self._route_wires(routes)
        self.edited.emit()

    def _cancel_wire(self) -> bool:
        active = any(gesture is not None for gesture in (self._wire_start, self._trace_gesture, self._joint_gesture))
        self._wire_start = None
        self._wire_pressed = None
        self._preview_key = None
        self._show_wire_alignment()
        if self._draft_pad is not None:
            self._draft_pad = None
            self.update()
        self._waypoints.clear()
        gesture, self._trace_gesture = self._trace_gesture, None
        if gesture is not None and gesture.dragging:
            route = gesture.route
            self._route_wires({**self._routes, gesture.uid: [*route[:gesture.index], *route[gesture.index + 1:]] if gesture.added else route})
        gesture, self._joint_gesture = self._joint_gesture, None
        if gesture is not None and gesture.line is not None:
            self._junctions[gesture.joint] = gesture.point
            self._route_wires(gesture.routes)
        if self._temp_wire is not None:
            self.removeItem(self._temp_wire)
            self._temp_wire = None
        return active


def drawn_picture(area, paper, paint) -> QImage:
    """A picture of an area of the map or the schematic. A small one gets twice its size, so its texts stay readable."""
    scale = min(2, 2400 / max(area.width(), area.height()))
    target = QRectF(0, 0, round(area.width() * scale), round(area.height() * scale))
    image = QImage(target.size().toSize(), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(paper)
    with QPainter(image) as painter:
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        paint(painter, area, target)
    return image


GRID_LINES = 32  # of dots in one tile of the grid


class CircuitView(QGraphicsView):
    """An open map of the circuit without an edge or scrollbar.

    The left button selects: a drag from empty space draws a box around parts. The middle button moves the map
    from anywhere and the right button from empty space. The pointer is a hand only while the map moves.
    """

    ZOOM = (0.1, 8.0)  # the smallest and largest scale; Fit goes below it for a circuit that needs more room
    FIT_LIMIT = 4.0    # a single small part does not fill the whole view, and drawings stay sharp up to here
    FIT_MARGIN = 14    # pixels between the circuit and the edge of the view after Fit
    MOST_PIECES = 6    # areas that are drawn again one by one
    GRID_GAP = 4       # grid dots closer than this many pixels are thinned out

    def __init__(self, scene: CircuitScene, parent=None):
        super().__init__(parent)
        self.picture = QImage()  # the map without its charges, kept from frame to frame
        self._spare = QImage()  # where the kept picture goes when the map moves
        self._pictured = None  # the view that it belongs to
        self._stale = []  # the areas of the scene that changed since then
        self._surface = None  # the graphics card's own drawing area over the viewport, while it draws the map
        self.setScene(scene)
        QPixmapCache.setCacheLimit(max(QPixmapCache.cacheLimit(), 65536))  # KiB; the usual 10 MiB drops a large breadboard's picture
        self.setRenderHints(QPainter.RenderHint.Antialiasing |
                            QPainter.RenderHint.TextAntialiasing)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # The view has its own huge area. The scene keeps a small one, which is what makes finding items fast.
        self.setSceneRect(-MAP_REACH, -MAP_REACH, 2 * MAP_REACH, 2 * MAP_REACH)
        self.setBackgroundBrush(Qt.BrushStyle.NoBrush)
        self.viewport().setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)  # so the window behind it is not painted
        self.viewport().setMouseTracking(True)
        self.setObjectName("sim-canvas")
        self._band = QRubberBand(QRubberBand.Shape.Rectangle, self)
        self.rubberBandChanged.connect(self._show_band)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._framed = False
        self.engine_lock = nullcontext()
        self.drawing = None  # the `DrawingTools` while a person draws on the map
        self.frame_seconds = 0.0  # how long the last frame took to draw
        self._pan_at, self._pan_rest = None, QPoint()
        self._pan_button = Qt.MouseButton.NoButton
        self._right_panned = False  # Windows asks for the menu when the right button is released
        self._grid_tile = None
        self._zoom_delta = 0
        self._zoom_at = QPoint()
        self._zoom_timer = QTimer(self)
        self._zoom_timer.setSingleShot(True)
        self._zoom_timer.setInterval(16)
        self._zoom_timer.timeout.connect(self._apply_zoom)
        self.controls = QWidget(self)
        row = QHBoxLayout(self.controls)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(2)
        for text, name, action in (("−", "Zoom out", lambda: self.zoom(-1)), ("+", "Zoom in", lambda: self.zoom(1)),
                                   ("Fit", "Show the whole circuit (0)", self.frame_board),
                                   ("Capture", "Copy a picture of the whole circuit, to paste it into a chat with an AI", self.capture)):
            button = ActionButton(text, self.controls)
            button.setProperty("wiringZoom", True)
            button.setAccessibleName(name)
            button.setToolTip(name)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # the canvas keeps its keys
            button.setFixedSize({"Fit": 30, "Capture": 60}.get(text, 24), 25)
            button.clicked.connect(lambda _checked=False, run=action: run())
            row.addWidget(button)
        self.controls.adjustSize()

    def paintEvent(self, event):
        # The engine rests meanwhile. Every part and wire needs Python's own lock, and each time it would have to wait
        # until the engine gives it up, which made a frame of a large circuit take eight times as long.
        if self._surface is not None:
            return
        with self.engine_rests() as rests:
            began = time.perf_counter()
            if rests:
                self.draw_picture()
            with QPainter(self.viewport()) as painter:
                area = event.rect()
                painter.drawImage(0, 0, self.picture)
                painter.setRenderHints(self.renderHints())
                painter.setTransform(self.viewportTransform())
                self.scene().paint_charges(painter, self.mapToScene(area).boundingRect())
                painter.resetTransform()
                look.paint_well(painter, QRectF(self.viewport().rect()))
            self.frame_seconds = time.perf_counter() - began

    @contextmanager
    def engine_rests(self):
        """Hold the engine while the map is drawn. Tells False when it did not stop in time, because one step of a very large
        circuit can take long. The map then shows its last picture once more, so that the window always answers."""
        fits = (self._surface.has_picture if self._surface is not None else
                self.picture.size() == self.viewport().size() * self.viewport().devicePixelRatioF())
        rests = not hasattr(self.engine_lock, "acquire") or self.engine_lock.acquire(timeout=LONGEST_WAIT if fits else -1)
        try:
            yield rests
        finally:
            if not rests:
                QTimer.singleShot(0, self, self.redraw)
            elif hasattr(self.engine_lock, "release"):
                self.engine_lock.release()

    def setScene(self, scene) -> None:
        super().setScene(scene)
        self._pictured = None
        # `changed` without its arguments is CircuitScene's own signal.
        QObject.connect(scene, SIGNAL("changed(QList<QRectF>)"), self._changed)
        scene.charges_moved.connect(lambda area: self._surface.update() if self._surface else self.viewport().update(self._to_pixels(area)))

    def _changed(self, areas) -> None:
        # Qt reports a change of everything as the scene's own area, but the map goes on around that.
        if self._surface is not None:
            self._surface.update()  # the parts tell it themselves what is new about them
            return
        everything = self.scene().sceneRect()
        self._stale += [self.sceneRect() if area == everything else area for area in areas]
        if everything in areas:
            self.viewport().update()

    def redraw(self) -> None:
        (self._surface or self.viewport()).update()

    def use_graphics_card(self, surface) -> None:
        """Let this `MapSurface` draw the map from now on, or the processor again with None."""
        old, self._surface = self._surface, surface
        if old is not None:
            old.deleteLater()
        self._pictured, self.picture, self._spare = None, QImage(), QImage()
        # With a card nothing is drawn on the viewport itself, so Qt has nothing to follow there.
        self.setViewportUpdateMode(self.ViewportUpdateMode.MinimalViewportUpdate if surface is None else self.ViewportUpdateMode.NoViewportUpdate)
        if surface is not None:
            surface.setGeometry(self.viewport().geometry())
            surface.stackUnder(self._band)  # the first of everything that lies over the map
            surface.show()
        self.redraw()

    def _show_band(self, area: QRect, *_corners) -> None:
        self._band.setGeometry(area.translated(self.viewport().pos()))
        self._band.setVisible(not area.isEmpty())

    def scrollContentsBy(self, dx: int, dy: int) -> None:
        super().scrollContentsBy(dx, dy)
        self.redraw()

    def _to_pixels(self, area: QRectF) -> QRect:
        return self.mapFromScene(area).boundingRect().adjusted(-2, -2, 2, 2)

    def draw_picture(self) -> list[QRect]:
        """Bring the kept picture up to date, and say where it changed. That is everything after a zoom or a move.

        A map that only moved keeps what still shows of it, and draws the strips that came into view. A graphics card
        needs no such picture."""
        if self._surface is not None:
            return []
        viewport, scene = self.viewport(), self.scene()
        QCoreApplication.sendPostedEvents(scene, QEvent.Type.MetaCall)  # what Qt still wants to report as changed
        whole, ratio = viewport.rect(), viewport.devicePixelRatioF()
        pictured = whole.size(), ratio, self.viewportTransform(), theme.Theme.active_theme
        region = QRegion()
        if pictured != self._pictured and (fresh := self._moved_picture(pictured)) is None:
            if self._pictured is None or pictured[:2] != self._pictured[:2]:
                self.picture = QImage(whole.size() * ratio, QImage.Format.Format_RGB32)  # goes to the screen as it is
                self.picture.setDevicePixelRatio(ratio)
            self._pictured, areas = pictured, [whole]
        else:
            moved, self._pictured = pictured != self._pictured, pictured
            if moved:
                region += fresh
            for area in self._stale:
                region += self._to_pixels(area) & whole
            areas = [region.boundingRect()] if region.rectCount() > self.MOST_PIECES else list(region)
            if moved:
                self._draw_areas(areas)
                self._stale.clear()
                return [whole]
        self._stale.clear()
        if areas:
            self._draw_areas(areas)
        return areas

    def _moved_picture(self, pictured) -> QRegion | None:
        """Shift the kept picture to where the map is now, and say what is missing. None when it has to be drawn anew."""
        if (before := self._pictured) is None or (before[0], before[1], before[3]) != (pictured[0], pictured[1], pictured[3]):
            return None
        size, ratio, now, _ = pictured
        old = before[2]
        if (old.m11(), old.m12(), old.m21(), old.m22()) != (now.m11(), now.m12(), now.m21(), now.m22()):
            return None
        right, down = (now.dx() - old.dx()) * ratio, (now.dy() - old.dy()) * ratio
        if max(abs(right - round(right)), abs(down - round(down))) > 1e-3:
            return None  # between two pixels of the screen
        whole = QRect(QPoint(), size)
        step = QPoint(round(right / ratio), round(down / ratio))
        kept = whole & whole.translated(step)
        if kept.width() * kept.height() < whole.width() * whole.height() / 2:
            return None
        if self._spare.size() != self.picture.size() or self._spare.format() != self.picture.format():
            self._spare = QImage(self.picture.size(), self.picture.format())
        self._spare.setDevicePixelRatio(1)
        self.picture.setDevicePixelRatio(1)
        with QPainter(self._spare) as painter:
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
            painter.drawImage(QPoint(round(right), round(down)), self.picture)
        self.picture, self._spare = self._spare, self.picture
        self.picture.setDevicePixelRatio(ratio)
        return QRegion(whole) - QRegion(kept.adjusted(1, 1, -1, -1))  # the smoothing at the old edge had nothing beyond it

    def _draw_areas(self, areas) -> None:
        scene = self.scene()
        scene.still = True
        try:
            with QPainter(self.picture) as painter:
                painter.setRenderHints(self.renderHints())
                for area in areas:
                    painter.setClipRect(area)
                    self.render(painter, QRectF(area), area)
        finally:
            scene.still = False

    def showEvent(self, event):
        super().showEvent(event)
        if not self._framed:
            self._framed = True
            QTimer.singleShot(0, self, self.frame_board)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.controls.move(self.width() - self.controls.width() - 10, self.height() - self.controls.height() - 10)
        if self._surface is not None:
            self._surface.setGeometry(self.viewport().geometry())

    def drawn_rect(self) -> QRectF:
        """What can be seen of the circuit, without the room that the items keep around themselves for labels."""
        scene, area = self.scene(), QRectF()
        for board in scene.boards.values():
            area |= board.mapRectToScene(board.wire_body() | board.usb_hit_rect())
        for item in scene.part_items.values():
            area |= item.mapRectToScene(item.body().boundingRect() | item.wire_body())
        for wire in scene.wire_items.values():
            room = wire.MARKER_PADDING - 6  # its joints and moving charges are still seen
            area |= wire.sceneBoundingRect().adjusted(room, room, -room, -room)
        return area

    def frame_board(self) -> None:
        """Fill the view with the circuit."""
        self._zoom_timer.stop()
        self._zoom_delta = 0
        self.resetTransform()
        circuit = self.drawn_rect()
        if circuit.isEmpty():
            self.centerOn(400, 280)
            return
        view = self.viewport().rect().adjusted(self.FIT_MARGIN, self.FIT_MARGIN, -self.FIT_MARGIN, -self.FIT_MARGIN)
        scale = min(self.FIT_LIMIT, view.width() / circuit.width(), view.height() / circuit.height())
        self.scale(scale, scale)
        self.centerOn(circuit.center())
        self.redraw()

    def whole_picture(self) -> QImage:
        """The whole circuit as Fit shows it, sharp enough to read its labels, and without what is chosen."""
        scene, margin = self.scene(), self.FIT_MARGIN
        chosen = scene.selectedItems()
        with self.engine_lock:
            scene.blockSignals(True)
            try:
                scene.clearSelection()
                area = self.drawn_rect().adjusted(-margin, -margin, margin, margin)
                return drawn_picture(area, theme.map_color(), lambda painter, area, target: scene.render(painter, target, area))
            finally:
                for item in chosen:
                    item.setSelected(True)
                scene.blockSignals(False)

    def capture(self) -> None:
        """Put the picture on the clipboard."""
        button = next(button for button in self.controls.findChildren(ActionButton) if button.text() == "Capture")
        said = "There is nothing on the map yet."
        if not self.drawn_rect().isEmpty():
            QApplication.clipboard().setImage(self.whole_picture())
            said = "Picture copied. Paste it with Ctrl+V."
        QToolTip.showText(button.mapToGlobal(QPoint(0, -48)), said, button)

    def _drag_by(self, delta: QPoint) -> None:
        """Move the map after the pointer, by whole pixels of the screen, so that its picture can move along.

        On a screen at 125 % that is 4 pixels of ours at a time. The rest follows with the next move or at the end.
        """
        ratio, self._pan_rest = self.viewport().devicePixelRatioF(), self._pan_rest + delta
        whole = next((step for step in range(1, 9) if abs(step * ratio - round(step * ratio)) < 1e-3), 1)
        step = QPoint(*(int(rest / whole) * whole for rest in self._pan_rest.toTuple()))
        self._pan_rest -= step
        self._pan_by(step)

    def _pan_by(self, delta: QPoint) -> None:
        for bar, step in ((self.horizontalScrollBar(), delta.x()), (self.verticalScrollBar(), delta.y())):
            bar.setValue(bar.value() - step)

    def mousePressEvent(self, event):
        point = event.position().toPoint()
        self._right_panned = False
        if event.button() == Qt.MouseButton.MiddleButton or (event.button() == Qt.MouseButton.RightButton
                                                             and self._is_empty(point)):
            self._pan_at, self._pan_button = point, event.button()
            event.accept()
            return
        if self.drawing is not None and event.button() == Qt.MouseButton.LeftButton:
            self.drawing.press(event.position())
            event.accept()
            return
        # A box can select nothing while the circuit is locked.
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag if self.scene().editable
                         else QGraphicsView.DragMode.NoDrag)
        super().mousePressEvent(event)

    def _is_empty(self, point: QPoint) -> bool:
        """Whether nothing is under the pointer or following it, so the right button is free to move the map."""
        scene = self.scene()
        return (scene._placement is None and scene._wire_start is None and self.itemAt(point) is None
                and scene._trace_at(self.mapToScene(point)) is None)

    def mouseMoveEvent(self, event):
        if self._pan_at is not None and event.buttons() & self._pan_button:
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            self._right_panned = self._pan_button == Qt.MouseButton.RightButton
            point = event.position().toPoint()
            self._drag_by(point - self._pan_at)
            self._pan_at = point
            scene = self.scene()
            scene.move_placement(self.mapToScene(point))
            if scene._wire_start is not None:
                scene._cursor_pos = self.mapToScene(point)
                scene._draw_temp_wire()
            event.accept()
            return
        if self._pan_at is not None:
            self._end_pan()
        if self.drawing is not None:
            self.drawing.move_to(event.position(), bool(event.buttons() & Qt.MouseButton.LeftButton))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._pan_at is not None and event.button() == self._pan_button:
            self._end_pan()
            event.accept()
            return
        if self.drawing is not None and event.button() == Qt.MouseButton.LeftButton:
            self.drawing.release()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if self.drawing is not None:
            self.mousePressEvent(event)  # two quick dots
            return
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event):
        if self.drawing is not None or self._right_panned and event.reason() == QContextMenuEvent.Reason.Mouse:
            event.accept()
            return
        super().contextMenuEvent(event)

    def hideEvent(self, event):
        self._end_pan()
        self._zoom_timer.stop()
        self._zoom_delta = 0
        if self.scene() is not None:
            self.scene().release_board_reset()
            self.scene().release_board_buttons()
            self.scene().finish_supply_drag()
        super().hideEvent(event)

    def viewportEvent(self, event):
        scene = self.scene()
        if event.type() == QEvent.Type.Leave and scene is not None:
            scene.show_pin(None)
            if scene._placement is not None:
                scene._placement.hide()
        elif event.type() == QEvent.Type.UngrabMouse and scene is not None:
            scene.release_board_reset()
            scene.release_board_buttons()
            scene.finish_supply_drag()
        return super().viewportEvent(event)

    def _end_pan(self):
        if self._pan_at is not None:
            self._pan_at = None
            rest, self._pan_rest = self._pan_rest, QPoint()
            if not rest.isNull():
                self._pan_by(rest)
            self.viewport().unsetCursor()
            if self.drawing is not None:
                self.viewport().setCursor(Qt.CursorShape.CrossCursor)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self.drawing is not None:
            self.drawing.end()
            event.accept()
        elif event.key() == Qt.Key.Key_Escape and (self.scene().cancel_placement() or self.scene()._cancel_wire()):
            event.accept()
        elif event.key() in (Qt.Key.Key_Plus, Qt.Key.Key_Equal, Qt.Key.Key_Minus):
            self.zoom(-1 if event.key() == Qt.Key.Key_Minus else 1)
        elif event.key() == Qt.Key.Key_0:
            self.frame_board()
        else:
            super().keyPressEvent(event)

    def wheelEvent(self, event):
        angle = event.angleDelta().y()
        delta = angle or event.pixelDelta().y()
        if not delta:
            event.ignore()
            return
        if not event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            scene_pos = self.mapToScene(event.position().toPoint())
            if self.scene().scroll_supply_dial(scene_pos, delta / (120 if angle else 20)):
                event.accept()
                return
        self._zoom_delta += delta
        self._zoom_at = event.position().toPoint()
        if not self._zoom_timer.isActive():
            self._zoom_timer.start()
        event.accept()

    def _apply_zoom(self) -> None:
        delta, self._zoom_delta = self._zoom_delta, 0
        if delta:
            self._zoom_by(1.15 ** (delta / 120), self._zoom_at)
            self.scene().move_placement(self.mapToScene(self._zoom_at))

    def zoom(self, steps) -> None:
        """Zoom around the middle, in the same steps as the Schematic tab."""
        self._zoom_by(1.35 ** steps, self.viewport().rect().center())

    def _zoom_by(self, factor, anchor: QPoint) -> None:
        """Scale the map while the spot under ``anchor`` stays where it is."""
        scale = self.transform().m11()
        smallest, largest = self.ZOOM
        factor = min(max(largest, scale), max(min(smallest, scale), scale * factor)) / scale
        spot = self.mapToScene(anchor)
        self.scale(factor, factor)
        self._pan_by(anchor - self.mapFromScene(spot))
        self.redraw()

    def grid_size(self) -> tuple[int, int]:
        """The size of a tile of grid dots in pixels for this zoom, and the length it covers on the map."""
        scale, spread = self.transform().m11(), 1
        while CircuitScene.GRID * spread * scale < self.GRID_GAP:
            spread *= 2  # zoomed out, every second line of dots goes, again and again, or the grid would be a haze
        length = GRID_LINES * CircuitScene.GRID * spread
        return ceil(length * scale - 1e-6), length

    def grid_tile(self) -> tuple[QPixmap, int, int]:
        """A tile of grid dots for this zoom, with its size and length."""
        scale, lines, (size, length) = self.transform().m11(), GRID_LINES, self.grid_size()
        key = theme.glass_is_light(), size, length
        if self._grid_tile is None or self._grid_tile[0] != key:
            tile = QPixmap(size, size)
            tile.fill(Qt.GlobalColor.transparent)
            strong = theme.grid_color()
            faint = QColor(strong)
            faint.setAlpha(strong.alpha() // 2)
            dot = max(1, min(3, round(scale)))
            with QPainter(tile) as painter:
                spots = [line * size // lines for line in range(lines)]
                for row, y in enumerate(spots):
                    for column, x in enumerate(spots):
                        painter.fillRect(x, y, dot, dot, faint if row % 2 or column % 2 else strong)
            self._grid_tile = key, (tile, size, length)
        return self._grid_tile[1]

    def drawBackground(self, painter: QPainter, rect: QRectF) -> None:
        painter.fillRect(rect, theme.map_color())
        tile, size, length = self.grid_tile()
        # Count from the nearest tile, since a texture loses precision far from its origin.
        left, top = floor(rect.left() / length) * length, floor(rect.top() / length) * length
        painter.save()
        painter.translate(left, top)
        painter.scale(length / size, length / size)
        painter.setBrushOrigin(QPointF(-.5, -.5))
        ratio = size / length
        painter.fillRect(QRectF((rect.left() - left) * ratio, (rect.top() - top) * ratio,
                                rect.width() * ratio, rect.height() * ratio), QBrush(tile))
        painter.restore()
