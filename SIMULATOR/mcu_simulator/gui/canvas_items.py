"""Canvas graphics: the Arduino board, part drawings, wires.

Everything is vector-drawn and theme-aware; live values (LED brightness,
display framebuffers, servo angle, slider positions) come from the engine
part models via state().
"""

from __future__ import annotations

from functools import cache, lru_cache
from itertools import accumulate, product
import json
import math
import time
from pathlib import Path
from xml.etree import ElementTree

from PySide6.QtCore import QPointF, QRectF, QSizeF, Qt, QTimer
from PySide6.QtGui import (QBitmap, QBrush, QColor, QFont, QFontMetricsF, QLinearGradient,
                           QPainter, QPainterPath, QPainterPathStroker, QPen, QPixmap, QImage, QPolygonF,
                           QRadialGradient, QRegion, QTransform)
from PySide6.QtWidgets import QGraphicsItem, QGraphicsObject
from PySide6.QtSvg import QSvgRenderer

from gui import component_art, theme
from gui.card_painter import CHARGES
from gui.damage_art import StressMarks
from gui.wireless import value_text
from gui.wire_routes import GRID, PITCH, project_on_segment, snap
from sim.boards import CHIP_BOARDS
from sim.avr.machine import BOARD_PINS, I2C_PINS, SPI_PINS, UNO_3V3, UNO_GROUND, UNO_RESET, UNO_VCC, UNO_VIN
from sim.bluetooth import uuid_name
from sim.esp32 import ESP_BOARDS
from sim.pinhub import MCU
from sim.power import ATTINYS, BOARD_AMPS, MICROBITS
from sim.parts import create_part
from sim.parts.basic import BreadboardPart
from sim.parts.diodes import DIODES
from sim.parts.integrated import ACSupply, DCSupply, LogicIC
from sim.parts.meter import MultimeterPart
from sim.parts.wireless import WIRELESS, WifiRouterPart

POWER_WIRE_COLOR = "#d92626"
BOARD_BLUE = "#0f5f8f"
BOARD_BLUE_DK = "#0a4468"
MODEL_ART = Path(__file__).resolve().parents[3] / "src" / "assets" / "simulator_models"
BOARD_ART = MODEL_ART / "BOARDS"
UNO_ART = BOARD_ART / "Arduino-UNO-R3" / "arduino-uno-r3.svg"
PART_ART = MODEL_ART / "COMPONENTS"
# The parts that show one picture. Its file names the pins and says where they are.
PICTURES = {
    "rgbled": "LED/rgb-led", "button": "BASIC/pushbutton", "button-pressed": "BASIC/pushbutton-pressed",
    "ldr": "SENSORS/photoresistor-module", "dht22": "SENSORS/dht22", "servo-connector": "SERVO/servo-connector", "socket": "BASIC/pin-socket",
    **{f"led-{size}{lit}": f"LED/led-{size}{lit}" for size in ("3mm", "5mm") for lit in ("", "-lit")},
}

PIN_NAMES = {
    "button": {"P": "1.l", "P2": "1.r", "C": "2.r", "C2": "2.l"},
    "ldr": {"S": "AO"},
    "servo": {"SIG": "PWM", "VCC": "V+", "GND": "GND"},
    "dht22": {"DATA": "SDA"},
}


@cache
def picture(key: str) -> dict:
    """A picture of the parts folder: its text, its size, and the places that it names itself."""
    svg = (PART_ART / f"{PICTURES[key]}.svg").read_text(encoding="utf-8")
    root = ElementTree.fromstring(svg)
    return {"svg": svg, "size": (float(root.get("width")), float(root.get("height"))),
            "pins": json.loads(root.get("data-pins", "{}")), "lens": json.loads(root.get("data-lens", "null"))}


def _art_box(key: str, rect: QRectF) -> QRectF:
    width, height = picture(key)["size"]
    scale = min(rect.width() / width, rect.height() / height)
    result = QRectF(0, 0, width * scale, height * scale)
    result.moveCenter(rect.center())
    return result


def _art_point(key: str, box: QRectF, point) -> QPointF:
    width, height = picture(key)["size"]
    x, y = point
    return QPointF(box.x() + x * box.width() / width, box.y() + y * box.height() / height)


@lru_cache(maxsize=48)
def _picture_svg(key: str, tint: str = "", light: str = "") -> QSvgRenderer:
    svg = picture(key)["svg"]
    if tint:
        svg = svg.replace("#a10203", tint).replace("#a20304", light or tint)
    return QSvgRenderer(svg.encode("utf-8"))


def _paint_art(painter, key: str, box: QRectF, tint: str = "", light: str = "") -> None:
    _draw_svg(painter, _picture_svg(key, tint, light), box)


@lru_cache(maxsize=128)
def _drawn(svg: str) -> QSvgRenderer:
    return QSvgRenderer(svg.encode("utf-8"))


@lru_cache(maxsize=96)
def _svg_pixmap(renderer: QSvgRenderer, width: int, height: int) -> QPixmap:
    image = QPixmap(width, height)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        renderer.render(painter, QRectF(image.rect()))
    finally:
        painter.end()
    return image


def _draw_svg(painter: QPainter, renderer: QSvgRenderer, rect: QRectF) -> None:
    if hasattr(painter, "art"):
        painter.art(renderer, rect, _svg_pixmap)
        return
    resolution = _raster_resolution(painter)
    image = _svg_pixmap(renderer, math.ceil(rect.width() * resolution), math.ceil(rect.height() * resolution))
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    painter.drawPixmap(rect, image, QRectF(image.rect()))


def _thinned(scale: float) -> int:
    """Every how many charges one is drawn at this zoom."""
    return 1 if scale >= .5 else 2 if scale >= .25 else 4


def painter_scale(painter: QPainter) -> float:
    transform = painter.deviceTransform()
    return round(math.hypot(transform.m11(), transform.m12()), 6)


def _raster_resolution(painter: QPainter) -> int:
    return _resolution(painter_scale(painter))


def _resolution(scale: float) -> int:
    # shortcut: 4× art is resampled at extreme zoom, use visible tiles if higher detail is needed.
    return 1 if scale <= 1 else 2 if scale <= 2 else 4


def _terminal_focus(painter: QPainter, point: QPointF) -> None:
    """Draw the box around a pin, and leave the painter at a size where it can be seen on a zoomed-out map."""
    view = painter.worldTransform()
    scale = max(1.0, 1 / math.hypot(view.m11(), view.m12()))
    painter.translate(point)
    painter.scale(scale, scale)
    painter.translate(-point)
    painter.setPen(QPen(QColor(theme.accent()), 1.4))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(QRectF(point.x() - 5, point.y() - 5, 10, 10), 2, 2)


def paint_pin_label(painter: QPainter, item, pad, visible: QRectF) -> None:
    """The name of the pin under the pointer, on a tag beside its part, in the coordinates of the map.

    A tag has its own background, so the name can be read over any picture and any wire. It keeps its size on the screen."""
    if not (label := pad.label or pad.name):
        return
    zoom = painter_scale(painter) / painter.device().devicePixelRatioF()
    scale = min(max(zoom, 1.0), 1.4) / zoom
    font = QFont()
    font.setPointSizeF(9)
    font.setWeight(QFont.Weight.DemiBold)
    metrics = QFontMetricsF(font)
    width, height = (metrics.horizontalAdvance(label) + 14) * scale, (metrics.height() + 6) * scale
    spot = item.mapToScene(pad.pos)
    gap = max(10, 9 * scale)
    # On the side where the pin leaves its part, then wherever the whole tag is in view.
    above, below = QPointF(-width / 2, -gap - height), QPointF(-width / 2, gap)
    left, right = QPointF(-gap - width, -height / 2), QPointF(gap, -height / 2)
    body = item.mapRectToScene(item.wire_body())
    sides = sorted(((spot.y() - body.top(), above), (body.bottom() - spot.y(), below),
                    (spot.x() - body.left() + 4, left), (body.right() - spot.x() + 4, right)), key=lambda side: side[0])
    tags = [QRectF(spot + corner, QSizeF(width, height)) for _, corner in sides]
    tag = next((tag for tag in tags if visible.contains(tag)), tags[0])
    painter.save()
    painter.translate(tag.topLeft())
    painter.scale(scale, scale)
    box = QRectF(0, 0, width / scale, height / scale)
    painter.setPen(QPen(QColor(theme.accent()), 1.2))
    painter.setBrush(QColor(theme.Theme.BG_DARKEST))
    painter.drawRoundedRect(box, 5, 5)
    painter.setFont(font)
    painter.setPen(QColor(theme.Theme.TEXT_BRIGHT))
    painter.drawText(box, Qt.AlignmentFlag.AlignCenter, label)
    painter.restore()


def _trace_color(style, color=None) -> QColor:
    if color is not None:
        return QColor(color)
    if style.get("ground"):
        return QColor(Qt.GlobalColor.black)
    if style.get("power"):
        return QColor(POWER_WIRE_COLOR)
    return QColor(theme.ok_color())


PULSES = ((5, 8.5), (5, 3.5), (8, 3.5), (8, 8.5), (11, 8.5), (11, 3.5), (14, 3.5), (14, 8.5))  # the square wave of a PWM marker
PWM_HOLD_SECONDS = 0.5  # keep showing 0/255 when analogWrite() hits either end
DATA_HOLD_SECONDS = 1.0  # keep showing the bits of a data wire between two bytes


def pwm_label(duty: float) -> str:
    """A duty cycle on analogWrite()'s 0 to 255 scale."""
    return str(max(0, min(255, round(duty * 255))))


def is_pwm_label(label) -> bool:
    return isinstance(label, str) and label.isdigit()


class BitTrain:
    """The bits on a data wire, slow enough to read. A real wire carries a million in a second, so the charges are samples:
    each byte on them was the newest one as it set off, and each charge keeps the sign of its bit on the whole way."""
    KEPT = 256  # enough charges for the longest wire

    def __init__(self, bits: str, now: int):
        self.bits = bits  # of the newest byte
        self.heard = 0.0  # when it came
        self._signs, self._end = bits * (self.KEPT // len(bits)), now

    def advance(self, now: int) -> None:
        """Send off bytes until the charge that starts now has its bit. From a wire's far end one may start a little sooner."""
        while self._end <= now + 1:
            self._signs = self._signs[-self.KEPT:] + self.bits
            self._end += len(self.bits)

    @property
    def end(self) -> int:
        return self._end

    def sign(self, number: int) -> str:
        back = min(max(self._end - number, 1), len(self._signs))
        return "+" if self._signs[-back] == "1" else "−"


@lru_cache(maxsize=4)
def _both_signs(resolution: int) -> QPixmap:
    """A plus and a minus beside each other, for the graphics card, which picks one of them for each bit."""
    signs = [_flow_badge(sign, resolution) for sign in "+−"]
    both = QPixmap(2 * signs[0].width(), signs[0].height())
    both.fill(Qt.GlobalColor.transparent)
    with QPainter(both) as painter:
        for number, sign in enumerate(signs):
            painter.drawPixmap(QRectF(number * sign.width(), 0, sign.width(), sign.height()), sign, QRectF(sign.rect()))
    return both


@lru_cache(maxsize=96)
def _flow_badge(label: str, resolution: int) -> QPixmap:
    pwm = is_pwm_label(label)
    font = QFont()
    font.setPixelSize(8)
    font.setBold(True)
    width = math.ceil(QFontMetricsF(font).horizontalAdvance(label)) + 23 if pwm else 12
    image = QPixmap(width * resolution, 12 * resolution)
    image.fill(Qt.GlobalColor.transparent)
    with QPainter(image) as painter:
        painter.scale(resolution, resolution)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#e8f1fa"))
        center = QPointF(width / 2, 6)
        rect = QRectF(1, .5, width - 2, 11)
        if pwm:
            painter.drawRoundedRect(rect, 5.5, 5.5)
        else:
            painter.drawEllipse(center, 5, 5)
        ink = QPen(QColor("#233849"), 1.55)
        ink.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(ink)
        if pwm:
            painter.setFont(font)
            painter.drawText(rect.adjusted(14, 0, -3, 0), Qt.AlignmentFlag.AlignCenter, label)
            ink.setWidthF(1.2)
            ink.setCapStyle(Qt.PenCapStyle.SquareCap)
            ink.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
            painter.setPen(ink)
            painter.drawPolyline(QPolygonF([QPointF(x, y) for x, y in PULSES]))
        else:
            painter.drawLine(center - QPointF(2.4, 0), center + QPointF(2.4, 0))
            if label == "+":
                painter.drawLine(center - QPointF(0, 2.4), center + QPointF(0, 2.4))
    image.setDevicePixelRatio(resolution)
    return image


class Pad:
    """A clickable pin on a board or part."""

    __slots__ = ("name", "pos", "label", "terminal")

    def __init__(self, name: str, pos: QPointF, label: str = "", *, terminal: int | str | None = None,
                 snap_to_grid=True):
        self.name = name
        self.pos = QPointF(snap(pos.x()), snap(pos.y())) if snap_to_grid else pos
        self.label = label
        self.terminal = name if terminal is None else terminal


def on_pitch(points) -> list[QPointF]:
    """Pins at the distances a breadboard's holes have, with the first one on the wiring grid."""
    points = list(points)
    start = points[0]
    return [QPointF(snap(start.x()) + PITCH * round((point.x() - start.x()) / PITCH),
                    snap(start.y()) + PITCH * round((point.y() - start.y()) / PITCH)) for point in points]


def _silhouette(paint, rect: QRectF) -> QPainterPath:
    """What a drawing covers, as an area to click on. Shadows and glows do not count."""
    image = QImage(math.ceil(rect.width()), math.ceil(rect.height()), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    with QPainter(image) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(-rect.topLeft())
        paint(painter)
    area = QPainterPath()
    area.setFillRule(Qt.FillRule.WindingFill)
    area.addRegion(QRegion(QBitmap.fromImage(image.createAlphaMask(Qt.ImageConversionFlag.ThresholdDither))))
    area.translate(rect.topLeft())
    return area


@lru_cache(maxsize=128)
def _part_silhouette(kind: str, props: tuple) -> QPainterPath:
    item = make_part_item(create_part(kind, "", dict(props)))  # a new one: nothing glows or reads out
    return _silhouette(lambda painter: item.draw_body(painter, item.wire_body()), item.body_bounds())


RIM = 1.25  # how wide the line around a chosen part is


@lru_cache(maxsize=24)
def _rim(key: tuple, resolution: int, color: str) -> tuple[QPixmap, QRectF]:
    """A line around a drawing, in one color and with soft edges at any size: the drawing itself, spread out on all sides."""
    paint, rect = _RIM_DRAWINGS.pop(key)
    rect = rect.adjusted(-RIM - 1, -RIM - 1, RIM + 1, RIM + 1)
    shape = QImage(math.ceil(rect.width() * resolution), math.ceil(rect.height() * resolution), QImage.Format.Format_ARGB32_Premultiplied)
    shape.fill(Qt.GlobalColor.transparent)
    with QPainter(shape) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.scale(resolution, resolution)
        painter.translate(-rect.topLeft())
        paint(painter)
    with QPainter(shape) as painter:
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        painter.fillRect(shape.rect(), QColor(color))
    image = QPixmap(shape.size())
    image.fill(Qt.GlobalColor.transparent)
    with QPainter(image) as painter:
        for step in range(24):
            angle = math.tau * step / 24
            painter.drawImage(QPointF(math.cos(angle), math.sin(angle)) * RIM * resolution, shape)
    return image, rect


_RIM_DRAWINGS = {}  # what `_rim` has to draw when it does not have it yet


def _paint_rim(item, painter: QPainter, key: tuple, paint, rect: QRectF, finest: int = 4) -> None:
    """Mark a chosen part or board along its own drawing, from below it. Its readings are in the Inspector."""
    if item.isSelected():
        _RIM_DRAWINGS[key] = paint, rect
        image, place = _rim(key, min(finest, _raster_resolution(painter)), theme.accent())
        _RIM_DRAWINGS.pop(key, None)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawPixmap(place, image, QRectF(image.rect()))


class Repainted:
    """An item that the graphics card may have drawn. `drawn` is its drawing there, until something about its look changes."""
    drawn = None

    def forget_drawing(self) -> None:
        self.drawn = None

    def update(self, *area) -> None:
        self.drawn = None
        super().update(*area)

    def itemChange(self, change, value):
        self.drawn = None  # chosen, moved, turned, hidden or faded: Qt repaints these without `update`
        if change == QGraphicsItem.GraphicsItemChange.ItemZValueHasChanged and hasattr(self.scene(), "in_order"):
            self.scene()._order = None
        return super().itemChange(change, value)


class Keyed:
    """A part or board whose buttons and switches a key of the keyboard can work too, see `gui/trigger_keys.py`."""

    KEYS_ACROSS = 3  # how many of them stand side by side where a person chooses their keys

    def controls(self) -> dict[str, str]:
        """Its buttons and switches, {name: what a person calls it}. A part that is one itself needs no words for it."""
        return {}

    def flip(self, name) -> dict:
        """What a press changes on this switch. A button gives nothing, because it only stays down as long as the press."""
        return {}

    def with_key(self, name, words="") -> str:
        """The words for a control under the pointer, and its key."""
        key = self.trigger_keys.get(name)
        return words if not key else f"{words} ({key})" if words else f"Key {key}"


class PartItem(Repainted, Keyed, StressMarks, QGraphicsObject):
    """Base class: owns the engine part, draws body + pads, handles wiring."""

    PLUGS = True  # its pins fit the holes of a breadboard
    TURN = 45  # degrees that one press of R turns it
    DRAWS_LEGS = False  # draw_body() leads its legs to where the pins are
    ANIMATED = False  # it is drawn as often as the window can
    LETS_GO = {}  # what changes as the button is let go on one of its handles
    LOOKS = ("cols", "rows", "horn", "watts")  # the properties that change its outline

    def __init__(self, part, parent=None):
        super().__init__(parent)
        self.part = part
        self.setFlags(QGraphicsItem.GraphicsItemFlag.ItemIsMovable |
                      QGraphicsItem.GraphicsItemFlag.ItemIsSelectable |
                      QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges)
        self.setAcceptHoverEvents(True)
        self._pads: list[Pad] = []
        self._last_state = None
        self._last_props = {}
        self._last_live = False
        self.mirrored = False
        self.trigger_keys = {}  # which key of the keyboard works which of its controls()
        self._hit = None  # its look, and the area it covers with it
        self._layout_pads()
        self._straight = [pad.pos for pad in self._pads]  # where the drawing has its pins
        self._turn_around_middle()
        self.setZValue(5)

    # ── interface used by the canvas ─────────────────────────────────────────
    def pad_named(self, name: str) -> Pad | None:
        for pad in self._pads:
            if pad.name == name:
                return pad
        return None

    def pad_at(self, local: QPointF, radius: float = 9) -> Pad | None:
        pad = min(self._pads, key=lambda pad: (pad.pos - local).manhattanLength(), default=None)
        return pad if pad is not None and (pad.pos - local).manhattanLength() < radius else None

    def pads(self) -> list[Pad]:
        return self._pads

    # What a person moves on the map itself. Each gives the properties to change, as {name: value}.
    def handle_at(self, local) -> str | None:
        """What a press here takes hold of, until the button is let go."""
        return None

    def click_settings(self, local) -> dict:
        """What a click here changes."""
        return {}

    def menu_settings(self) -> dict:
        """What its menu offers to choose from, as {words: (property, value)}."""
        return {}

    def hold_at(self, local) -> str | None:
        """The key that a right click here keeps down in a run. A button has only one, without a name."""
        return None

    def refresh(self) -> None:
        state, live, props = self.part.state(), self.part.live, self.part.props
        if state != self._last_state or live != self._last_live or props != self._last_props:  # not every value shows in its state
            self._last_state, self._last_live, self._last_props = state, live, dict(props)
            self.update()

    def boundingRect(self) -> QRectF:
        return self.body_bounds()

    def body_bounds(self) -> QRectF:
        # Include contact hover labels around the component.
        w, h = self.part.SIZE
        return QRectF(-40, -25, w + 80, h + 63)

    def footprint(self) -> QRectF:
        """The room it takes when parts are placed one after the other."""
        w, h = self.part.SIZE
        return QRectF(-10, -10, w + 20, h + 36)

    def wire_body(self) -> QRectF:
        return QRectF(0, 0, *self.part.SIZE)

    def routing_body(self) -> QRectF:
        w, h = self.part.SIZE
        return QRectF(0, 0, snap(w), snap(h))

    def body(self) -> QPainterPath:
        """What the drawing covers: the area that a click takes hold of."""
        return _part_silhouette(self.part.KIND, self._look())

    def _look(self) -> tuple:
        return tuple((name, self.part.props[name]) for name in self.LOOKS if name in self.part.props)

    def _pin_reach(self) -> QPainterPath:
        """Where a press takes a pin, which can lie beside the drawing. It matches pad_at()."""
        reach = QPainterPath()
        for pad in self._pads:
            x, y = pad.pos.toTuple()
            reach.addPolygon(QPolygonF([QPointF(x, y - 9), QPointF(x + 9, y), QPointF(x, y + 9), QPointF(x - 9, y)]))
            reach.closeSubpath()
        return reach

    def shape(self) -> QPainterPath:
        """The drawing itself and the reach of its pins, so a press beside the part does not take it."""
        look = self._look()
        if self._hit is None or self._hit[0] != look:
            area = QPainterPath(self.body())
            area.addPath(self._pin_reach())
            self._hit = look, area
        return self._hit[1]

    def _layout_pads(self) -> None:
        key = self.art_key()
        box = _art_box(key, self.wire_body())
        pins = picture(key)["pins"]
        names = PIN_NAMES.get(self.part.KIND, PIN_NAMES.get(key, {}))
        terminals = self.part.terminals()
        spots = on_pitch(_art_point(key, box, pins[names.get(name, name)]) for name in terminals)
        self._pads = [Pad(name, spot, info.get("label", name)) for spot, (name, info) in zip(spots, terminals.items())]

    def fits_holes(self) -> bool:
        """Whether its pins can stand in a breadboard, the way it is turned now."""
        return self.PLUGS and (not self.rotation() % 90 or len(self._pads) == 2)

    def _bend_legs(self) -> None:
        """Turned by 45°, the pins would lie between the lanes of the wires. So each one moves to the next place for a wire.

        The two leads of a resistor or an LED bend to the holes of a breadboard. A stiff row of pins does not fit there.
        """
        for pad, spot in zip(self._pads, self._straight):
            pad.pos = spot
        if self.rotation() % 90 and self._pads:
            spots = [self.mapToScene(spot) - self.pos() for spot in self._straight]
            bent = on_pitch(spots) if len(spots) == 2 else [QPointF(snap(spot.x()), snap(spot.y())) for spot in spots]
            for pad, spot in zip(self._pads, bent):
                pad.pos = self.mapFromScene(self.pos() + spot)
        self._hit = None

    def art_key(self) -> str:
        return self.part.KIND

    # ── painting ─────────────────────────────────────────────────────────────
    def caption(self) -> str:
        """What messages, the schematic and the parts list call it. The map itself shows no names."""
        return self.part.LABEL

    def _upright_transform(self, anchor: QPointF, tilt: float = 0.0) -> QTransform:
        # The orthogonal part transform can be inverted by transposing its axes.
        orientation = self.sceneTransform()
        inverse = QTransform(orientation.m11(), orientation.m21(),
                             orientation.m12(), orientation.m22(), 0, 0)
        return QTransform.fromTranslate(-anchor.x(), -anchor.y()) * QTransform().rotate(tilt) * inverse * QTransform.fromTranslate(
            anchor.x(), anchor.y())

    def _draw_label(self, painter: QPainter, area: QRectF, text: str,
                    alignment=Qt.AlignmentFlag.AlignCenter) -> None:
        painter.save()
        painter.setTransform(self._upright_transform(area.center()), combine=True)
        painter.drawText(area, alignment, text)
        painter.restore()

    def _upright_display(self, painter: QPainter, area: QRectF) -> QRectF:
        area = QRectF(area)  # its own, or every drawing of a turned display would make the glass smaller for the next one
        center = area.center()
        if self.rotation() % 90:  # it lies slanted in its frame, never upside down
            row = self.sceneTransform().map(QPointF(1, 0)) - self.sceneTransform().map(QPointF(0, 0))
            tilt = (math.degrees(math.atan2(row.y(), row.x())) + 90) % 180 - 90
            painter.setTransform(self._upright_transform(center, tilt), combine=True)
            return area
        painter.setTransform(self._upright_transform(center), combine=True)
        if self.rotation() % 180:
            scale = min(area.width(), area.height()) / max(area.width(), area.height())
            area.setSize(area.size() * scale)
            area.moveCenter(center)
        return area

    def set_mirrored(self, mirrored: bool) -> None:
        if mirrored != self.mirrored:
            self.mirrored = mirrored
            self._turn_around_middle()

    def _turn_around_middle(self) -> None:
        """Turn and flip around the middle of what the part is now. A project only keeps its place, its turn and its
        properties, so a part that took another size has to stand as it would after opening the project again."""
        center = self.wire_body().center()
        middle = QPointF(snap(center.x()), snap(center.y()))
        self._turn_around(middle, middle)

    def _turn_around(self, middle: QPointF, flipped: QPointF) -> None:
        self.setTransformOriginPoint(middle)
        self.setTransform(QTransform(-1, 0, 0, 1, 2 * flipped.x(), 0) if self.mirrored else QTransform())

    def pins_around(self, middle: QPointF, flipped: QPointF, pins):
        """What ``pins`` finds while the part turns around one place and flips around another."""
        self._turn_around(middle, flipped)
        self._bend_legs()
        found = pins()
        self._turn_around_middle()
        self._bend_legs()
        return found

    def _take_shape(self) -> None:
        """Take the size and the pins that the properties ask for now. The first pin stays where it is, with its wires."""
        pin = self.mapToScene(self._pads[0].pos)
        self.prepareGeometryChange()
        self._layout_pads()
        self._straight = [pad.pos for pad in self._pads]
        self._turn_around_middle()
        self._bend_legs()
        self.moveBy(*(pin - self.mapToScene(self._pads[0].pos)).toTuple())
        if self.scene() is not None:
            self.scene().pins_changed(self)

    def paint(self, painter: QPainter, option, widget=None) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.part.SIZE
        if self.isSelected():
            self._paint_chosen(painter)
        if self.rotation() % 90 and not self.DRAWS_LEGS:
            painter.setPen(QPen(QColor("#8d9296"), 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            for pad, spot in zip(self._pads, self._straight):
                painter.drawLine(spot, pad.pos)
        self.draw_body(painter, QRectF(0, 0, w, h))
        self.paint_stress(painter, self.stress_area())

    def _paint_chosen(self, painter: QPainter) -> None:
        if self.rotation() % 90:  # its legs bend to the next holes, which the drawing does not know
            painter.setPen(QPen(QColor(theme.accent()), 2.4 + 2 * RIM, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            for pad, spot in zip(self._pads, self._straight):
                painter.drawLine(spot, pad.pos)
        kind, props = self.part.KIND, self._look()

        def draw(target):
            item = make_part_item(create_part(kind, "", dict(props)))  # a new one: nothing glows or reads out
            item.draw_body(target, item.wire_body())
        _paint_rim(self, painter, (kind, props), draw, self.body_bounds())

    def paint_pin_focus(self, painter: QPainter, pad: Pad) -> None:
        _terminal_focus(painter, pad.pos)

    def stress_area(self) -> QRectF:
        return self.wire_body()

    def draw_body(self, painter: QPainter, rect: QRectF) -> None:
        key = self.art_key()
        _paint_art(painter, key, _art_box(key, rect))

    # ── events ───────────────────────────────────────────────────────────────
    def itemChange(self, change, value):
        if change in (QGraphicsItem.GraphicsItemChange.ItemRotationChange,
                      QGraphicsItem.GraphicsItemChange.ItemTransformChange):
            self.prepareGeometryChange()
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionChange:
            scene = self.scene()
            if scene is not None and hasattr(scene, "seat"):
                return scene.seat(self, value)
        if change in (QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged,
                      QGraphicsItem.GraphicsItemChange.ItemRotationHasChanged,
                      QGraphicsItem.GraphicsItemChange.ItemTransformHasChanged):
            if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
                self.part.canvas_position = (self.pos().x(), self.pos().y())
            else:
                self._bend_legs()
            if hasattr(self.scene(), "schedule_wire_layout"):
                self.scene().schedule_wire_layout(self)
        return super().itemChange(change, value)


LED_COLORS = {  # what each one of `sim/parts/basic.py::LED_TYPES` looks like
    "infrared": "#8f6cc9", "red": "#ff5a52", "orange": "#ff9a3c", "yellow": "#ffd94a", "yellow-green": "#b9e83f",
    "green": "#5ade7c", "blue": "#5aa8ff", "uv-a": "#8a63ff", "white": "#f2f6fa", "pink": "#ff7fc4", "purple": "#c06aff",
}
INFRARED_GLOW = .3  # the faint violet that a phone's camera shows, so that somebody can tell that it is on


def _light_glow(painter, center: QPointF, color: QColor, radius: float, brightness: float, share=.4, middle=.5) -> None:
    """Light around a point. It falls to this share of its brightness in the middle, and to nothing at the radius."""
    if hasattr(painter, "light"):  # the graphics card makes light by itself
        painter.light(center, color, radius, brightness, brightness * share, middle)
        return
    gradient = QRadialGradient(center, radius)
    for stop, alpha in ((0.0, brightness), (middle, brightness * share), (1.0, 0.0)):
        color.setAlphaF(alpha)
        gradient.setColorAt(stop, color)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QBrush(gradient))
    painter.drawEllipse(center, radius, radius)


class LedItem(PartItem):
    DRAWS_LEGS = True
    LOOKS = "size",

    def _picture(self) -> dict:
        return picture(self.art_key())

    def art_key(self) -> str:
        return f"led-{self.part.props['size'].replace(' ', '')}"

    def _layout_pads(self) -> None:
        pins = self._picture()["pins"]
        self._pads = [Pad(name, QPointF(*pins[name]), info["label"]) for name, info in self.part.terminals().items()]

    def pad_at(self, local: QPointF, radius: float = 9) -> Pad | None:
        pad = super().pad_at(local, radius)
        return pad or next((lead for lead in self._pads if self._lead(lead).contains(local)), None)

    @staticmethod
    def _lead(pad: Pad) -> QRectF:
        return QRectF(pad.pos.x() - 3, 52, 6, max(13, pad.pos.y() - 52))

    def _pin_reach(self) -> QPainterPath:
        reach = super()._pin_reach()
        for pad in self._pads:
            reach.addRect(self._lead(pad))
        return reach

    def body_bounds(self) -> QRectF:
        return super().body_bounds().adjusted(-12, -27, 12, 0)

    def routing_body(self) -> QRectF:
        return super().routing_body().adjusted(0, 0, 0, -30)  # its wires pass between the legs

    def draw_body(self, painter, rect):
        state, key = self._last_state or self.part.state(), self.art_key()
        color = QColor(LED_COLORS[state["color"]])
        bright = state["display_brightness"] ** 0.70 if not state["broken"] else 0.0
        if state["color"] == "infrared":
            bright *= INFRARED_GLOW
        center, reach = QPointF(*self._picture()["lens"]), 1.0 if state["size"] == "5 mm" else .7
        if bright:
            _light_glow(painter, center, QColor(color), (38 + 18 * bright) * reach, bright * 0.86)
        painter.setPen(QPen(QColor("#9aa3a9"), 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        for pad, (x, y) in zip(self._pads, self._picture()["pins"].values()):
            if pad.pos != QPointF(x, y):  # turned by 45°, its legs bend to the next holes
                painter.drawLine(QPointF(x, y - 3), pad.pos)
        _paint_art(painter, key, rect, color.darker(200).name())
        if bright:
            painter.save()
            painter.setOpacity(painter.opacity() * bright)
            _paint_art(painter, f"{key}-lit", rect, color.name(), color.lighter(135).name())
            painter.restore()
            _light_glow(painter, center, color.lighter(270), 21 * reach, bright)

    def stress_area(self):
        area = QRectF(0, 0, 40, 40)
        area.moveCenter(QPointF(*self._picture()["lens"]))
        return area


class RgbLedItem(PartItem):
    DRAWS_LEGS = True
    BOX = QRectF(0, 0, 59, 101.65)  # as large as a single LED: its drawing ends in empty space
    PIN_X = {"R": 10, "COM": 25, "G": 40, "B": 55}

    def _layout_pads(self) -> None:
        self._pads = [Pad(name, QPointF(self.PIN_X[name], 75), info["label"])
                      for name, info in self.part.terminals().items()]

    def routing_body(self) -> QRectF:
        return super().routing_body().adjusted(0, 0, 0, -20)

    def draw_body(self, painter, rect):
        state = self._last_state or self.part.state()
        channels = [state["display_channels"][channel] for channel in "RGB"]
        box = self.BOX
        painter.setPen(QPen(QColor("#8c8c8c"), 2.2))
        for pad in self._pads:  # its legs are spread to the distance of a breadboard's holes
            painter.drawLine(_art_point("rgbled", box, picture("rgbled")["pins"][pad.name]) - QPointF(0, 3), pad.pos)
        center = _art_point("rgbled", box, picture("rgbled")["lens"])
        if strongest := max(channels):
            color = QColor.fromRgbF(*(value / strongest for value in channels))
            bright = strongest ** 0.70
            _light_glow(painter, center, color, 34, bright * 0.86)
        _paint_art(painter, "rgbled", box)
        if strongest:
            _light_glow(painter, center, color, 21, bright)


class ButtonItem(PartItem):
    def hold_at(self, local):
        return ""

    def controls(self):
        return {"pressed": ""}

    def hoverMoveEvent(self, event):
        super().hoverMoveEvent(event)
        self.setToolTip(self.with_key("pressed"))

    def draw_body(self, painter, rect):
        state = self.part.state()
        key = "button-pressed" if state["pressed"] else "button"
        _paint_art(painter, key, _art_box("button", rect))
        if state["held"]:
            painter.setPen(QPen(QColor(theme.accent()), 2.4))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(rect.center(), 13, 13)


class PrintedItem(PartItem):
    """A part whose drawing follows from its values, in `gui/component_art.py`."""

    def art(self) -> str:
        raise NotImplementedError

    def refresh(self) -> None:
        if (art := self.art()) != self._last_state:
            self._last_state = art
            self.update()

    def draw_body(self, painter, rect):
        _draw_svg(painter, _drawn(self.art()), rect)


class ResistorItem(PrintedItem):
    DIGIT_COLORS = ("#1c1c21", "#804321", "#d73638", "#ef8223", "#f5d23d",
                    "#279250", "#2967c1", "#8c4ca7", "#78818e", "#f0f2f5")
    GOLD = "#c59b31"
    MULTIPLIER_COLORS = ("#aab6c3", GOLD, *DIGIT_COLORS)

    @classmethod
    def band_colors(cls, ohms: float) -> tuple[str, ...]:
        two_digits = f"{ohms:.1e}"
        code = two_digits if float(two_digits) == ohms else f"{ohms:.2e}"
        significant, exponent = code.split("e")
        digits = significant.replace(".", "")
        power = int(exponent) - (len(digits) - 1)
        multiplier = cls.MULTIPLIER_COLORS[power + 2]
        tolerance = cls.GOLD if len(digits) == 2 else cls.DIGIT_COLORS[1]
        digit_colors = tuple(cls.DIGIT_COLORS[int(digit)] for digit in digits)
        return (*digit_colors, multiplier, tolerance)

    def caption(self) -> str:
        return self.part.resistance_label()

    def _layout_pads(self) -> None:
        self._pads = [Pad(name, QPointF(x, 10), info["label"])
                      for x, (name, info) in zip((0, 60), self.part.terminals().items())]

    def art(self) -> str:
        part = self.part
        return component_art.resistor(part.props["watts"], self.band_colors(part.resistance), part.resistance_label())


@cache
def _breadboard_svg(kind: str) -> tuple[QSvgRenderer, dict[str, QPointF]]:
    root = ElementTree.parse(PART_ART / "BREADBOARDS" / f"{kind}.svg").getroot()
    rails = {"tp": "T+", "tn": "T-", "bp": "B+", "bn": "B-"}
    scale = PITCH / 10  # the drawing's holes are 10 units apart
    holes = root.findall(".//{*}use")
    first = next(hole for hole in holes if hole.get("id") == "a1")
    x, y = float(first.get("x")), float(first.get("y"))
    centers = {}
    for hole in holes:
        label = hole.get("id", "")
        row = label.rstrip("0123456789")
        name = rails.get(row, row.upper()) + label[len(row):]
        # Every hole, the rails included, lies on one lattice: a part can stand in a rail and a strip at once.
        column, line = (math.floor((float(hole.get(axis)) - start) / 10 + .5) for axis, start in (("x", x), ("y", y)))
        center = QPointF(snap(x * scale) + column * PITCH, snap(y * scale) + line * PITCH)
        # Draw each socket at its wire anchor without changing the source SVG.
        hole.set("x", str(center.x() / scale))
        hole.set("y", str(center.y() / scale))
        centers[name] = center
    return QSvgRenderer(ElementTree.tostring(root)), centers


class BreadboardItem(PartItem):
    PLUGS = False
    TURN = 90  # shortcut: slanted holes would leave the wiring grid, give them places of their own if anybody asks
    LEGACY_ROWS = ("T+", "T-", *"ABCDEFGHIJ", "B+", "B-")

    def __init__(self, part, parent=None):
        super().__init__(part, parent)
        self.setZValue(2)
        self.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)

    def _layout_pads(self):
        if self.part.KIND == BreadboardPart.KIND:
            for index, row in enumerate(self.LEGACY_ROWS):
                gaps = int(index >= 2) + 2 * int(index >= 7) + int(index >= 12)
                y = (1 + index + gaps) * PITCH
                for column in self.part.COLUMNS:
                    name = f"{row}{column}"
                    self._pads.append(Pad(name, QPointF(45 + (column - 1) * PITCH, y), name))
        else:
            _, centers = _breadboard_svg(self.part.KIND)
            self._pads = [Pad(name, center, name) for name, center in centers.items()]
        self._pads_by_name = {pad.name: pad for pad in self._pads}
        self._holes = {pad.pos.toTuple(): pad for pad in self._pads}

    def pad_named(self, name):
        return self._pads_by_name.get(name)

    def hole_near(self, local: QPointF) -> Pad | None:
        """The hole whose square of the lattice this point is in."""
        start = self._pads[0].pos
        return self._holes.get((start.x() + PITCH * round((local.x() - start.x()) / PITCH),
                                start.y() + PITCH * round((local.y() - start.y()) / PITCH)))

    def pad_at(self, local):
        hole = self.hole_near(local)
        return hole if hole is not None and (hole.pos - local).manhattanLength() < PITCH / 2 else None

    def _pin_reach(self):
        return QPainterPath()  # its holes are all on the board itself

    def paint_strip(self, painter, name, color):
        painter.setPen(QPen(color, 1.3))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for hole in self.part.connected_holes(name):
            painter.drawEllipse(self.mapToScene(self._pads_by_name[hole].pos), 6, 6)

    def draw_body(self, painter, rect):
        if self.part.KIND != BreadboardPart.KIND:
            art, _ = _breadboard_svg(self.part.KIND)
            _draw_svg(painter, art, rect)
            return
        painter.setPen(QPen(QColor("#a59b87"), 1.3))
        painter.setBrush(QColor("#eee8db"))
        painter.drawRoundedRect(rect, 7, 7)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#d4cebf"))
        gutter = (self.pad_named("E1").pos.y() + self.pad_named("F1").pos.y()) / 2
        painter.drawRoundedRect(QRectF(9, gutter - 7, rect.width() - 18, 14), 3, 3)

        font = QFont()
        font.setPixelSize(12)
        painter.setFont(font)
        for row in self.LEGACY_ROWS:
            point = self.pad_named(f"{row}1").pos
            if row.endswith(("+", "-")):
                color = QColor("#b3423a" if row.endswith("+") else "#356f9a")
                painter.setPen(QPen(color, 1.2))
                painter.drawLine(QPointF(33, point.y() + 7), QPointF(rect.right() - 16, point.y() + 7))
                label = "+" if row.endswith("+") else "−"
            else:
                painter.setPen(QColor("#605c51"))
                label = row
            self._draw_label(painter, QRectF(12, point.y() - 8, 14, 16), label)

        font.setPixelSize(10)
        painter.setFont(font)
        painter.setPen(QColor("#605c51"))
        for column in self.part.COLUMNS:
            x = self.pad_named(f"A{column}").pos.x()
            self._draw_label(painter, QRectF(x - 8, gutter - 7, 16, 14), str(column))

        for pad in self._pads:
            _paint_art(painter, "socket", QRectF(pad.pos.x() - 5, pad.pos.y() - 5, 10, 10))


class DiodeItem(PrintedItem):
    def _layout_pads(self) -> None:
        self._pads = [Pad(name, QPointF(x, 10), info["label"])
                      for x, (name, info) in zip((0, 60), self.part.terminals().items())]

    def caption(self) -> str:
        volts = self.part.props.get("voltage")
        return self.part.LABEL if volts is None else f"{volts:g} V {self.part.LABEL.removesuffix(' diode')}"

    def art(self) -> str:
        return component_art.diode(self.part.KIND, self.part.props.get("voltage"))


class CapacitorItem(PrintedItem):
    # The drawing, where its leads end, and how many characters of its value fit in full size.
    CASES = {"capacitor-ceramic": ("ceramic", (10, 25), 3), "capacitor-film": ("film", (10, 40), 6),
             "capacitor-electrolytic": ("electrolytic", (10, 25), 7), "capacitor-tantalum": ("tantalum", (10, 25), 3),
             "capacitor-super": ("super", (10, 40), 6)}

    def _layout_pads(self) -> None:
        self._pads = [Pad(name, QPointF(x, self.part.SIZE[1]), info["label"])
                      for x, (name, info) in zip(self.CASES[self.part.KIND][1], self.part.terminals().items())]

    def caption(self) -> str:
        return f"{self.part.spec().partition(',')[0]} {self.part.LABEL.lower()}"

    def art(self) -> str:
        part = self.part
        name, _, room = self.CASES[part.KIND]
        value, volts = part.spec().replace(" ", "").split(",")
        value = (component_art.capacitor_code(part.farads) if name == "ceramic" else
                 value.removesuffix("µF") if name == "tantalum" else value)
        return component_art.capacitor(name, value, volts, room)


def servo_readout(state: dict) -> str:
    if not state["powered"]:
        return "No power"
    if "rpm" not in state:
        return f"{state['angle']:.0f}°"
    rpm = state["rpm"]
    if not rpm:
        return "Stopped"
    direction = "CW" if rpm > 0 else "CCW"
    return f"{abs(rpm):.0f} RPM {direction}"


SERVO_HORN_FILES = {
    "servo": {"1 arm": "servo-one-arm.svg", "2 arms": "servo-two-arms.svg",
              "4 arms": "servo-four-arms.svg"},
    "servo-360": {"2 arms": "servo-360-two-arms.svg", "4 arms": "servo-360-black-four-arms.svg",
                  "6 arms": "servo-360-black-six-arms.svg", "Disc": "servo-360-disc.svg"},
}


@cache
def _servo_art(kind: str, horn_style: str) -> tuple[QSvgRenderer, QSvgRenderer] | None:
    path = PART_ART / kind.upper() / SERVO_HORN_FILES[kind][horn_style]
    try:
        source = path.read_bytes()
    except OSError:
        return None
    # The supplied SVGs mark the horn layer so the body can stay fixed.
    body, marker, horn = source.partition(b"<!-- Servo horn -->")
    if not marker:
        return None
    start = body.index(b"<svg ")
    header = body[start:body.index(b">", start) + 1]
    housing, arm = QSvgRenderer(body + b"</svg>"), QSvgRenderer(header + horn)
    return (housing, arm) if housing.isValid() and arm.isValid() else None


class ServoItem(PartItem):
    ART_PIVOT = QPointF(200.15, 173.19)
    MOTOR_X = 126
    MOTOR_SCALE = 0.2475

    def _layout_pads(self):
        key = "servo-connector"
        connector = picture(key)
        pins = connector["pins"]
        x, y = pins["V+"]
        scale = PITCH / (pins["PWM"][1] - y)
        w, h = connector["size"]
        self._connector_box = QRectF(-x * scale, 60 - y * scale, w * scale, h * scale)
        self._pads = [Pad(name, _art_point(key, self._connector_box, pins[PIN_NAMES["servo"][name]]),
                          data["label"]) for name, data in self.part.terminals().items()]

    def pad_at(self, local: QPointF, radius: float = 9) -> Pad | None:
        return super().pad_at(local, radius) or next((pad for pad in self._pads
            if 0 <= local.x() - pad.pos.x() <= 24 and abs(local.y() - pad.pos.y()) <= 4), None)

    def draw_body(self, painter, rect):
        state = self._last_state or self.part.state()
        _paint_art(painter, "servo-connector", self._connector_box)
        horn = self.part.props["horn"]
        if horn not in self.part.horn.choices:
            horn = self.part.horn.default
        if art := _servo_art(self.part.KIND, horn):
            housing, arm = art
            view = housing.viewBoxF()
            offset = (self.ART_PIVOT - view.topLeft()) * self.MOTOR_SCALE
            box = QRectF(self.MOTOR_X - offset.x(), 1.5, view.width() * self.MOTOR_SCALE,
                         view.height() * self.MOTOR_SCALE)
            pivot = box.topLeft() + offset
            _draw_svg(painter, housing, box)
            rotation = state["angle"] - 90
            painter.save()
            painter.translate(pivot)
            painter.rotate(-rotation if self.mirrored and "rpm" in state else rotation)
            painter.translate(-pivot)
            _draw_svg(painter, arm, box)
            painter.restore()


def row(x, y, *names) -> dict:
    """Pins in one row, a breadboard's hole apart."""
    return {name: (x + PITCH * place, y) for place, name in enumerate(names)}


class ModuleItem(PartItem):
    """A part with its own drawing, in which a unit is a unit of the map."""
    ART = {  # the drawing, and where its pins are
        "dht11": ("SENSORS/dht11.svg", row(15, 125, "VCC", "DATA", "NC", "GND")),
        "oled": ("OLED/ssd1306-0.96.svg", row(60, 10, "GND", "VCC", "SCL", "SDA")),
    }

    def _layout_pads(self) -> None:
        spots = self.ART[self.part.KIND][1]
        self._pads = [Pad(name, QPointF(*spots[name]), info["label"]) for name, info in self.part.terminals().items()]

    def draw_body(self, painter, rect):
        _draw_svg(painter, _component_svg(self.ART[self.part.KIND][0]), rect)


class OledItem(ModuleItem):
    GLASS = QRectF(18, 40, 128, 64)

    def __init__(self, part, parent=None):
        super().__init__(part, parent)
        self._image_source = None
        self._image = None

    def draw_body(self, painter, rect):
        super().draw_body(painter, rect)
        state = self.part.state()
        if not state["on"]:
            return
        source = fb, height, invert, all_on = (state["fb"], state["height"], state["invert"], state["all_on"])
        off, on = QColor("#050608"), QColor("#cfefff")
        if hasattr(painter, "display"):  # the graphics card reads the memory of the display by itself
            painter.save()
            painter.display(self.part.id, self._upright_display(painter, self.GLASS), bytes(fb), 128, height, inverted=invert and not all_on,
                            on=on, off=on if all_on else off)
            painter.restore()
            return
        if source != self._image_source:
            self._image_source = source
            self._image = QImage(128, height, QImage.Format.Format_RGB32)
            self._image.fill(on if invert or all_on else off)
            if not all_on:
                ink = (off if invert else on).rgb()
                for offset, bits in enumerate(fb):
                    if bits:
                        for bit in range(8):
                            if bits & (1 << bit):
                                self._image.setPixel(offset % 128, offset // 128 * 8 + bit, ink)
        painter.save()
        painter.drawImage(self._upright_display(painter, self.GLASS), self._image)
        painter.restore()


@lru_cache(maxsize=64)
def stretched(path: str, more_x: float, more_y: float = 0.0) -> QSvgRenderer:
    """A picture that is this much wider and higher than its file. The shapes there say in `data-grow` whether they become
    larger, and in `data-move` whether they shift."""
    root = ElementTree.parse(PART_ART / path).getroot()
    more = {"x": more_x, "y": more_y}
    left, top, width, height = map(float, root.get("viewBox").split())
    root.set("viewBox", f"{left} {top} {width + more_x} {height + more_y}")
    for shape in root.iter():
        for axis in shape.get("data-grow", "").split():
            size = "width" if axis == "x" else "height"
            shape.set(size, str(float(shape.get(size)) + more[axis]))
        if moves := shape.get("data-move", "").split():
            shape.set("transform", "translate({} {})".format(*(more[axis] if axis in moves else 0 for axis in "xy")))
    return QSvgRenderer(ElementTree.tostring(root))


def _lcd_art(name: str, cols: int, rows: int) -> QSvgRenderer:
    """The drawing of a display with 16 columns and 2 rows, stretched for one with more."""
    return stretched(f"LCD/{name}.svg", LCD_CELL[0] * (cols - 16), LCD_CELL[1] * (rows - 2))


LCD_CELL = 25, 37.5  # the room of one character, and of one dot within it
LCD_DOT = 4.2


class LcdItem(PartItem):
    # The drawing, where its first character begins, and its pins.
    LOOK = {"lcd": ("without-I2C", (40, 87.5), {name: (40 + 15 * index, 15) for index, name in enumerate(
                ("GND", "VCC", "VO", "RS", "RW", "E", *(f"D{bit}" for bit in range(8)), "A", "K"))}),
            "lcd-i2c": ("with-I2C", (40, 47.5), {name: (440, 205 + 15 * index)
                                                 for index, name in enumerate(("GND", "VCC", "SDA", "SCL"))})}

    def _layout_pads(self) -> None:
        self._pin_layout = self.part.SIZE
        lower = LCD_CELL[1] * (self.part.rows_n - 2) if self.part.KIND == "lcd-i2c" else 0
        spots = self.LOOK[self.part.KIND][2]
        self._pads = [Pad(name, QPointF(spots[name][0], spots[name][1] + lower), info["label"])
                      for name, info in self.part.terminals().items()]

    def refresh(self) -> None:
        if self._pin_layout != self.part.SIZE:
            self._take_shape()
        super().refresh()

    def draw_body(self, painter, rect):
        state = self.part.state()
        cols, rows = state["cols"], state["rows"]
        name, start, _ = self.LOOK[self.part.KIND]
        _draw_svg(painter, _lcd_art(name, cols, rows), rect)
        if self.part.KIND == "lcd-i2c" and state["powered"]:
            _light_glow(painter, QPointF(174, 236 + LCD_CELL[1] * (rows - 2)), QColor(RED), 5, 1.0)
        light = state["light"]
        screen = QRectF(*start, LCD_CELL[0] * cols, LCD_CELL[1] * rows)
        shade = lambda dark, bright: QColor.fromRgbF(*(a + (b - a) * light for a, b in zip(
            QColor(dark).getRgbF()[:3], QColor(bright).getRgbF()[:3])))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(shade("#0f2442", "#1267d8"))
        painter.drawRoundedRect(screen.adjusted(-8, -11.5, 8, 11.5), 4, 4)
        painter.save()
        area = self._upright_display(painter, screen)
        scale = area.width() / screen.width()
        painter.translate(area.topLeft())
        painter.scale(scale, scale)
        dot = LCD_DOT - .6
        cell = QRectF(2.3, 2, 5 * LCD_DOT - .6, 8 * LCD_DOT - .6)
        painter.setBrush(QColor(0, 0, 0, 26))
        for row in range(rows):
            for column in range(cols):
                painter.drawRect(cell.translated(column * LCD_CELL[0], row * LCD_CELL[1]))
        if state["shadow"]:
            ink = shade("#2d5488", "#f2f8ff")
            ink.setAlphaF(.75 * state["shadow"])
            painter.setBrush(ink)
            for row, column in product(range(rows), range(cols)):
                painter.drawRect(cell.translated(column * LCD_CELL[0], row * LCD_CELL[1]))
        if state["on"]:
            ink = shade("#2d5488", "#f2f8ff")
            ink.setAlphaF(state["contrast"])
            painter.setBrush(ink)
            for row, codes in enumerate(state["grid"]):
                for column, code in enumerate(codes):
                    if code == 32:
                        continue
                    x, y = column * LCD_CELL[0] + cell.x(), row * LCD_CELL[1] + cell.y()
                    if hasattr(painter, "dots"):
                        painter.dots(x, y, self.part.glyph(code), LCD_DOT, dot)
                        continue
                    painter.drawRects([QRectF(x + across * LCD_DOT, y + down * LCD_DOT, dot, dot)
                                       for down, dots in enumerate(self.part.glyph(code))
                                       for across, lit in enumerate(dots) if lit])
            if state["cursor"] is not None:
                row, column = state["cursor"]
                here = cell.translated(column * LCD_CELL[0], row * LCD_CELL[1])
                if state["blink"]:
                    painter.drawRect(here)
                elif state["cursor_on"]:
                    painter.drawRect(here.adjusted(0, 7 * LCD_DOT, 0, 0))
        painter.restore()


class TftItem(PartItem):
    GLASS = QRectF(10, 34, 140, 140)
    ART = "TFT/gmt130-v1.0.svg"
    IPS = True  # such a glass shows the opposite of its memory until the sketch inverts it
    MIRRORED = False  # its first column is on the right

    def __init__(self, part, parent=None):
        super().__init__(part, parent)
        self._shown = None
        self._image = None

    def refresh(self) -> None:
        self.part.sample_picture(time.monotonic())
        super().refresh()

    def _layout_pads(self) -> None:
        self._pads = [Pad(name, QPointF(35 + 15 * index, 10), info["label"])
                      for index, (name, info) in enumerate(self.part.terminals().items())]

    def draw_body(self, painter, rect):
        state = self.part.state()
        _draw_svg(painter, _component_svg(self.ART), rect)
        if not state["light"]:
            return
        if not state["on"]:
            painter.fillRect(self.GLASS, QColor.fromRgbF(.13, .14, .17, state["light"]))
            return
        wide, high = self.part.COLUMNS, self.part.GLASS
        if hasattr(painter, "display"):  # the graphics card reads the memory of the display by itself
            painter.save()
            painter.setOpacity(painter.opacity() * (.25 + .75 * state["light"]))
            painter.display(self.part.id, self._screen(painter), self.part.picture(), wide, high,
                            inverted=state["inverted"] != self.IPS, mirrored=self.MIRRORED)
            painter.restore()
            return
        if self._shown != (state["version"], state["inverted"]):
            self._shown = state["version"], state["inverted"]
            self._image = QImage(self.part.picture(), wide, high, 2 * wide, QImage.Format.Format_RGB16).copy()
            if state["inverted"] != self.IPS:
                self._image.invertPixels()
            if self.MIRRORED:
                self._image = self._image.transformed(QTransform.fromScale(-1, 1))
        painter.save()
        painter.setOpacity(painter.opacity() * (.25 + .75 * state["light"]))
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(self._screen(painter), self._image)
        painter.restore()

    def _screen(self, painter) -> QRectF:
        """Where the picture goes. It stays upright however the board is turned."""
        return self._upright_display(painter, self.GLASS)


PART_ITEM_CLASSES = {
    "tft-gmt130": TftItem,
    "led": LedItem,
    "rgbled": RgbLedItem,
    "button": ButtonItem,
    "resistor": ResistorItem,
    **{diode.KIND: DiodeItem for diode in DIODES},
    **dict.fromkeys(CapacitorItem.CASES, CapacitorItem),
    "servo": ServoItem,
    "servo-360": ServoItem,
    "dht11": ModuleItem,
    "dht22": PartItem,
    "oled": OledItem,
    "lcd": LcdItem,
    "lcd-i2c": LcdItem,
}


@cache
def _component_svg(path):
    return QSvgRenderer(str(PART_ART / path))


class ICItem(PartItem):
    # In its drawing: the size, the first leg, the distance to the next one, and both rows a little before the tips.
    DIP, MODULE = (390, 90, 100, 32, 358), (700, 72.5, 65, 32, 648)

    def _layout_pads(self):
        pins = self.part.MODEL.pins
        half = len(pins) // 2
        rows = snap(self.part.SIZE[1] - 5), 5
        for pin, label in enumerate(pins, 1):
            if label == "NC":
                continue
            column = pin - 1 if pin <= half else len(pins) - pin
            self._pads.append(Pad(self.part.terminal_name(pin), QPointF((column + 1) * PITCH, rows[pin > half]),
                                  f"{pin} · {label}"))

    def art_rect(self) -> QRectF:
        """Where the drawing goes so that every leg ends in the middle of a breadboard's hole."""
        module = self.part.MODEL.operation == "translator"
        height, first, step, top, bottom = self.MODULE if module else self.DIP
        wide = PITCH / step
        tall = (snap(self.part.SIZE[1] - 5) - 5) / (bottom - top)
        width = 730 if module else len(self.part.MODEL.pins) // 2 * step + 80
        return QRectF(PITCH - first * wide, 5 - top * tall, width * wide, height * tall)

    def draw_body(self, painter, rect):
        _draw_svg(painter, _component_svg(f"INTEGRATED-CIRCUITS/{self.part.MODEL.asset}.svg"), self.art_rect())


def paint_setting(painter, display: QRectF, setting: str, label: str, chosen=False) -> None:
    """The screen of an instrument while the circuit is stopped: paler than in a run, with what it is set to."""
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(255, 255, 255, 120))
    painter.drawRoundedRect(display, .5, .5)
    font = QFont(painter.font())
    font.setWeight(QFont.Weight.DemiBold)
    font.setPixelSize(15)
    painter.setFont(font)
    painter.setPen(QColor("#2b6cb0" if chosen else "#5d6b71"))
    painter.drawText(display.adjusted(0, 1, 0, -12), Qt.AlignmentFlag.AlignCenter, setting)
    font.setPixelSize(10)
    painter.setFont(font)
    painter.setPen(QColor("#8b979c"))
    painter.drawText(display.adjusted(0, 19, 0, 0), Qt.AlignmentFlag.AlignCenter, label)


def peak_reading(amps) -> str:
    """A peak says it more exactly than a reading that keeps changing."""
    return f"{amps:.2f} A" if amps >= 1 else supply_reading(amps, "A")


def supply_reading(value, unit):
    if value is None:
        return f"— {unit}"
    if (unit == "A" and 0 < value < 1) or (unit == "W" and 0 < value < 0.1):
        return f"{value * 1000:.1f} m{unit}"
    return f"{value:.1f} {unit}"


class DialItem(PartItem):
    """A part with knobs. The rim turns them, and so does a drag from the middle or the wheel."""
    KNOB_SWEEP = 270  # degrees from one end to the other
    SCROLL_STEP = .1  # what one wheel notch changes, on every knob of every part
    LOGARITHMIC = ()  # the knobs whose number grows tenfold over equal parts of the way

    def __init__(self, part, parent=None):
        super().__init__(part, parent)
        self.adjusting = None
        self._scroll_notch = 0.0
        self._readout_timer = QTimer(self)
        self._readout_timer.setSingleShot(True)
        self._readout_timer.timeout.connect(lambda: self.show_setting(None))

    def dials(self) -> dict:
        """{property: (the middle of its knob, how far from there a press takes it)}"""
        raise NotImplementedError

    def control_at(self, local):
        return next((name for name, (middle, reach) in self.dials().items()
                     if math.hypot(local.x() - middle.x(), local.y() - middle.y()) <= reach), None)

    def dial_angle(self, control, local):
        middle, reach = self.dials()[control]
        away = local - middle
        return math.degrees(math.atan2(away.y(), away.x())) if math.hypot(away.x(), away.y()) >= .37 * reach else None

    def _field(self, control):
        return getattr(type(self.part), control)

    def dial_share(self, control) -> float:
        """How far the knob is turned, from 0 to 1."""
        field, value = self._field(control), self.part.props[control]
        if field.choices:
            return field.choices.index(value) / (len(field.choices) - 1)
        if control in self.LOGARITHMIC:
            return math.log(value / field.minimum) / math.log(field.maximum / field.minimum)
        return (value - field.minimum) / (field.maximum - field.minimum)

    def dial_value(self, control, share):
        """What the knob sets there."""
        field, share = self._field(control), min(1.0, max(0.0, share))
        if field.choices:
            return field.choices[round(share * (len(field.choices) - 1))]
        if control in self.LOGARITHMIC:
            return float(f"{field.minimum * (field.maximum / field.minimum) ** share:.3g}")
        return round(field.minimum + share * (field.maximum - field.minimum), 3 if field.step == .001 else 2)

    def dial_step(self, control) -> float:
        """The share of the way for each point of a drag from the middle."""
        return .005

    def controls(self):
        return {"enabled": "output"} if "enabled" in self.part.props else {}

    def flip(self, name):
        return {name: not self.part.props[name]}

    def show_setting(self, control, *, linger=False):
        self.adjusting = control
        self._scroll_notch = 0.0
        self._readout_timer.stop()
        if linger:
            self._readout_timer.start(1200)
        self.update()

    def setting_text(self, control):
        value = self.part.props[control]
        return f"{self._field(control).label.partition(' (')[0]} · {value if isinstance(value, str) else format(value, 'g')}"

    def scroll_setting(self, control, steps):
        """Move one exact step per wheel notch, however finely or quickly the wheel reports it."""
        notch = steps + (self._scroll_notch if self.adjusting == control and steps * self._scroll_notch > 0 else 0.0)
        self.show_setting(control, linger=True)
        value = self.part.props[control]
        if abs(notch) < 1 - 1e-6:
            self._scroll_notch = notch
            return value
        field = self._field(control)
        if field.choices:
            return field.choices[min(len(field.choices) - 1, max(0, field.choices.index(value) + (1 if notch > 0 else -1)))]
        return min(field.maximum, max(field.minimum, round(value + math.copysign(self.scroll_step(control), notch), 3)))

    def scroll_step(self, control) -> float:
        return self.SCROLL_STEP

    def hoverMoveEvent(self, event):
        super().hoverMoveEvent(event)
        control = self.control_at(event.pos())
        if control == "enabled":
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.setToolTip(self.with_key("enabled", "Turn output off" if self.part.props["enabled"] else "Turn output on"))
        elif control is not None:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            scroll = "one position" if self._field(control).choices else f"{self.SCROLL_STEP:g}"
            self.setToolTip(f"{self.setting_text(control)}\nTurn the rim, drag the center, or scroll by "
                            f"{scroll}. Double-click for exact values.")
        else:
            self.unsetCursor()
            self.setToolTip("")

    def paint_marker(self, painter, control, away, size=1.25):
        """The dot on a knob, this far from its middle."""
        middle = self.dials()[control][0]
        angle = math.radians(135 + self.KNOB_SWEEP * self.dial_share(control))
        painter.setPen(QPen(QColor("#c5c9cd"), .28))
        painter.setBrush(QColor("#484c50"))
        painter.drawEllipse(middle + QPointF(away * math.cos(angle), away * math.sin(angle)), size, size)


class DCSupplyItem(DialItem):
    PLUGS = False
    KNOBS = (("voltage", "volts", "V", "CV", 116),
             ("current_limit", "amps", "A", "CC", 274),
             ("power_limit", "watts", "W", "CP", 432))
    KNOB_X = 486
    DIAL_STEPS = {"power_limit": 1.0}
    PANEL = {}  # texts of the drawing that this supply prints differently

    def _panel_point(self, x, y):
        w, h = self.part.SIZE
        return QPointF(w * x / 640, h * y / 650)

    def _layout_pads(self):
        self._pads = [Pad(name, self._panel_point(x, 580), info["label"])
                      for x, (name, info) in zip((289, 342), self.part.terminals().items())]

    def dials(self):
        reach = self.part.SIZE[0] * 60 / 640
        return {name: (self._panel_point(self.KNOB_X, row), reach) for name, _, _, _, row in self.KNOBS}

    def control_at(self, local):
        if QRectF(self._panel_point(56, 555), self._panel_point(188, 605)).contains(local):
            return "enabled"
        return super().control_at(local)

    def dial_step(self, control):
        field = self._field(control)
        return self.DIAL_STEPS.get(control, .1) / (field.maximum - field.minimum)

    def setting_text(self, control):
        return f"{super().setting_text(control)} {next(unit for name, _, unit, _, _ in self.KNOBS if name == control)}"

    @classmethod
    @cache
    def _art(cls, enabled):
        name = "DC-POWER-SUPPLY/dc-power-supply.svg"
        try:
            svg = ElementTree.parse(PART_ART / name).getroot()
        except (OSError, ElementTree.ParseError):
            return _component_svg(name)
        for shape in svg.iter():
            if shape.get("id", "").endswith("-pointer"):
                shape.set("opacity", "0")
        for text in svg.iter("{http://www.w3.org/2000/svg}text"):
            text.text = cls.PANEL.get(text.text, text.text)
        if enabled:
            label = svg.find(".//*[@id='output-state']")
            thumb = svg.find(".//*[@id='output-thumb']")
            if label is not None and thumb is not None:
                label.text = "ON"
                label.set("x", "36")
                label.set("fill", "#123721")
                thumb.set("transform", "translate(61 0)")
        return QSvgRenderer(ElementTree.tostring(svg))

    def draw_body(self, painter, rect):
        state = self._last_state or self.part.state()
        _draw_svg(painter, self._art(state["enabled"]), rect)
        reading_font = QFont(painter.font())
        reading_font.setBold(True)
        reading_font.setPixelSize(15)
        setting_font = QFont(reading_font)
        setting_font.setWeight(QFont.Weight.DemiBold)
        setting_font.setPixelSize(11)
        for (control, output, unit, mode, row), setting in zip(self.KNOBS, state["settings"]):
            self.paint_marker(painter, control, 8.85)
            if state["mode"] and mode == state["mode"]:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor("#186e45"))
                painter.drawEllipse(self._panel_point(548, row - 56), 1.55, 1.55)
            display = QRectF(self._panel_point(64, row - 58), self._panel_point(378, row + 58))
            label = "Limit" if control.endswith("limit") else "Target"
            if not self.part.live:
                paint_setting(painter, display, supply_reading(setting, unit), label, self.adjusting == control)
                continue
            peak = unit == "A" and "peak" in state  # a third line, so the others move up
            reading_font.setPixelSize(13 if peak else 15)
            setting_font.setPixelSize(9 if peak else 11)
            painter.setFont(reading_font)
            painter.setPen(QColor("#123721"))
            painter.drawText(display.adjusted(0, 1, 0, -17 if peak else -12), Qt.AlignmentFlag.AlignCenter,
                             supply_reading(state[output], unit))
            painter.setFont(setting_font)
            painter.setPen(QColor("#193a60" if self.adjusting == control else "#3c4c51"))
            painter.drawText(display.adjusted(0, 6 if peak else 19, 0, 0), Qt.AlignmentFlag.AlignCenter,
                             f"{label} {supply_reading(setting, unit)}")
            if peak:
                painter.drawText(display.adjusted(0, 23, 0, 0), Qt.AlignmentFlag.AlignCenter, f"Peak {peak_reading(state['peak'])}")


class MultimeterItem(PartItem):
    PLUGS = False
    DIAL = QPointF(220, 416)  # in the units of the drawing, four to a point
    ANGLES = {"OFF": 198, "V": 246, "A": 294, "W": 342}

    def _layout_pads(self):
        self._pads = [Pad(name, QPointF(x, 165), info["label"])
                      for x, (name, info) in zip((25, 55, 85), self.part.terminals().items())]

    def mode_at(self, local) -> str | None:
        """The position of the rotary switch that a click takes, or None beside it."""
        x, y = (local * 4 - self.DIAL).toTuple()
        if math.hypot(x, y) > 160 or y > 95:
            return None
        if math.hypot(x, y) < 40:
            return self.next_mode(1, around=True)
        angle = math.degrees(math.atan2(y, x)) % 360
        return min(self.ANGLES, key=lambda mode: abs((self.ANGLES[mode] - angle + 180) % 360 - 180))

    def next_mode(self, step, *, around=False) -> str:
        modes = tuple(self.ANGLES)
        place = modes.index(self.part.props["mode"]) + step
        return modes[place % len(modes) if around else max(0, min(len(modes) - 1, place))]

    def hoverMoveEvent(self, event):
        super().hoverMoveEvent(event)
        over = self.mode_at(event.pos()) is not None
        self.setCursor(Qt.CursorShape.PointingHandCursor if over else Qt.CursorShape.ArrowCursor)
        self.setToolTip("Click a position or scroll to turn the switch" if over else "")

    def draw_body(self, painter, rect):
        _draw_svg(painter, _component_svg("MULTIMETER/multimeter.svg"), rect)
        painter.save()
        painter.scale(.25, .25)
        angle = math.radians(self.ANGLES[self.part.props["mode"]])
        pointer = QPointF(math.cos(angle), math.sin(angle))
        painter.setPen(QPen(QColor("#f4f6f7"), 11, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(self.DIAL + pointer * 22, self.DIAL + pointer * 70)
        number, unit = self.part.display()
        area = self._upright_display(painter, QRectF(84, 78, 272, 128))
        font = QFont(painter.font())
        font.setBold(True)
        font.setPixelSize(round(area.height() * .56))
        painter.setFont(font)
        painter.setPen(QColor("#15221a"))
        painter.drawText(area.adjusted(0, 0, -4, -area.height() * .3), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                         number.replace("-", "−"))
        font.setPixelSize(round(area.height() * .25))
        painter.setFont(font)
        painter.drawText(area.adjusted(0, 0, -4, -2), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom, unit)
        painter.restore()


class WirelessItem(PartItem):
    """A part without pins. It shows what it is doing."""
    PLUGS = False

    def _layout_pads(self):
        self._pads = []


class RouterItem(WirelessItem):
    def draw_body(self, painter, rect):
        _draw_svg(painter, _component_svg("WIRELESS/router.svg"), rect)
        state = self.part.state()
        painter.setPen(Qt.PenStyle.NoPen)
        # Power, Internet, and one light for each board, as far as there is room.
        lights = [state["on"], state["on"] and state["internet"], *(number < state["boards"] for number in range(4))]
        for number, on in enumerate(lights):
            painter.setBrush(QColor(("#ffb340" if number == 1 else "#43e08a") if on else "#56616a"))
            painter.drawEllipse(QPointF(22 + number * 9, 93), 2.4, 2.4)
        painter.setPen(QColor("#dfe7ed" if state["on"] else "#8d99a3"))
        font = QFont(painter.font())
        font.setPixelSize(9)
        painter.setFont(font)
        name = state["ssid"] if state["on"] else "Off"
        painter.drawText(QRectF(76, 84, 64, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                         QFontMetricsF(font).elidedText(name, Qt.TextElideMode.ElideRight, 64))


class PhoneItem(WirelessItem):
    """Its screen lists every Bluetooth device around, or the values of the one that it is connected to."""
    ROWS, ROW, TOP, LINE = 6, 36, 88, 11

    def draw_body(self, painter, rect):
        _draw_svg(painter, _component_svg("WIRELESS/phone.svg"), rect)
        view = self.part.view
        if view.state == "scanning":
            title = "Bluetooth"
            rows = [(name, detail, bool(address)) for name, detail, address in self.part.nearby()]
            status = "Devices nearby" if rows else "Add an ESP32 board"
        else:
            title = view.device
            rows = [(uuid_name(one.uuid) or one.uuid, value_text(one.value) or "Not read yet", one.value is not None)
                    for one in view.characteristics]
            status = "Connecting…" if view.state == "connecting" else "Connected"
        font = QFont(painter.font())
        font.setPixelSize(9)
        measure = QFontMetricsF(font)

        def fits(text) -> bool:
            return measure.horizontalAdvance(text) <= 132

        def lines(detail) -> list[str]:
            """What a board is connected to goes on a line of its own where the row is too narrow."""
            if fits(detail) or "Connected to " not in detail:
                return [detail]
            head, name = detail.split("Connected to ")
            whole = f"Connected to {name}"
            return [*filter(None, [head.rstrip(" ·")]), *([whole] if fits(whole) else ["Connected to", name])]

        def write(text, x, y, size, ink, bold=False):
            font.setPixelSize(size)
            font.setBold(bold)
            painter.setFont(font)
            painter.setPen(QColor(ink))
            painter.drawText(QRectF(x, y, 160 - x, size + 6), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                             QFontMetricsF(font).elidedText(text, Qt.TextElideMode.ElideRight, 160 - x))

        center = QPointF(37, 58)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#2f8cff"))
        painter.drawEllipse(center, 15, 15)
        painter.setPen(QPen(QColor("#ffffff"), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.drawPolyline([center + QPointF(x, y) for x, y in ((-4, -4), (4, 4), (0, 8), (0, -8), (4, -4), (-4, 4))])
        write(title, 60, 41, 13, "#ffffff", True)
        write(status, 60, 59, 10, "#a9c4e4")
        rows = [(name, lines(detail), on) for name, detail, on in rows]
        ends = list(accumulate((self.ROW + self.LINE * (len(details) - 1) for _, details, _ in rows), initial=self.TOP))
        most = self.TOP + self.ROW * self.ROWS
        shown = rows if ends[-1] <= most else rows[:sum(end <= most - self.ROW for end in ends) - 1]
        for (name, details, on), y, end in zip(shown, ends, ends[1:]):
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 255, 255, 34 if on else 14))
            painter.drawRoundedRect(QRectF(20, y, 139, end - y - 4), 7, 7)
            write(name, 28, y + 1, 11, "#ffffff" if on else "#9fb0c3", True)
            for number, detail in enumerate(details):
                write(detail, 28, y + 15 + self.LINE * number, 9, "#a9c4e4" if on else "#8296ad")
        if len(shown) < len(rows):
            write(f"and {len(rows) - len(shown)} more in Inspector", 28, ends[len(shown)] + 6, 10, "#a9c4e4")


class ACSupplyItem(DCSupplyItem):
    KNOBS = (("voltage", "volts", "V", "AC", 116),
             ("frequency", "hertz", "Hz", "AC", 274),
             ("current_limit", "amps", "A", "CC", 432))
    DIAL_STEPS = {"voltage": 1.0, "frequency": 1.0}
    PANEL = {"CV": "RMS", "CC": "Hz", "CP": "CC", "60 V": "250 V", "20 A": "400", "300 W": "10 A",
             "AUTORANGING": "AC SOURCE", "60V / 20A / 300W": "250V / 400Hz / 10A"}


def make_part_item(part) -> PartItem:
    if isinstance(part, BreadboardPart):
        return BreadboardItem(part)
    if isinstance(part, LogicIC):
        return ICItem(part)
    if part.KIND == DCSupply.KIND:
        return DCSupplyItem(part)
    if part.KIND == ACSupply.KIND:
        return ACSupplyItem(part)
    if isinstance(part, MultimeterPart):
        return MultimeterItem(part)
    if isinstance(part, WIRELESS):
        return (RouterItem if isinstance(part, WifiRouterPart) else PhoneItem)(part)
    cls = PART_ITEM_CLASSES.get(part.KIND, PartItem)
    return cls(part)


@cache
def _marked_pins(artwork, headers):
    """Read each header's (x, first y, last y) from the drawing's own `sim-pins` markers, when it has them."""
    try:
        svg = ElementTree.parse(BOARD_ART / artwork).getroot()
    except (OSError, ElementTree.ParseError):
        return None
    if (group := svg.find(".//*[@id='sim-pins']")) is None:
        return None
    columns = {}
    for marker in group:
        columns.setdefault(round(float(marker.get("cx")), 1), []).append(float(marker.get("cy")))
    found = tuple((x, min(rows), max(rows)) for x, rows in sorted(columns.items()))
    if [len(columns[x]) for x in sorted(columns)] != [len(pins) for *_, pins in headers]:
        return None
    return found


RED, GREEN, BLUE, AMBER, WHITE = "#ff3b30", "#2fd566", "#3d8bff", "#ffb02e", "#fff6c8"
DATA_RGB = 0x8b3dff  # BLUE as an RGB LED takes it, 0xGGRRBB
# Each board's lamps: the lens (x, y, width, height) in the drawing's own units, and its colour when lit.
# The RGB LED shows the colour that the sketch sends it.
BOARD_LAMPS = {
    "uno": {"on": (2267.5, 630, 65, 36, RED), "l": (1059.5, 414, 65, 36, RED),
            "tx": (1059.5, 643, 65, 36, RED), "rx": (1059.5, 729, 65, 36, RED)},
    "esp32": {"on": (207, 747, 18, 14, RED), "data": (263, 747, 18, 14, BLUE)},
    "esp32-devkit-v4": {"on": (135, 508.6, 4.3, 13.2, RED), "data": (164.4, 508.6, 4.3, 13.2, BLUE)},
    "esp32s3": {"on": (194.5, 473.2, 10.8, 19.7, RED), "tx": (223.2, 473.2, 10.8, 19.7, GREEN),
                "rx": (251, 473.2, 10.8, 19.7, BLUE), "rgb": (92.3, 500, 16, 16, None)},
    "esp32c3": {"on": (190, 290, 9, 8, RED), "rgb": (189.5, 207.5, 20, 20, None)},
    "esp32-cam": {"on": (37, 251, 14, 8, GREEN), "l": (199, 251, 14, 8, RED), "flash": (199.6, 279.6, 10.8, 10.8, WHITE)},
    "esp32s3-xiao-sense": {"on": (74, 237, 12, 7, GREEN), "l": (164, 237, 12, 7, AMBER)},
    **dict.fromkeys(ATTINYS, {}),
    **{key: {f"led{5 * y + x}": (left + 133.5 + 31 * x, 85 + 34 * y, 9, 14, RED) for y in range(5) for x in range(5)}
       for key, left in zip(MICROBITS, (0, 50))},
}
# Buttons of a board that its sketch reads, in the drawing's own units.
BOARD_BUTTONS = {key: {"A": (left + 21, 141, 50, 50), "B": (left + 329, 141, 50, 50)} for key, left in zip(MICROBITS, (0, 50))}
# Each board's reset button, named RESET, RST or EN on it: its body in the drawing's own units.
RESET_BUTTONS = {"uno": (96, 78, 238, 190), "esp32": (90, 782, 48, 64), "esp32-devkit-v4": (49.1, 537.4, 28.9, 52),
                 "esp32s3": (191.8, 325.3, 48.4, 31.4), "esp32c3": (178, 380, 32, 50),
                 "esp32-cam": (42, 275, 22, 20), "esp32s3-xiao-sense": (56, 66, 18, 15)}


class BoardItem(Repainted, Keyed, StressMarks, QGraphicsObject):
    """Draggable board with clickable pin pads."""

    PIN_PITCH = 100
    ART_SCALE = PITCH / PIN_PITCH
    TOP_HEADERS = (("header-digital-a", 790, ("SCL", "SDA", None, UNO_GROUND, *range(13, 7, -1))),
                   ("header-digital-b", 1850, tuple(range(7, -1, -1))))
    BOTTOM_HEADERS = (("header-power", 1150, (None, None, UNO_RESET, UNO_3V3, UNO_VCC, "GND1", "GND2", UNO_VIN)),
                      ("header-analog", 2050, tuple(range(14, 20))))
    ICSP_ORIGIN = (2520, 895)
    ICSP_PINS = (("MISO", SPI_PINS["MISO"]), ("5V", UNO_VCC),
                 ("SCK", SPI_PINS["SCK"]), ("MOSI", SPI_PINS["MOSI"]),
                 ("RESET", UNO_RESET), ("GND", UNO_GROUND))
    CHIP = (1130, 1264, 1440, 380)  # the ATmega328P package in the SVG
    CHIP_SIZE = 75, 55
    CHIP_PINS = (UNO_RESET, 3, 4, UNO_GROUND), (UNO_VCC, 2, 1, 0)  # an ATtiny's lower and upper row, from the notch
    # A micro:bit's pads or header pins, from the left: the drawing's x of the first, the steps between them, and their y.
    MICROBIT_UNIT = PITCH / 20
    MICROBIT_PINS = {"microbit": ((0, 1, 2, UNO_3V3, UNO_GROUND), 40, 80, 280),
                     "microbit-breakout": ((UNO_GROUND, UNO_GROUND, UNO_3V3, *range(17), 19, 20), 40, 20, 480)}
    # Left, top, width and height of the USB socket in pin pitches from the first pin of the left header.
    ESP_USB_SOCKETS = {"esp32": (3.536, 16.088, 2.919, 2.444), "esp32-devkit-v4": (3.432, 16.795, 3.118, 2.672),
                       "esp32s3": (5.36, 19.06, 2.87, 3.06), "esp32c3": (3.158, 12.984, 2.684, 2.249),
                       "esp32-cam": (3.2, 13.35, 2.6, 1.25), "esp32s3-xiao-sense": (1.307, -2.008, 3.386, 2.52)}

    def __init__(self, parent=None, *, board_key="uno", uid=MCU):
        super().__init__(parent)
        self.uid = uid
        self.board_key = board_key
        self.esp = ESP_BOARDS.get(board_key)
        self.avr = CHIP_BOARDS.get(board_key)
        self.chip = board_key in ATTINYS  # a chip without a board around it
        self.setFlags(QGraphicsItem.GraphicsItemFlag.ItemIsMovable |
                      QGraphicsItem.GraphicsItemFlag.ItemIsSelectable |
                      QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges)
        self._pads: dict[str, Pad] = {}
        self._hit = None
        self.setAcceptHoverEvents(True)
        self.lamps = dict.fromkeys(BOARD_LAMPS[board_key], 0.0)  # how brightly each one is lit, 0 to 1. "rgb" holds 0xGGRRBB
        self.reset_pressed = False
        self.buttons: dict[str, QRectF] = {}
        self.held_buttons = frozenset()
        self.trigger_keys = {}  # which key of the keyboard works which of its controls()
        self._usb_enabled = not self.chip
        self._usb_hover = False
        self.usb_connected = False
        self.power_note = ""
        self.own_ma = self.usual_ma = round(1000 * BOARD_AMPS[board_key], 3)  # what it takes for itself. The Inspector can change it
        self.setZValue(4)
        if self.esp:
            self._load_esp_pads()
            return
        if self.chip:
            self._load_chip_pads()
            return
        if board_key in MICROBITS:
            self._load_microbit_pads()
            return
        self._art = self._load_art()
        scale = self.ART_SCALE
        self._place_parts(QTransform.fromScale(scale, scale) if self._art else None)
        if self._art:
            view = self._art.viewBoxF()
            self._art_rect = QRectF(view.x() * scale, view.y() * scale,
                                    view.width() * scale, view.height() * scale)
            socket = QRectF(-262 * scale, 360 * scale, 562 * scale, 470 * scale)
        else:
            self._art_rect = QRectF(-12, 0, self.width() + 12, self.height())
            socket = QRectF(-12, 24, 14, 26)
        self._board_bounds = self._art_rect.united(self.wire_body()).adjusted(-12, -12, 12, 12)
        self._usb_art = self._load_usb_art(UNO_ART.with_name("usb-b-plug.svg"))
        self._usb_socket = socket
        self._usb_rect = QRectF()
        self._usb_shift = QPointF()
        if self._usb_art:
            size = self._usb_art.defaultSize()
            plug_scale = socket.height() / 60
            self._usb_rect = QRectF(0, 0, size.width() * plug_scale, size.height() * plug_scale)
            self._usb_rect.moveCenter(socket.center())
            self._usb_rect.moveRight(socket.left() - 8 * plug_scale)
            self._usb_insert = 62 * plug_scale  # 54-unit metal tip plus the gap
            self._usb_shift = QPointF(self._usb_insert, 0)
        pitch = self.PIN_PITCH * self.ART_SCALE
        for headers, y in ((self.TOP_HEADERS, pitch), (self.BOTTOM_HEADERS, self.height() - pitch)):
            for _, first_x, pins in headers:
                left = snap(first_x * self.ART_SCALE)
                for index, pin in enumerate(pins):
                    if pin is None:
                        continue
                    label = BOARD_PINS[pin].label if isinstance(pin, int) else pin
                    terminal = I2C_PINS.get(pin, pin)
                    if pin in ("GND1", "GND2"):
                        label = terminal = UNO_GROUND
                    elif pin == UNO_3V3:
                        label = "3.3V"
                    pos = QPointF(left + index * pitch, y)
                    self._pads[str(pin)] = Pad(str(pin), pos, label, terminal=terminal)
        for index, (label, terminal) in enumerate(self.ICSP_PINS):
            row, column = divmod(index, 2)
            x, y = self.ICSP_ORIGIN
            name = f"ICSP{index + 1}"
            point = QPointF(x * scale + column * pitch, y * scale + row * pitch)
            self._pads[name] = Pad(name, point, label, terminal=terminal)

    def _load_esp_pads(self) -> None:
        headers = self.esp.headers
        self._art = self._esp_art(self.esp.artwork)
        view = self._art.viewBoxF() if self._art else QRectF(0, 0, headers[-1][0] + 24, headers[0][2] + 28)
        columns = _marked_pins(self.esp.artwork, headers) or tuple(header[:3] for header in headers)
        (left, first, last), (right, *_) = columns
        rise = PITCH * (len(headers[0][3]) - 1) / (last - first)
        # Place both pin columns on the wiring grid and a whole number of breadboard holes apart, so the
        # drawing's holes and the terminals share one point.
        start, end = (point.x() for point in on_pitch(QPointF((x - view.x()) * rise, 0) for x in (left, right)))
        run = (end - start) / (right - left)
        across = QTransform(run, 0, 0, rise, start - left * run, snap((first - view.y()) * rise) - first * rise)
        self._art_rect = across.mapRect(view)
        self._place_parts(across)
        self._board_bounds = self._art_rect.adjusted(-6, -6, 6, 6)
        # The socket is measured from the first pin in pin pitches, so it follows the drawing at any scale.
        x, y, w, h = (PITCH * value for value in self.ESP_USB_SOCKETS[self.board_key])
        origin = across.map(QPointF(left, first))
        self._usb_socket = QRectF(origin.x() + x, origin.y() + y, w, h)
        above = y < 0  # the socket is at the upper edge of the board
        self._usb_art = self._load_usb_art(BOARD_ART / ("micro-bit/usb-micro-plug.svg" if above else "usb-small-plug.svg"))
        self._usb_rect = QRectF()
        self._usb_shift = QPointF()
        if self._usb_art:
            size = self._usb_art.defaultSize()
            plug_scale = self._usb_socket.width() * 1.15 / size.width()
            self._usb_rect = QRectF(0, 0, size.width() * plug_scale, size.height() * plug_scale)
            if above:
                self._usb_rect.moveBottom(self._usb_socket.top() - 6)
            else:
                self._usb_rect.moveTop(self._usb_socket.bottom() + 6)
            self._usb_rect.moveLeft(self._usb_socket.center().x() - self._usb_rect.width() / 2)
            self._usb_shift = QPointF(0, (1 if above else -1) * (6 + 20 * plug_scale))
        for (x, first, last), (*_, pins) in zip(columns, headers):
            for row, pin in enumerate(pins):
                if pin is None:
                    continue
                name = str(pin)
                while name in self._pads:
                    name += "_2"
                terminal = UNO_VCC if pin == UNO_VIN else pin
                tx, rx = self.esp.uart_pins
                label = (f"GPIO {pin} · TX0" if pin == tx else f"GPIO {pin} · RX0" if pin == rx else
                         f"GPIO {pin}" if isinstance(pin, int) else pin.replace("3V3", "3.3V"))
                if printed := dict(self.esp.names).get(pin):
                    label = f"{printed} · {label}"
                pos = across.map(QPointF(x, first + (last - first) * row / (len(pins) - 1)))
                pos = QPointF(snap(pos.x()), snap(pos.y()))
                self._pads[name] = Pad(name, pos, label, terminal=terminal)

    def _load_chip_pads(self) -> None:
        height, first, step, top, bottom = ICItem.DIP  # drawn in the same measures as the other ICs
        rows, wide = (snap(self.CHIP_SIZE[1] - 5), 5), PITCH / step
        tall = (rows[0] - rows[1]) / (bottom - top)
        self._art = self._esp_art(f"ATtiny_25-45-85/{self.board_key}.svg")
        self._art_rect = QRectF(PITCH - first * wide, rows[1] - top * tall, 480 * wide, height * tall)
        self._board_bounds = self._art_rect.united(self.wire_body()).adjusted(-6, -6, 6, 6)
        self._lenses, self._reset_rect = {}, QRectF()
        self._usb_art, self._usb_socket, self._usb_rect, self._usb_shift = None, QRectF(), QRectF(), QPointF()
        for y, pins in zip(rows, self.CHIP_PINS):
            for column, pin in enumerate(pins, 1):
                number = column if y > rows[1] else 9 - column
                name = f"{self.avr.PINS[pin].name} · pin {pin}" if pin in self.avr.PINS else {
                    UNO_VCC: "VCC", UNO_RESET: "PB5 · RESET"}.get(pin, pin)
                self._pads[str(pin)] = Pad(str(pin), QPointF(column * PITCH, y), f"{number} · {name}", terminal=pin)

    def _load_microbit_pads(self) -> None:
        unit, (pins, first, step, y) = self.MICROBIT_UNIT, self.MICROBIT_PINS[self.board_key]
        self._art = self._esp_art("micro-bit/micro-bit-breakout.svg" if step == 20 else "micro-bit/micro-bit.svg")
        across = QTransform.fromScale(unit, unit)
        self._art_rect = across.mapRect(self._art.viewBoxF() if self._art else QRectF(0, 0, 400, y + 60))
        self._board_bounds = self._art_rect.adjusted(-6, -6, 6, 6)
        self._place_parts(across)
        self.buttons = {name: across.mapRect(QRectF(*rect)) for name, rect in BOARD_BUTTONS[self.board_key].items()}
        self._usb_socket = across.mapRect(QRectF(168 + (50 if step == 20 else 0), -9, 64, 24))
        self._usb_art = self._load_usb_art(BOARD_ART / "micro-bit" / "usb-micro-plug.svg")
        self._usb_rect, self._usb_shift = QRectF(), QPointF()
        if self._usb_art:
            size = self._usb_art.defaultSize()
            scale = self._usb_socket.width() * 1.15 / size.width()
            self._usb_rect = QRectF(0, 0, size.width() * scale, size.height() * scale)
            self._usb_rect.moveBottom(self._usb_socket.top() - 6)
            self._usb_rect.moveLeft(self._usb_socket.center().x() - self._usb_rect.width() / 2)
            self._usb_shift = QPointF(0, 6 + 20 * scale)
        for index, pin in enumerate(pins):
            name = str(pin)
            while name in self._pads:
                name += "_2"
            label = f"{pin} · {self.avr.EDGE[pin][1]}".removesuffix(" · ") if isinstance(pin, int) else "3V" if pin == UNO_3V3 else pin
            self._pads[name] = Pad(name, QPointF((first + index * step) * unit, y * unit), label, terminal=pin)

    @staticmethod
    @cache
    def _esp_art(artwork):
        renderer = QSvgRenderer(str(BOARD_ART / artwork))
        return renderer if renderer.isValid() else None

    @classmethod
    @cache
    def _load_art(cls):
        try:
            svg = ElementTree.parse(UNO_ART).getroot()
        except (OSError, ElementTree.ParseError):
            return None
        layers = {layer.get("id"): layer for layer in svg}
        for name, first_x, _ in (*cls.TOP_HEADERS, *cls.BOTTOM_HEADERS):
            if (layer := layers.get(name)) is None:
                return None
            shift = snap(first_x * cls.ART_SCALE) / cls.ART_SCALE - first_x
            transform = layer.get("transform", "")
            layer.set("transform", f"translate({shift:.8g} 0) {transform}".rstrip())
        if (layer := layers.get("icsp")) is not None:
            x, y = (value * cls.ART_SCALE for value in cls.ICSP_ORIGIN)
            dx, dy = ((snap(value) - value) / cls.ART_SCALE for value in (x, y))
            layer.set("transform", f"translate({dx:.8g} {dy:.8g})")
        renderer = QSvgRenderer(ElementTree.tostring(svg))
        if renderer.isValid():
            return renderer
        return None

    @staticmethod
    @cache
    def _load_usb_art(path):
        renderer = QSvgRenderer(str(path))
        return renderer if renderer.isValid() else None

    def width(self) -> float:
        if self.chip:
            return self.CHIP_SIZE[0]
        if self.esp or self.board_key in MICROBITS:
            return self._art_rect.right()
        return 2700 * self.ART_SCALE

    def height(self) -> float:
        if self.chip:
            return self.CHIP_SIZE[1]
        if self.esp or self.board_key in MICROBITS:
            return self._art_rect.bottom()
        return 2100 * self.ART_SCALE if self._art else 190

    def boundingRect(self) -> QRectF:
        cable = self._usb_rect.united(self._usb_rect.translated(self._usb_shift)).adjusted(-4, -4, 4, 4)
        return self._board_bounds.united(cable).adjusted(0, -18, 0, 18)

    @property
    def reference(self) -> str:
        return "U1" if self.uid == MCU else f"U{self.uid.rsplit('-', 1)[-1]}"

    @property
    def name(self) -> str:
        return self.esp.label if self.esp else self.avr.board_name

    @property
    def title(self) -> str:
        return f"{self.reference} · {self.name}"

    @property
    def PLUGS(self) -> bool:  # noqa: N802
        """The header of an ESP32 board, an ATtiny or a breakout fits a breadboard. An Uno has sockets and a bare micro:bit pads."""
        return self.board_key not in ("uno", "microbit")

    def fits_holes(self) -> bool:
        return self.PLUGS

    def body(self) -> QPainterPath:
        """What the drawn board covers: the area that a click takes hold of, and its outline."""
        return _board_silhouette(self.board_key)

    def shape(self) -> QPainterPath:
        usb = self.usb_hit_rect()
        if self._hit is None or self._hit[0] != usb:
            path = QPainterPath(self.body())
            path.addRect(usb)
            self._hit = usb, path
        return self._hit[1]

    def wire_body(self) -> QRectF:
        return QRectF(0, 0, self.width(), self.height())

    def pads(self) -> list[Pad]:
        return list(self._pads.values())

    def pad_named(self, name: int | str) -> Pad | None:
        return self._pads.get(str(name))

    def pad_at(self, local: QPointF) -> Pad | None:
        pad = min(self._pads.values(), key=lambda pad: (pad.pos - local).manhattanLength(), default=None)
        radius = 7.5 if self.PLUGS else 10
        return pad if pad is not None and (pad.pos - local).manhattanLength() < radius else None

    def pad_scene_pos(self, name: int | str) -> QPointF:
        pad = self._pads[str(name)]
        return self.mapToScene(pad.pos)

    def wire_stub(self, pad: Pad, clearance: float = 0) -> tuple[QPointF, ...]:
        x, y = pad.pos.toTuple()
        if self.esp:
            left, right = self._art_rect.left() - clearance, self._art_rect.right() + clearance
            edge = math.floor(left / GRID) * GRID if x < self.width() / 2 else math.ceil(right / GRID) * GRID
            return pad.pos, QPointF(edge, y)
        if pad.name.startswith("ICSP"):
            edge = self.width() + clearance
            if pad.name in ("ICSP1", "ICSP3", "ICSP5"):
                return pad.pos, QPointF(x, y - GRID), QPointF(edge, y - GRID)
            return pad.pos, QPointF(edge, y)
        edge = -clearance if y < self.height() / 2 else self.height() + clearance
        return pad.pos, QPointF(x, edge)

    def hoverMoveEvent(self, event):
        pad = self.pad_at(event.pos())
        if self.usb_hit_rect().contains(event.pos()):
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.setToolTip(f"{self.usb_action()} (U)\n{self.power_note}")
            if not self._usb_hover:
                self._usb_hover = True
                self.update()
            return
        if self._usb_hover:
            self._usb_hover = False
            self.update()
        button = self.button_at(event.pos())
        if button or self.reset_button_rect().contains(event.pos()):
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.unsetCursor()
        if button:
            self.setToolTip(self.with_key(button, f"Button {button}. A right-click keeps it down."))
        elif self.reset_button_rect().contains(event.pos()):
            self.setToolTip(self.with_key("RESET"))
        elif pad and self.board_key != "uno":
            self.setToolTip(pad.label)
        else:
            self.setToolTip(f"ICSP pin {pad.name[4:]} · {pad.label}"
                            if pad and pad.name.startswith("ICSP") else "")

    def hoverLeaveEvent(self, event):
        self._usb_hover = False
        self.unsetCursor()
        self.setToolTip("")
        self.update()

    def paint_pin_focus(self, painter: QPainter, pad: Pad) -> None:
        _terminal_focus(painter, pad.pos)

    def reset_button_rect(self) -> QRectF:
        return self._reset_rect

    def set_reset_pressed(self, pressed: bool) -> None:
        if pressed != self.reset_pressed:
            self.reset_pressed = pressed
            self.update(self.reset_button_rect().adjusted(-3, -3, 3, 3))

    def controls(self):
        return {name: f"button {name}" for name in self.buttons} | ({} if self.reset_button_rect().isEmpty() else {"RESET": "RESET"})

    def button_at(self, local: QPointF) -> str:
        return next((name for name, rect in self.buttons.items() if rect.contains(local)), "")

    def set_button(self, name: str, down: bool) -> None:
        held = self.held_buttons | {name} if down else self.held_buttons - {name}
        if held != self.held_buttons:
            self.held_buttons = held
            self.update(self.buttons[name].adjusted(-3, -3, 3, 3))

    def set_usb_connected(self, connected: bool) -> None:
        if self.usb_connected != connected:
            self.usb_connected = connected
            self.update()

    @property
    def usb_enabled(self) -> bool:
        """The person's choice for this board's USB cable: it plugs in on Play."""
        return self._usb_enabled

    @usb_enabled.setter
    def usb_enabled(self, enabled: bool) -> None:
        self._usb_enabled = enabled and not self.chip
        self.update()

    def usb_action(self) -> str:
        return "Unplug USB" if self.usb_enabled else "Plug in USB"

    def usb_hit_rect(self):
        plug = self._usb_rect.translated(self._usb_shift) if self.usb_connected else self._usb_rect
        return self._usb_socket.united(plug)

    def _place_parts(self, across: QTransform | None) -> None:
        """Put the lights and the reset button where the drawing has them."""
        lenses = BOARD_LAMPS[self.board_key].items()
        self._lenses = ({name: across.mapRect(QRectF(*lens)) for name, (*lens, _) in lenses} if across else
                        {"l": QRectF(23, 89.5, 10, 5)})
        self._reset_rect = (across.mapRect(QRectF(*RESET_BUTTONS.get(self.board_key, ()))) if across else
                            QRectF(self.width() - 40, 10, 26, 22))

    def set_lamps(self, **levels: float) -> None:
        """Light this board's lamps. A name the board has no lamp for is left out."""
        for name in self._lenses.keys() & levels.keys():
            if levels[name] != self.lamps[name]:
                self.lamps[name] = levels[name]
                self.update(self._lamp_glow(name))

    def _lamp_glow(self, name: str) -> QRectF:
        lens = self._lenses[name]
        side = 2.3 * max(lens.width(), lens.height())
        glow = QRectF(0, 0, side, side)
        glow.moveCenter(lens.center())
        return glow

    def paint(self, painter: QPainter, option, widget=None) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        if self._usb_art:
            rect = self._usb_rect.translated(self._usb_shift) if self.usb_connected else self._usb_rect
            painter.setOpacity(1 if self.usb_enabled else .3)  # a cable that stays out on Play is faded
            _draw_svg(painter, self._usb_art, rect)
            painter.setOpacity(1)
            if self._usb_hover:
                painter.setPen(QPen(QColor(theme.accent()), 1.6))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(self.usb_hit_rect(), 4, 4)
        _paint_rim(self, painter, ("board", self.board_key), lambda target: BoardItem(board_key=self.board_key)._paint_body(target),
                   self._board_bounds, finest=2)
        self._paint_body(painter)
        self.paint_stress(painter, self.stress_area())
        self._paint_lamps(painter)
        self._paint_reset_button(painter)
        self._paint_buttons(painter)
        f = QFont()
        f.setPixelSize(6 if self._art else 8)
        painter.setFont(f)
        metrics = QFontMetricsF(f)
        for pad in self._pads.values():
            top = pad.pos.y() < h / 2
            if not self._art:
                painter.setPen(QPen(QColor("#59616a"), 0.8))
                painter.setBrush(QColor("#080b0d"))
                painter.drawRect(QRectF(pad.pos.x() - 2.8, pad.pos.y() - 2.8, 5.6, 5.6))
            if self.esp:
                if not self._art:
                    x = pad.pos.x() + (6 if pad.pos.x() < w / 2 else -31)
                    painter.setPen(QColor("#eef5fb"))
                    painter.drawText(QPointF(x, pad.pos.y() + 3), pad.label)
                continue
            if self.chip or self.buttons:
                continue
            if self._art:
                if pad.name in I2C_PINS:
                    badge = QRectF(pad.pos.x() - 6.25, pad.pos.y() - 17, 12.5, 9)
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QColor("#00545c"))
                    painter.drawRoundedRect(badge, 2, 2)
                    painter.setPen(Qt.GlobalColor.white)
                    painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, pad.label)
                continue
            painter.setPen(QColor("#e8f1fa"))
            if pad.name.startswith("ICSP"):
                continue
            y = pad.pos.y() + (6 if top else -17)
            if pad.name in ("SDA", UNO_GROUND, "GND2", UNO_VCC):
                y += 10 if top else -10
            width = metrics.horizontalAdvance(pad.label) + 2
            painter.drawText(QRectF(pad.pos.x() - width / 2, y, width, 11),
                             Qt.AlignmentFlag.AlignCenter, pad.label)

    def _paint_body(self, painter) -> None:
        if self._art:
            _draw_svg(painter, self._art, self._art_rect)
        elif self.esp or self.chip or self.buttons:
            painter.setPen(QPen(QColor(theme.accent()), 1.2))
            painter.setBrush(QColor("#18242d"))
            painter.drawRoundedRect(self._art_rect, 7, 7)
            painter.drawText(self._art_rect.adjusted(4, 10, -4, 0),
                             Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter, self.name)
        else:
            self._paint_board(painter, self.width(), self.height())

    def stress_area(self) -> QRectF:
        """The microcontroller package, which is the part that burns."""
        if self.chip:
            return self.wire_body().adjusted(5, 12, -5, -12)
        if self.esp:
            side = min(self._art_rect.width(), self._art_rect.height()) * .6
            area = QRectF(0, 0, side, side)
            area.moveCenter(self._art_rect.center())
            return area
        if self.buttons:
            return self.buttons["A"].united(self.buttons["B"]).adjusted(PITCH * 5, 0, -PITCH * 5, 0)
        x, y, width, height = (value * self.ART_SCALE for value in self.CHIP)
        return QRectF(x, y, width, height)

    def _paint_buttons(self, painter: QPainter) -> None:
        for name in self.held_buttons:
            side = self.buttons[name].width() * .54
            cap = QRectF(0, 0, side, side)
            cap.moveCenter(self.buttons[name].center())
            painter.setPen(QPen(QColor(theme.accent()), 1.6))
            painter.setBrush(QColor(0, 0, 0, 110))
            painter.drawEllipse(cap)

    def _paint_reset_button(self, painter: QPainter) -> None:
        rect = self.reset_button_rect()
        if rect.isEmpty():
            return
        side = min(rect.width(), rect.height()) * 0.66
        cap = QRectF(0, 0, side, side)
        cap.moveCenter(rect.center())
        if not self._art:
            painter.setPen(QPen(QColor("#3d4147"), 1))
            painter.setBrush(QColor("#9aa0a8"))
            painter.drawRoundedRect(rect, 3, 3)
            painter.setBrush(QColor("#aa4c32"))
            painter.drawEllipse(cap)
        if self.reset_pressed:
            painter.setPen(QPen(QColor(theme.accent()), 1.4))
            painter.setBrush(QColor(0, 0, 0, 90))
            inset = 0 if self.esp else 1  # the buttons of an ESP32 board are small
            painter.drawEllipse(cap.adjusted(inset, inset, -inset, -inset))

    def _paint_board(self, painter, w, h):
        grad = QLinearGradient(0, 0, 0, h)
        grad.setColorAt(0, QColor(BOARD_BLUE))
        grad.setColorAt(1, QColor(BOARD_BLUE_DK))
        painter.setPen(QPen(QColor(0, 0, 0, 130), 1))
        painter.setBrush(QBrush(grad))
        painter.drawRoundedRect(QRectF(0, 0, w, h), 10, 10)
        # USB + barrel
        painter.setBrush(QColor("#9aa4ae"))
        painter.drawRect(QRectF(-12, 24, 14, 26))
        painter.setBrush(QColor("#1a1c1f"))
        painter.drawRoundedRect(QRectF(-10, 130, 16, 22), 3, 3)
        # headers
        painter.setBrush(QColor("#15181c"))
        pitch = self.PIN_PITCH * self.ART_SCALE
        for headers, y in ((self.TOP_HEADERS, pitch), (self.BOTTOM_HEADERS, h - pitch)):
            for _, first_x, pins in headers:
                left = snap(first_x * self.ART_SCALE) - pitch / 2
                painter.drawRoundedRect(QRectF(left, y - 6, len(pins) * pitch, 12), 3, 3)
        corner = self._pads["ICSP1"].pos - QPointF(pitch / 2, pitch / 2)
        painter.drawRoundedRect(QRectF(corner.x(), corner.y(), pitch * 2, pitch * 3), 2, 2)
        # labels
        painter.setPen(QColor("#e8f1fa"))
        f = QFont()
        f.setBold(True)
        f.setPointSizeF(11)
        painter.setFont(f)
        painter.drawText(QRectF(10, 60, w - 40, 30), Qt.AlignmentFlag.AlignCenter, "ARDUINO")
        f.setBold(False)
        f.setPointSizeF(8)
        painter.setFont(f)
        painter.drawText(QRectF(10, 84, w - 40, 22), Qt.AlignmentFlag.AlignCenter, "UNO R3")
        f.setBold(True)
        painter.setFont(f)
        painter.drawText(QPointF(38, 96), "L")
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#756953"))
        painter.drawRoundedRect(self._lenses["l"], 1.2, 1.2)

    def _paint_lamps(self, painter):
        painter.setPen(Qt.PenStyle.NoPen)
        for name, lens in self._lenses.items():
            if level := self.lamps[name]:
                color, area = QColor(BOARD_LAMPS[self.board_key][name][-1]), self._lamp_glow(name)
                if name == "rgb":
                    red, green, blue = level >> 8 & 255, level >> 16, level & 255
                    level = max(red, green, blue) / 255
                    color = QColor.fromRgbF(red / 255 / level, green / 255 / level, blue / 255 / level)
                brightness = level ** (1 / 2.2)
                _light_glow(painter, area.center(), QColor(color), area.width() / 2, .7 * brightness, .6, .6)
                color = color.lighter(120)
                color.setAlphaF(brightness)
                painter.setBrush(color)
                radius = lens.width() / 2 if name in ("rgb", "flash") else 1.2
                painter.drawRoundedRect(lens, radius, radius)

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionChange:
            scene = self.scene()
            if scene is not None and hasattr(scene, "seat"):
                return scene.seat(self, value)
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            if hasattr(self.scene(), "schedule_wire_layout"):
                self.scene().schedule_wire_layout(self)
        return super().itemChange(change, value)


@lru_cache(maxsize=16)
def _board_silhouette(board_key: str) -> QPainterPath:
    board = BoardItem(board_key=board_key)
    return _silhouette(board._paint_body, board._board_bounds)


class WireItem(Repainted, QGraphicsItem):
    """A selectable trace between two pads."""

    MARKER_SPACING = 30
    CHARGE_SPEED = 45  # units in a second
    MARKER_MARGIN = 10
    MARKER_PADDING = 18
    CHOSEN_WIDTH, CHOSEN_ALPHA = 4.8, 235  # the band around a wire that is selected, about one unit on each side

    def __init__(self, uid: str, description: str):
        super().__init__()
        self.uid = uid
        self.setZValue(4.5)  # over the boards, so the piece from a pin to the edge shows, and under the parts
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
        self.style = {}
        self.color_override: QColor | None = None
        self._description = description
        self._path = QPainterPath()
        self._bridges = None
        self._bridge_hit = None
        self._hit_shape = QPainterPath()
        self._path_length = 0.0
        self._pieces = None
        self._hidden = []
        self._flow = None
        self._on_card = None, None  # the charges as the graphics card has them, and what they were made from
        self._bounds = QRectF()
        self._junctions = ()
        self.setToolTip(description)

    def branch_point(self, point, route):
        """The painted path supplies the hit, and the route supplies the electrical point."""
        best = None
        distance = float("inf")
        x, y = point.toTuple()
        for a, b in zip(route, route[1:]):
            px, py = project_on_segment(a, b, (x, y))
            current = (x - px) ** 2 + (y - py) ** 2
            if current < distance:
                best = (px, py)
                distance = current
        return best, distance

    def set_trace(self, path, junctions, bridges=None) -> None:
        junctions = tuple(junctions)
        if path == self._path and junctions == self._junctions and bridges == self._bridges:
            return
        self.prepareGeometryChange()
        self._path = path
        self._bridges = bridges
        if hasattr(path, "setCachingEnabled"):
            path.setCachingEnabled(True)
        self._path_length = path.length()
        self._pieces, self._on_card = None, (None, None)
        self._junctions = junctions
        padding = self.MARKER_PADDING
        self._bounds = path.controlPointRect().adjusted(-padding, -padding, padding, padding)
        stroker = QPainterPathStroker()
        stroker.setWidth(10)
        stroker.setCapStyle(Qt.PenCapStyle.FlatCap)
        self._hit_shape = stroker.createStroke(path)
        stroker.setWidth(5)
        self._bridge_hit = stroker.createStroke(bridges) if bridges is not None else None
        self.update()

    def boundingRect(self) -> QRectF:
        return self._bounds

    def shape(self) -> QPainterPath:
        return self._hit_shape

    def bridge_contains(self, point: QPointF) -> bool:
        return self._bridge_hit is not None and self._bridge_hit.contains(point)

    def trace_color(self) -> QColor:
        return _trace_color(self.style, self.color_override)

    def set_net_style(self, style) -> None:
        if style != self.style:
            self.style = style
            self.setToolTip(f"{self._description}\nShort circuit" if style["short"] else self._description)
            self.update()

    @staticmethod
    def _contact_rim(color):
        return QColor("#a6b9c8") if color == QColor(Qt.GlobalColor.black) else color.darker(190)

    def paint_contacts(self, painter, route, show_bends: bool) -> None:
        color = self.trace_color()
        rim = QColor(theme.accent()) if show_bends else self._contact_rim(color)
        painter.setPen(QPen(rim, 1.25))
        painter.setBrush(color)
        for x, y in (route[0], route[-1]):
            painter.drawEllipse(QPointF(x, y), 3.9, 3.9)
        if show_bends:
            painter.setPen(QPen(QColor(theme.accent()), 1.6))
            painter.setBrush(color.lighter(190))
            for x, y in route[1:-1]:
                painter.drawEllipse(QPointF(x, y), 3.8, 3.8)

    def _straight_pieces(self) -> list[tuple]:
        """The path as straight pieces: how far along it each one ends and starts, its first point, and its direction."""
        if self._pieces is None:
            self._pieces, start = [], 0.0
            points = [point.toTuple() for polygon in self._path.toSubpathPolygons() for point in polygon]
            for (x, y), (next_x, next_y) in zip(points, points[1:]):
                if length := math.hypot(next_x - x, next_y - y):
                    self._pieces.append((start + length, start, x, y, (next_x - x) / length, (next_y - y) / length))
                    start += length
        return self._pieces

    def set_flow(self, marker, elapsed: float) -> bool:
        """Move the charges on. True when they have to be drawn again, which `CircuitScene.charges_moved` tells the view."""
        flow = None
        if marker is not None and not self.style.get("short"):
            label, direction = marker
            flow = label, elapsed * self.CHARGE_SPEED * direction, direction
        moved, self._flow = flow != self._flow, flow
        return moved

    def uncover(self) -> None:
        """Something moved. Which pieces of the wire lie under a part is asked again when a charge moves on it."""
        self._hidden, self._on_card = None, (None, None)

    def hidden(self) -> list[tuple]:
        """The pieces of the wire that run under a part, where its charges cannot be seen either."""
        if self._hidden is None:
            self.lie_under(self.scene().parts_over_wires())
        return self._hidden

    def lie_under(self, parts) -> None:
        self._hidden, line = [], self._bounds.adjusted(self.MARKER_PADDING, self.MARKER_PADDING, -self.MARKER_PADDING, -self.MARKER_PADDING)
        line.adjust(-1, -1, 1, 1)
        over = [(box.left(), box.top(), box.right(), box.bottom(), bounds, area, to_part)
                for box, bounds, area, to_part in parts if box.intersects(line)]
        for end, start, x, y, along_x, along_y in self._straight_pieces() if over else ():
            length = end - start
            dx, dy = length * along_x, length * along_y
            left, right = min(x, x + dx) - 1, max(x, x + dx) + 1
            top, bottom = min(y, y + dy) - 1, max(y, y + dy) + 1
            horizontal = abs(dx) >= abs(dy)
            origin, span = (x, dx) if horizontal else (y, dy)
            steps = max(1, round(length / 5))
            hidden = set()
            for box_left, box_top, box_right, box_bottom, bounds, area, to_part in over:
                if box_left >= right or box_right <= left or box_top >= bottom or box_bottom <= top:
                    continue
                samples = range(steps)
                if steps > 1:
                    low, high = (bounds.left(), bounds.right()) if horizontal else (bounds.top(), bounds.bottom())
                    first, last = sorted(((low - origin) / span * steps, (high - origin) / span * steps))
                    samples = range(max(0, math.floor(first)), min(steps, math.ceil(last)))
                for step in samples:
                    far = length * (step + .5) / steps
                    spot = QPointF(x + far * along_x, y + far * along_y)
                    if area.contains(to_part.map(spot)):
                        hidden.add(step)
            for step in sorted(hidden):
                first, last = start + length * step / steps, start + length * (step + 1) / steps
                if self._hidden and first - self._hidden[-1][1] < 1e-6:
                    self._hidden[-1] = self._hidden[-1][0], last
                else:
                    self._hidden.append((first, last))

    def forget_drawing(self) -> None:
        super().forget_drawing()
        self._on_card = None, None

    @property
    def flows(self) -> bool:
        return self._flow is not None and self._path_length > 2 * self.MARKER_MARGIN

    def _charges(self, label, scale: float) -> tuple:
        """The bits of a data wire, the pictures of its charges, and how far apart these are at this zoom."""
        bits = label if isinstance(label, BitTrain) else None
        badges = {sign: _flow_badge(sign, _resolution(scale)) for sign in ("+−" if bits else (label,))}
        # Value tags are wider than a sign, so they sit further apart. A small map has no room for every charge.
        spacing = self.MARKER_SPACING * (1.6 if is_pwm_label(label) else 1) * _thinned(scale)
        return bits, badges, max(1.0, min(spacing, self._path_length - 2 * self.MARKER_MARGIN))

    def _open_pieces(self):
        """Where charges can be seen: from where to where along the wire, its first point, and its direction."""
        first, last = self.MARKER_MARGIN, self._path_length - self.MARKER_MARGIN
        for end, start, x, y, along_x, along_y in self._straight_pieces():
            here = max(start, first)
            for hides, shows in (*self.hidden(), (last, last)):
                if (until := min(end, last, hides)) > here:
                    yield here, until, x + (here - start) * along_x, y + (here - start) * along_y, along_x, along_y
                here = max(here, shows)

    def flow_on_card(self, painter, begun: float, take):
        """The charges as shapes for a `CardPainter`: every piece of the wire knows where the first one was when the charges had
        come as far as `begun`, and the graphics card moves them on from there. Only new signs need the processor again."""
        label, moved, direction = self._flow
        scale, (source, drawn) = painter.view[0], self._on_card
        look = label, direction, begun, _resolution(scale), _thinned(scale)
        sent = isinstance(label, BitTrain) and (label.end, math.floor(moved / source[-1][-1]) if source and source[-1] else None)
        if source is not None and source[:-1] == look and (not sent or sent == source[-1][:-1]):
            return drawn
        bits, badges, spacing = self._charges(label, scale)
        turns_then, start = divmod(begun * direction, spacing)
        turns = math.floor(moved / spacing) - int(turns_then)  # how many have set off since
        painter.begin()
        badge = painter.kept(_both_signs(_resolution(scale)) if bits else next(iter(badges.values())))
        x, y, wide, high = badge.piece
        plus, minus = ((x, y, wide / 2, high), (1.0, x + wide / 2, y)) if bits else (badge.piece, (0.0, 0.0, 0.0))
        half = next(iter(badges.values())).deviceIndependentSize().width() / 2
        way = 1 if direction >= 0 else -1  # which end a new charge comes from
        for first, last, x, y, along_x, along_y in self._open_pieces():
            while first < last:
                until = min(last, first + 40 * spacing) if bits else last
                line = 0.0, 0.0, 0.0, 0.0
                if bits:
                    # The newest charge on this piece, or the one that comes next, has the last of 48 signs.
                    nearest = math.floor(((first if way > 0 else until) - self.MARKER_MARGIN - (moved - spacing * math.floor(moved / spacing))) / spacing)
                    window = way * (turns - nearest) + 2 - 47
                    shift = window + way * int(turns_then) - (0 if way > 0 else int((self._path_length - 2 * self.MARKER_MARGIN) // spacing))
                    signs = [bits.sign(math.floor((shift + bit) * spacing / self.MARKER_SPACING)) == "+" for bit in range(48)]
                    line = (window, *(sum(1 << bit for bit in range(24) if signs[half_word + bit]) for half_word in (0, 24)), way)
                painter.shape(CHARGES, (along_x, along_y, first, until), (x, y, half, 6.0), piece=plus,
                              ink=(spacing, start, direction, self.MARKER_MARGIN), line=line, first=minus[0], second=minus[1], third=minus[2], sprite=badge)
                x, y, first = x + (until - first) * along_x, y + (until - first) * along_y, until
        self._on_card = (*look, bits and (bits.end, math.floor(moved / spacing), spacing)), take(self)
        return self._on_card[1]

    def paint_flow(self, painter: QPainter, visible: QRectF, scale: float = 1.0) -> None:
        if not self.flows:
            return
        label, moved, direction = self._flow
        bits, badges, spacing = self._charges(label, scale)
        badge, room = next(iter(badges.values())), self._path_length - 2 * self.MARKER_MARGIN
        half_width = badge.deviceIndependentSize().width() / 2
        turns, moved = divmod(moved, spacing)
        distance, end = self.MARKER_MARGIN + moved, self._path_length - self.MARKER_MARGIN
        if bits is not None:  # the charges count up from the first, and the next one always sets off at the wire's source
            number, step = (turns, -1) if direction >= 0 else (-turns - room // spacing, 1)
        left, top, right, bottom = visible.adjusted(-half_width, -6, half_width, 6).getCoords()
        for piece_end, start, x, y, along_x, along_y in self._straight_pieces():
            while distance < piece_end and distance < end:
                at_x, at_y = x + (distance - start) * along_x, y + (distance - start) * along_y
                distance += spacing
                if bits is not None:
                    badge = badges[bits.sign(math.floor(number * spacing / self.MARKER_SPACING))]
                    number += step
                if left <= at_x <= right and top <= at_y <= bottom and not any(
                        first < distance - spacing < last for first, last in self.hidden()):
                    painter.drawPixmap(QPointF(at_x - half_width, at_y - 6), badge)

    def _paint_trace(self, painter: QPainter, path: QPainterPath, color: QColor, width: float = 2.6):
        pen = QPen(color, width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(pen)
        painter.drawPath(path)

    @property
    def has_bridges(self) -> bool:
        return self._bridges is not None

    def paint_bridges(self, painter: QPainter) -> None:
        if self._bridges is not None:
            self._paint_trace(painter, self._bridges, self.trace_color())

    def paint(self, painter: QPainter, option, widget=None) -> None:
        color = self.trace_color()
        if self.isSelected():  # from end to end, so that it can be told from every wire that it crosses
            glow = QColor(theme.accent())
            glow.setAlpha(self.CHOSEN_ALPHA)
            self._paint_trace(painter, self._path, glow, self.CHOSEN_WIDTH)
        self._paint_trace(painter, self._path, color)
        painter.setPen(QPen(self._contact_rim(color), 1.5))
        painter.setBrush(color)
        for x, y in self._junctions:
            painter.drawEllipse(QPointF(x, y), 4, 4)


class BridgeLayer(Repainted, QGraphicsItem):
    """The hops of all wires. They lie over every wire, and under the parts like the wires themselves."""

    def __init__(self):
        super().__init__()
        self.setZValue(4.6)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemUsesExtendedStyleOption)
        self._wires, self._bounds = (), QRectF()

    def show_bridges(self, wires) -> None:
        self.prepareGeometryChange()
        self._wires = tuple(wire for wire in wires if wire.has_bridges)
        self._bounds = QRectF()
        for wire in self._wires:
            self._bounds = self._bounds.united(wire.boundingRect())
        self.update()

    def boundingRect(self) -> QRectF:
        return self._bounds

    def shape(self) -> QPainterPath:
        return QPainterPath()  # a hop belongs to its wire

    def paint(self, painter: QPainter, option, widget=None) -> None:
        for wire in self._wires:
            if wire.boundingRect().intersects(option.exposedRect):
                wire.paint_bridges(painter)


from gui import coil_items, keypad_items, light_items, note_items, part_items, probe_items, storage_items  # noqa: E402,F401  they add their parts to PART_ITEM_CLASSES
