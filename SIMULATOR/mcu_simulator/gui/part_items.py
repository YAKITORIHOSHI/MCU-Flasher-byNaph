"""The map's pictures of the parts that move, light up or are set on the map itself.

Those are the potentiometer, the instruments, the motors, relays and digit displays, the remote control, and the sensors
whose control shows while they are chosen: a slider, or the field in front of them with a target to drag.
"""

from __future__ import annotations

from functools import cache
import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QLinearGradient, QPainterPath, QPen, QPolygonF, QTransform

from gui import component_art
from gui.canvas_items import (LCD_CELL, LED_COLORS, PART_ITEM_CLASSES, DialItem, LcdItem, ModuleItem, Pad, PartItem, PrintedItem,
                              _component_svg, _draw_svg, _light_glow, paint_setting, row, snap, stretched)
from sim.parts.analog import REGULATORS
from sim.parts.basic import RESISTIVE_SENSORS
from sim.parts.infrared import KEYS
from sim.parts.instruments import DIVISIONS, VOLTS
from sim.parts.probes import GAS_SERIES
from sim.parts.transistors import Lm317Part

ModuleItem.ART |= {
    **{part.KIND: (f"INTEGRATED-CIRCUITS/{part.ART}.svg", row(15, 105, *(pin for pin, _ in part.PINS))) for part in (*REGULATORS, Lm317Part)},
    "npn": ("TRANSISTORS/2n2222.svg", row(10, 60, "E", "B", "C")),
    "pnp": ("TRANSISTORS/2n2907.svg", row(10, 60, "E", "B", "C")),
    "nmos": ("TRANSISTORS/irlz44n.svg", row(15, 105, "G", "D", "S")),
    "pmos": ("TRANSISTORS/irf9540n.svg", row(15, 105, "G", "D", "S")),
    "battery-9v": ("BATTERIES/9v.svg", {"V+": (35, 10), "GND": (65, 10)}),
    "dc-motor": ("MOTORS/dc-motor.svg", {"M+": (50, 105), "M-": (80, 105)}),
    "gearmotor": ("MOTORS/gearmotor.svg", {"M+": (25, 200), "M-": (25, 215)}),
    "relay": ("RELAYS/relay.svg", {"NO": (50, 5), "COM": (100, 5), "NC": (150, 5), **row(85, 145, "VCC", "GND", "IN")}),
    "slide-switch": ("BASIC/slide-switch.svg", row(25, 40, "1", "C", "2")),
    "header-8": ("BASIC/header-8.svg", row(10, 10, *map(str, range(1, 9)))),
    "pot": ("BASIC/potentiometer.svg", row(45, 105, "GND", "W", "VCC")),
    "photoresistor": ("SENSORS/photoresistor.svg", row(15, 70, "1", "2")),
    "flex": ("SENSORS/flex.svg", row(15, 325, "1", "2")),
    "force": ("SENSORS/force.svg", row(45, 295, "1", "2")),
    "gas": ("SENSORS/mq-2.svg", row(75, 130, "VCC", "GND", "DO", "AO")),
    "hcsr04": ("SENSORS/hc-sr04.svg", row(105, 140, "VCC", "TRIG", "ECHO", "GND")),
    "ping": ("SENSORS/ping.svg", row(120, 145, "GND", "VCC", "SIG")),
    "pir": ("SENSORS/pir.svg", row(80, 145, "VCC", "OUT", "GND")),
    "seven-segment": ("DISPLAYS/seven-segment.svg", {**row(10, 125, "E", "D", "COM", "C", "DP"), **row(10, 5, "G", "F", "COM2", "A", "B")}),
    "seven-segment-clock": ("DISPLAYS/clock.svg", row(130, 160, "GND", "VCC", "SDA", "SCL")),
    "ir-receiver": ("INFRARED/receiver.svg", row(10, 85, "OUT", "GND", "VCC")),
    "ir-remote": ("INFRARED/remote.svg", {}),
    "function-generator": ("INSTRUMENTS/function-generator.svg", {"V~": (155, 190), "GND": (175, 190)}),
    "oscilloscope": ("INSTRUMENTS/oscilloscope.svg", {"CH1": (165, 220), "CH2": (195, 220), "GND": (225, 220)}),
}


class LooseItem(ModuleItem):
    """It lies on the table: its contacts do not fit a breadboard."""
    PLUGS = False


# ── controls beside a part ───────────────────────────────────────────────────
class Controlled:
    """Shows a control beside its part, over everything else, while the part is chosen or its "Show control" is on."""
    control_shown = False

    def control_rect(self) -> QRectF:
        """The room of the control, in the item's own coordinates."""
        raise NotImplementedError

    def paint_control(self, painter) -> None:
        raise NotImplementedError

    def grip(self) -> QPointF:
        """Where the piece is that a person drags."""
        raise NotImplementedError

    GRIP = 14  # how far from there a press takes it

    def handle_at(self, local):
        away = local - self.grip() if self.control_shown else None
        return "grip" if away is not None and math.hypot(away.x(), away.y()) <= self.GRIP else None

    def _show_control(self) -> None:
        shown = self.isSelected() or bool(self.part.props.get("show_control"))
        if shown != self.control_shown:
            self.prepareGeometryChange()
            self.control_shown = shown
            self.update()

    def refresh(self) -> None:
        super().refresh()
        self._show_control()

    def itemChange(self, change, value):
        result = super().itemChange(change, value)
        if change == self.GraphicsItemChange.ItemSelectedHasChanged:
            self._show_control()
        return result

    def boundingRect(self) -> QRectF:
        return super().boundingRect() | self.control_rect() if self.control_shown else super().boundingRect()

    def shape(self) -> QPainterPath:
        shape = super().shape()
        if self.control_shown:
            shape = QPainterPath(shape)
            shape.addEllipse(self.grip(), self.GRIP, self.GRIP)
        return shape

    def hoverMoveEvent(self, event):
        super().hoverMoveEvent(event)
        if self.handle_at(event.pos()) is not None:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        else:
            self.unsetCursor()


class SliderControl(Controlled):
    """A slider above the part, upright however the part is turned."""
    LONG = 96
    SLIDERS = {"ldr": "lux", "photoresistor": "lux", "flex": "bend", "force": "force", "gas": "ppm", "gas-mq214": "ppm",
               **{part.KIND: "ppm" for part in GAS_SERIES}, "phototransistor": "lux", "photodiode": "lux", "tilt": "tilt", "tmp36": "celsius", "soil": "moisture"}
    COLORS = {"lux": ("#39414b", "#ffc93c"), "bend": ("#8fb7d9", "#2b6cb0"), "force": ("#9fd8c4", "#0f7f63"), "ppm": ("#9ccf9f", "#c2562e"),
              "tilt": ("#c9d3da", "#5b7384"), "celsius": ("#4aa3e0", "#e0503a"), "moisture": ("#c79a62", "#2f83c9")}

    @property
    def _prop(self) -> str:
        return self.SLIDERS[self.part.KIND]

    def _frame(self) -> QTransform:
        """From the slider's own coordinates, with its middle at 0, to those of the item."""
        body = self.wire_body()
        upright = self._upright_transform(body.center())
        high = upright.inverted()[0].mapRect(body).height()
        return QTransform.fromTranslate(body.center().x(), body.center().y() - high / 2 - 26) * upright

    def _share(self) -> float:
        field = getattr(type(self.part), self._prop)
        return (self.part.props[self._prop] - field.minimum) / (field.maximum - field.minimum)

    def control_rect(self):
        return self._frame().mapRect(QRectF(-self.LONG / 2 - 34, -20, self.LONG + 68, 40))

    def grip(self):
        return self._frame().map(QPointF((self._share() - .5) * self.LONG, 0))

    def handle_at(self, local):
        if not self.control_shown:
            return None
        spot = self._frame().inverted()[0].map(local)
        return "grip" if abs(spot.x()) <= self.LONG / 2 + 12 and abs(spot.y()) <= 12 else None

    def settings_at(self, handle, local) -> dict:
        field = getattr(type(self.part), self._prop)
        share = min(1.0, max(0.0, self._frame().inverted()[0].map(local).x() / self.LONG + .5))
        places = 1 if field.step < 1 else 0 if field.step < 10 else -1
        return {self._prop: float(round(field.minimum + share * (field.maximum - field.minimum), places))}

    def paint_control(self, painter):
        painter.setTransform(self._frame(), True)
        low, high = (QColor(color) for color in self.COLORS[self._prop])
        half, share = self.LONG / 2, self._share()
        painter.setPen(QPen(QColor(255, 255, 255, 210), 1))
        painter.setBrush(QColor(255, 255, 255, 215))
        painter.drawRoundedRect(QRectF(-half - 32, -15, self.LONG + 64, 30), 15, 15)
        fill = QLinearGradient(-half, 0, half, 0)
        fill.setColorAt(0, low)
        fill.setColorAt(1, high)
        painter.setPen(QPen(QColor("#3a444c"), 1))
        painter.setBrush(fill)
        painter.drawRoundedRect(QRectF(-half - 4, -4, self.LONG + 8, 8), 4, 4)
        self._paint_ends(painter, half + 19, low, high)
        spot = QPointF((share - .5) * self.LONG, 0)
        painter.setPen(QPen(QColor("#22282d"), 1.4))
        painter.setBrush(QColor("#ffffff"))
        painter.drawEllipse(spot, 9, 9)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor.fromRgbF(*(a + (b - a) * share for a, b in zip(low.getRgbF()[:3], high.getRgbF()[:3]))))
        painter.drawEllipse(spot, 5, 5)

    def _paint_ends(self, painter, away, low, high):
        """What the two ends stand for: night and sun, straight and bent, a light and a firm push, clean air and smoke."""
        left, right, ink = QPointF(-away, 0), QPointF(away, 0), QColor("#3a444c")
        pen = QPen(ink, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(Qt.PenStyle.NoPen)
        if self._prop == "lux":
            moon, bite = QPainterPath(), QPainterPath()
            moon.addEllipse(left, 6.5, 6.5)
            bite.addEllipse(left + QPointF(3.6, -2.4), 6, 6)
            painter.setBrush(ink)
            painter.drawPath(moon - bite)
            painter.setBrush(high)
            painter.drawEllipse(right, 4, 4)
            painter.setPen(QPen(high.darker(115), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            for step in range(8):
                ray = QPointF(math.cos(step * math.pi / 4), math.sin(step * math.pi / 4))
                painter.drawLine(right + ray * 6, right + ray * 8)
        elif self._prop == "bend":
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawLine(left + QPointF(0, -7), left + QPointF(0, 7))
            bent = QPainterPath(right + QPointF(-5, 7))
            bent.cubicTo(right + QPointF(-5, 0), right + QPointF(-1, -5), right + QPointF(6, -5))
            painter.drawPath(bent)
        elif self._prop == "force":
            painter.setBrush(ink)
            painter.drawEllipse(left, 2.5, 2.5)
            painter.drawEllipse(right, 6.5, 6.5)
        elif self._prop == "tilt":  # a can that stands, and one that lies
            painter.setPen(QPen(ink, 1.2))
            painter.setBrush(QColor("#cfd8dd"))
            painter.drawRoundedRect(QRectF(left.x() - 4, -7, 8, 14), 2, 2)
            painter.drawRoundedRect(QRectF(right.x() - 7, -4, 14, 8), 2, 2)
        elif self._prop == "celsius":  # ice and fire
            painter.setPen(QPen(low.darker(115), 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            for step in range(6):
                painter.drawLine(left, left + 6.5 * QPointF(math.cos(step * math.pi / 3), math.sin(step * math.pi / 3)))
            painter.setPen(Qt.PenStyle.NoPen)
            for color, size in ((high, 1.0), (QColor("#ffc04a"), .55)):
                flame = QPainterPath(right + QPointF(0, -8 * size + 1))
                flame.cubicTo(right + QPointF(2, -3) * size, right + QPointF(7, 0) * size, right + QPointF(4.5, 5))
                flame.cubicTo(right + QPointF(2.5, 7.5), right + QPointF(-2.5, 7.5), right + QPointF(-4.5, 5))
                flame.cubicTo(right + QPointF(-6.5, 1) * size, right + QPointF(-2, -1) * size, right + QPointF(0, -8 * size + 1))
                painter.setBrush(color)
                painter.drawPath(flame)
        elif self._prop == "moisture":  # cracked ground and a drop
            painter.setPen(QPen(low.darker(140), 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            for crack in (((-6, 4), (-2, 0), (-3, -5)), ((-2, 0), (3, 2), (6, -2)), ((3, 2), (2, 6))):
                painter.drawPolyline([left + QPointF(*point) for point in crack])
            drop = QPainterPath(right + QPointF(0, -7.5))
            drop.cubicTo(right + QPointF(2, -3), right + QPointF(5.5, -.5), right + QPointF(5.5, 2.5))
            drop.cubicTo(right + QPointF(5.5, 8.5), right + QPointF(-5.5, 8.5), right + QPointF(-5.5, 2.5))
            drop.cubicTo(right + QPointF(-5.5, -.5), right + QPointF(-2, -3), right + QPointF(0, -7.5))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(high)
            painter.drawPath(drop)
        else:
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(left, 5, 5)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(ink)
            for x, y, size in ((-4, 1.5, 3.8), (0, -2, 4.6), (4.5, 1.5, 3.8)):
                painter.drawEllipse(right + QPointF(x, y), size, size)


class LightModuleItem(SliderControl, PartItem):
    """The photoresistor on its module."""


class SlidingItem(SliderControl, ModuleItem):
    """A sensor that measures one thing, which its slider sets."""


class FieldItem(Controlled, ModuleItem):
    """A sensor that looks ahead. In front of it lies the field it sees, with a target to drag."""
    EYES = {"hcsr04": ((52, 59), (203, 59)), "ping": ((57, 64), (213, 64)), "pir": ((95, 59),)}
    LONG = {"hcsr04": 380, "ping": 380, "pir": 320}  # the map's length of the whole field
    INNER = 84  # from the point where its edges would meet, which is inside the part, to where it starts
    GAP = 34  # between the part and the field, for the reading
    SEEN, UNSEEN = "#35b26b", "#e06a72"

    def _apex(self) -> QPointF:
        return QPointF(self.part.SIZE[0] / 2, self.INNER - self.GAP)

    def _scale(self) -> float:
        return self.LONG[self.part.KIND] / getattr(self.part, "FAR", self.part.FIELD[1])

    def _spot(self, distance, angle) -> QPointF:
        away, turn = self.INNER + distance * self._scale(), math.radians(angle)
        return self._apex() + QPointF(away * math.sin(turn), -away * math.cos(turn))

    def grip(self):
        return self._spot(self.part.props["distance"], self.part.props["angle"])

    def _sector(self, near, far, first, last) -> QPainterPath:
        points = [self._spot(far, first + (last - first) * step / 24) for step in range(25)]
        points += [self._spot(near, last + (first - last) * step / 24) for step in range(25)]
        path = QPainterPath()
        path.addPolygon(QPolygonF(points))
        path.closeSubpath()
        return path

    def control_rect(self):
        near, far, side = self.part.FIELD
        grip = self.grip()
        middle = self.part.SIZE[0] / 2
        return (self._sector(near, far, -side, side).boundingRect() | QRectF(grip.x() - 16, grip.y() - 16, 32, 32)
                | QRectF(middle - 90, -self.GAP, 180, self.GAP)).adjusted(-4, -4, 4, 4)

    def settings_at(self, handle, local) -> dict:
        away, limits = local - self._apex(), type(self.part)
        distance = (math.hypot(away.x(), away.y()) - self.INNER) / self._scale()
        angle = math.degrees(math.atan2(away.x(), -away.y()))
        return {name: round(min(field.maximum, max(field.minimum, value)), 1)
                for name, field, value in (("distance", limits.distance, distance), ("angle", limits.angle, angle))}

    def refresh(self):
        super().refresh()
        if self.control_shown and (place := (self.part.place(), self.part.FIELD)) != getattr(self, "_place", None):
            self.prepareGeometryChange()
            self._place = place

    def paint_control(self, painter):
        near, far, side = self.part.FIELD
        seen, grip, motion = self.part.seen, self.grip(), self.part.KIND == "pir"
        color = QColor(self.SEEN if seen else self.UNSEEN)
        edge, fill = QColor(color), QColor(color)
        edge.setAlpha(150)
        fill.setAlpha(34)
        painter.setPen(QPen(edge, 1.2))
        painter.setBrush(fill)
        painter.drawPath(self._sector(near, far, -side, side))
        if motion:  # the lens of a PIR splits its view into beams, and it notices when something crosses them
            painter.setPen(Qt.PenStyle.NoPen)
            fill.setAlpha(44)
            painter.setBrush(fill)
            for beam in range(7):
                start = -side + (2 * beam + .5) * side / 7
                painter.drawPath(self._sector(near, far, start, start + side / 7))
            edge.setAlpha(110)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(edge, 1, Qt.PenStyle.DotLine))
            for share in (1 / 3, 2 / 3):
                painter.drawPath(self._arc(near + (far - near) * share, side))
        line = QPen(QColor("#2f8fa8"), 1.4, Qt.PenStyle.CustomDashLine, Qt.PenCapStyle.RoundCap)
        line.setDashPattern((5, 4))
        painter.setPen(line)
        for eye in self.EYES[self.part.KIND]:
            painter.drawLine(grip, QPointF(*eye))
        if motion:
            self._paint_person(painter, grip, self.part.state()["motion"])
        else:
            painter.setPen(QPen(QColor("#0b5a63"), 1.6))
            painter.setBrush(QColor("#17a2a2"))
            painter.drawEllipse(grip, 12, 12)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 255, 255, 110))
            painter.drawEllipse(grip + QPointF(-4, -4), 3.4, 3.4)
            if seen:
                self._paint_distance(painter)

    def _arc(self, distance, side) -> QPainterPath:
        path = QPainterPath(self._spot(distance, -side))
        for step in range(1, 25):
            path.lineTo(self._spot(distance, -side + 2 * side * step / 24))
        return path

    def _paint_distance(self, painter):
        distance = self.part.props["distance"]
        font = QFont(painter.font())
        font.setPixelSize(15)
        font.setBold(True)
        painter.setFont(font)
        text = f"{distance / 2.54:.1f}in / {distance:.1f}cm"
        wide = QFontMetricsF(font).horizontalAdvance(text) + 12
        area = QRectF(self.part.SIZE[0] / 2 - wide / 2, -self.GAP + 6, wide, 22)
        painter.setTransform(self._upright_transform(area.center()), True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, 205))
        painter.drawRoundedRect(area, 6, 6)
        painter.setPen(QColor("#0b5fa5"))
        painter.drawText(area, Qt.AlignmentFlag.AlignCenter, text)

    def _paint_person(self, painter, grip, motion):
        if motion:  # rings while its output is on
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for size, alpha in ((18, 150), (24, 80)):
                painter.setPen(QPen(QColor(23, 162, 162, alpha), 1.6))
                painter.drawEllipse(grip, size, size)
        painter.setPen(QPen(QColor("#0b5a63"), 1.6))
        painter.setBrush(QColor("#17a2a2"))
        painter.drawEllipse(grip, 14, 14)
        painter.setTransform(self._upright_transform(grip), True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#ffffff"))
        painter.drawEllipse(grip + QPointF(1, -7.5), 2.4, 2.4)
        painter.setPen(QPen(QColor("#ffffff"), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        for limb in (((0, -3.5), (-.5, 2)), ((-.5, 2), (-4, 8)), ((-.5, 2), (3, 4.5), (3.5, 8.5)), ((0, -3), (-4, 0)), ((0, -3), (3.5, -.5), (5.5, -2))):
            painter.drawPolyline([grip + QPointF(*point) for point in limb])


# ── knobs, switches and keys ─────────────────────────────────────────────────
class PotItem(DialItem, ModuleItem):
    MIDDLE = QPointF(57.5, 50)

    def dials(self):
        return {"percent": (self.MIDDLE, 36)}

    def setting_text(self, control):
        return f"{super().setting_text(control)} %"

    def draw_body(self, painter, rect):
        super().draw_body(painter, rect)
        painter.save()
        painter.translate(self.MIDDLE)
        painter.rotate(135 + self.KNOB_SWEEP * self.dial_share("percent"))
        _draw_svg(painter, _component_svg("BASIC/potentiometer-knob.svg"), QRectF(-35, -35, 70, 70))
        painter.setPen(QPen(QColor("#0b0d0f"), 5.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(10, 0), QPointF(30, 0))
        painter.setPen(QPen(QColor("#ffb52e"), 3.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(10, 0), QPointF(30, 0))
        painter.restore()


class Trimmed(DialItem):
    """A module with small trimmers, which turn like every other knob."""
    TRIMMERS = {  # {property: (its middle, its radius, its picture, what follows the number)}
        "lcd-i2c": {"contrast_knob": ((335, 223), 12, "trimmer", " V")},
        "gas": {"threshold": ((158, 45), 11, "trimmer", " V")},
        "pir": {"reach": ((34, 122), 6.6, "trimmer-orange", " m"), "hold": ((57.5, 122), 6.6, "trimmer-orange", " s")},
    }
    LOGARITHMIC = "hold",

    def _trimmers(self) -> dict:
        return self.TRIMMERS["gas" if self.part.KIND.startswith("gas") else self.part.KIND]  # the whole series has one module

    def _below(self) -> float:
        """How far the trimmers lie below their place in the drawing."""
        return 0.0

    def dials(self):
        return {name: (QPointF(x, y + self._below()), size + 3) for name, ((x, y), size, _, _) in self._trimmers().items()}

    def setting_text(self, control):
        return super().setting_text(control) + self._trimmers()[control][3]

    def draw_body(self, painter, rect):
        super().draw_body(painter, rect)
        for name, (middle, _) in self.dials().items():
            _, size, art, _ = self._trimmers()[name]
            painter.save()
            painter.translate(middle)
            painter.rotate(135 + self.KNOB_SWEEP * self.dial_share(name))
            _draw_svg(painter, _component_svg(f"BASIC/{art}.svg"), QRectF(-size, -size, 2 * size, 2 * size))
            painter.restore()


class BackpackLcdItem(Trimmed, LcdItem):
    def _below(self):
        return LCD_CELL[1] * (self.part.rows_n - 2)


class GasItem(Trimmed, SlidingItem):
    pass


class PirItem(Trimmed, FieldItem):
    pass


class SlideSwitchItem(ModuleItem):
    def click_settings(self, local):
        return self.flip("position") if QRectF(14, 4, 52, 23).contains(local) else {}

    def controls(self):
        return {"position": ""}

    def flip(self, name):
        return {"position": "left" if self.part.props["position"] == "right" else "right"}

    def hoverMoveEvent(self, event):
        super().hoverMoveEvent(event)
        self.setToolTip(self.with_key("position", "Click to move the slider") if self.click_settings(event.pos()) else "")

    def draw_body(self, painter, rect):
        super().draw_body(painter, rect)
        left = 20 if self.part.props["position"] == "left" else 41
        painter.setPen(QPen(QColor("#0b0d0f"), .8))
        painter.setBrush(QColor("#3c454c"))
        painter.drawRoundedRect(QRectF(left, 5.5, 19, 20), 2.5, 2.5)
        painter.setPen(QPen(QColor("#7d8890"), 1.2))
        for x in (5, 9.5, 14):
            painter.drawLine(QPointF(left + x, 9), QPointF(left + x, 22))


class Resizing:
    """A picture whose size and pins follow from a property. Its first pin stays where it is, with its wires."""

    def __init__(self, part):
        super().__init__(part)
        self._shape = part.SIZE, len(self._pads)

    def refresh(self):
        shape = (wide, high), _ = self.part.SIZE, len(self.part.terminals())
        if shape != self._shape:
            pin = self.mapToScene(self._pads[0].pos)
            self.prepareGeometryChange()
            self._shape = shape
            self._layout_pads()
            self._straight = [pad.pos for pad in self._pads]
            self.setTransformOriginPoint(snap(wide / 2), snap(high / 2))
            self.moveBy(*(pin - self.mapToScene(self._pads[0].pos)).toTuple())
            self._bend_legs()
            if self.scene() is not None:
                self.scene().pins_changed(self)
        super().refresh()


class Draining:
    """A battery whose menu offers a new one."""

    def menu_settings(self):
        return {"New, fully charged": ("charged", 100)}


class BatteryItem(Draining, PrintedItem, LooseItem):
    def art(self):
        part = self.part
        return component_art.nine_volt(part.type, part.NOMINAL, part.AMP_HOURS, part.props["charged"])


class CoinCellItem(Draining, Resizing, PrintedItem):
    LOOKS = "chemistry",

    def _layout_pads(self):
        wide, high = self.part.SIZE
        self._pads = [Pad(name, QPointF(wide // 2 + x, high - 5), info["label"]) for (name, info), x in zip(self.part.terminals().items(), (-15, 15))]

    def caption(self):
        return f"{self.part.type} {self.part.LABEL.lower()}"

    def art(self):
        part = self.part
        return component_art.coin_cell(part.type, part.SIZE, part.NOMINAL, part.AMP_HOURS, part.props["charged"])


class BatteryCaseItem(Draining, Resizing, PrintedItem):
    """A case for one to four cells. A right click offers how many and how they are joined, and a click on its switch turns it on or off."""
    PLUGS = False
    LOOKS = "cells", "joined", "enabled"

    def _layout_pads(self):
        middle = self.part.SIZE[0] // 2
        self._pads = [Pad(name, QPointF(middle + x, 5), info["label"]) for (name, info), x in zip(self.part.terminals().items(), (15, -15))]

    def art(self):
        return component_art.battery_case(self.part.CELL, self.part.count, self.part.is_on, self.part.parallel, self.part.type,
                                          self.part.cell.volts, self.part.props["charged"])

    def menu_settings(self):
        joined = {f"In {way}, {volts:g} V": ("joined", way) for way, volts in (("series", self.part.cell.volts * self.part.count), ("parallel", self.part.cell.volts))}
        return ({f"{number} {'battery' if number == 1 else 'batteries'}": ("cells", number) for number in range(1, 5)}
                | (joined if self.part.count > 1 else {}) | super().menu_settings())

    def click_settings(self, local):
        return self.flip("enabled") if QRectF(self.part.SIZE[0] / 2 - 22, self.part.HIGH - 43, 44, 23).contains(local) else {}

    def controls(self):
        return {"enabled": ""}

    def flip(self, name):
        return {"enabled": not self.part.props["enabled"]}

    def hoverMoveEvent(self, event):
        super().hoverMoveEvent(event)
        self.setToolTip(self.with_key("enabled", f"Click to switch it {'off' if self.part.is_on else 'on'}") if self.click_settings(event.pos()) else "")


class RemoteItem(LooseItem):
    """Its keys work while the circuit runs. Until then a press moves the remote like any other part."""
    LABELS = {"PREV": "|◀◀", "NEXT": "▶▶|", "PLAY": "▶||"}
    LETS_GO = {"key": ""}
    COLORS = {"CH−": "#b3403c", "CH": "#b3403c", "CH+": "#b3403c", "EQ": "#8a5fc0"}

    @staticmethod
    @cache
    def keys() -> dict:
        return {name: QRectF(14 + 43 * (at % 3), 42 + 35 * (at // 3), 36, 28) for at, name in enumerate(KEYS)}

    def handle_at(self, local):
        return next((name for name, area in self.keys().items() if area.contains(local)), None) if self.part.live else None

    def controls(self):
        return {name: f"key {name}" for name in KEYS}

    def hoverMoveEvent(self, event):
        super().hoverMoveEvent(event)
        self.setToolTip(self.with_key(self.handle_at(event.pos())))

    def settings_at(self, handle, local):
        return {"key": handle}

    def draw_body(self, painter, rect):
        super().draw_body(painter, rect)
        held = self.part.key
        font = QFont(painter.font())
        font.setBold(True)
        for name, area in self.keys().items():
            color = QColor(self.COLORS.get(name, "#4a555e" if name[:1].isdigit() else "#2f6f9f"))
            painter.setPen(QPen(QColor("#0b0d0f"), 1))
            painter.setBrush(color.lighter(150) if name == held else color)
            painter.drawRoundedRect(area.translated(0, 1.5) if name == held else area, 11, 11)
            font.setPixelSize(13 if name.isdigit() else 10 if len(name) < 4 else 9)
            painter.setFont(font)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(area, Qt.AlignmentFlag.AlignCenter, self.LABELS.get(name, name))
        if held:
            _light_glow(painter, QPointF(75, 26), QColor("#ff4b4b"), 14, .9)


# ── what moves and lights up in a run ────────────────────────────────────────
class MotorItem(LooseItem):
    def draw_body(self, painter, rect):
        super().draw_body(painter, rect)
        state = self.part.state()
        middle, speed = QPointF(65, 47), min(1.0, abs(state["rpm"]) / 9000)
        painter.save()
        painter.translate(middle)
        painter.rotate(state["angle"])
        _draw_svg(painter, _component_svg("MOTORS/gear.svg"), QRectF(-30, -30, 60, 60))
        painter.restore()
        if speed > .02:  # its teeth blur
            painter.setPen(QPen(QColor(240, 183, 58, round(150 * speed)), 8))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(middle, 23.5, 23.5)


class GearmotorItem(LooseItem):
    def draw_body(self, painter, rect):
        super().draw_body(painter, rect)
        turn = math.radians(self.part.state()["angle"])
        for shift in (0, math.pi):  # the two flats of the axle, as they come around
            if (toward := math.cos(turn + shift)) > .05:
                y = 65 + 8 * math.sin(turn + shift)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(120, 133, 142, round(150 * toward)))
                for x, wide in ((5, 25), (65, 40), (140, 25)):
                    painter.drawRoundedRect(QRectF(x, y - 3 * toward, wide, 6 * toward).intersected(QRectF(0, 57, 170, 16)), 1.5, 1.5)


def _led(painter, spot, color, on):
    """A small LED on a circuit board, on its seat in the picture."""
    lens = QRectF(spot.x() - 3, spot.y() - 2.4, 6, 4.8)
    painter.setPen(QPen(QColor(color).darker(150) if on else QColor("#7f8a92"), .5))
    painter.setBrush(QColor(color) if on else QColor(color).darker(330))
    painter.drawRoundedRect(lens, 1.2, 1.2)
    if on:
        _light_glow(painter, spot, QColor(color), 14, .95)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, 220))
        painter.drawEllipse(spot, 1.6, 1.3)


RELAY_POWER, RELAY_ON = "#ff4b4b", "#43e08a"


def _words(painter, area: QRectF, size: float, text: str, color="#e8eef2", weight=QFont.Weight.Bold,
           alignment=Qt.AlignmentFlag.AlignCenter) -> None:
    font = QFont(painter.font())
    font.setWeight(weight)
    font.setPixelSize(size)
    painter.setFont(font)
    painter.setPen(QColor(color))
    painter.drawText(area, alignment, text)


class RelayItem(LooseItem):
    JUMPER = {"HIGH": QRectF(138.8, 116.5, 17.4, 9), "LOW": QRectF(147.3, 116.5, 17.4, 9)}

    def draw_body(self, painter, rect):
        super().draw_body(painter, rect)
        state = self.part.state()
        _draw_svg(painter, _component_svg("RELAYS/jumper.svg"), self.JUMPER[self.part.props["trigger"]])
        _led(painter, QPointF(20.5, 90), RELAY_POWER, state["powered"])
        _led(painter, QPointF(180, 90), RELAY_ON, bool(state["on"]))


class RelayBoardItem(Resizing, LooseItem):
    """A picture of the board, one for each input and each channel, and the words upright over them."""
    LOOKS = "channels",
    WIDE = 70

    def _slot(self, number) -> tuple[float, bool]:
        """Where a channel starts, counted from 0, and whether it is in the upper row."""
        return 65 + self.WIDE * (number % self.part.ROW), number < self.part.ROW

    def _layout_pads(self):
        high = self.part.SIZE[1]
        spots = {name: (5, 20 + 15 * place) for place, name in enumerate(("VCC", "GND", *(f"IN{name}" for name in self.part.names)))}
        for number, name in enumerate(self.part.names):
            x, upper = self._slot(number)
            for place, contact in enumerate(("NO", "COM", "NC") if upper else ("NC", "COM", "NO")):
                spots[contact + name] = x + 15 + 20 * place, 5 if upper else high - 5
        self._pads = [Pad(name, QPointF(*spots[name]), info["label"]) for name, info in self.part.terminals().items()]

    def draw_body(self, painter, rect):
        state, (wide, high) = self.part.state(), self.part.SIZE
        _draw_svg(painter, stretched("RELAYS/board.svg", wide - 210, high - 300), QRectF(0, 0, wide, high))
        for name, spot in self._pads_at_rest():
            if name.startswith(("VCC", "GND", "IN")):
                _draw_svg(painter, _component_svg("RELAYS/input.svg"), QRectF(spot.x() - 6, spot.y() - 7.5, 12, 15))
                _words(painter, QRectF(14, spot.y() - 6, 30, 12), 7, name, alignment=Qt.AlignmentFlag.AlignVCenter)
        _led(painter, QPointF(52, 20), RELAY_POWER, state["powered"])
        room, left = QRectF(72, 139, wide - 78, 22), Qt.AlignmentFlag.AlignVCenter
        _words(painter, room.adjusted(0, 0, 0, -9), 8, f"{self.part.count} RELAY MODULE", weight=QFont.Weight.ExtraBold, alignment=left)
        _words(painter, room.adjusted(0, 11, 0, 0), 6, "COIL 5V DC", "#93a5b1", alignment=left)
        self._paint_trigger(painter, QPointF(room.right() - 47, 147))
        for number, name in enumerate(self.part.names):
            self._paint_channel(painter, *self._slot(number), high, name, name in state["on"])

    def _paint_trigger(self, painter, spot):
        """The jumper that chooses whether HIGH or LOW switches a channel on."""
        _draw_svg(painter, _component_svg("RELAYS/jumper-pins.svg"), QRectF(spot.x() + 9, spot.y(), 27, 9))
        _draw_svg(painter, _component_svg("RELAYS/jumper.svg"), QRectF(spot.x() + (9.8 if self.part.props["trigger"] == "HIGH" else 17.8), spot.y(), 17.4, 9))
        for x, letter in ((spot.x(), "H"), (spot.x() + 37, "L")):
            _words(painter, QRectF(x, spot.y() - 1, 8, 11), 6, letter)

    def _paint_channel(self, painter, x, upper, high, name, on):
        painter.save()
        if upper:
            painter.translate(x, 0)
        else:
            painter.translate(x + self.WIDE, high)
            painter.rotate(180)
        _draw_svg(painter, _component_svg("RELAYS/channel.svg"), QRectF(0, 0, 70, 132))
        _led(painter, QPointF(49.5, 123.6), RELAY_ON, on)
        painter.restore()
        top = 42 if upper else high - 114  # of the relay itself
        _words(painter, QRectF(x + 6, top + 6, 58, 30), 22, name, "#ffffff", QFont.Weight.ExtraBold)
        _words(painter, QRectF(x + 6, top + 38, 58, 11), 8, "5V DC", "#ffffff")
        _words(painter, QRectF(x + 6, top + 48, 58, 10), 6.4, "10A 250VAC", "#cfe4fb")
        _words(painter, QRectF(x + 6, top + 57, 58, 9), 5.4, "SRD-05VDC", "#a9cdf2")
        beside = QRectF(x + 56, 118.6, 14, 10) if upper else QRectF(x, high - 128.6, 14, 10)
        _words(painter, beside, 6.4, f"K{name}")
        for place, contact in enumerate(("NO", "COM", "NC") if upper else ("NC", "COM", "NO")):
            _words(painter, QRectF(x + 5 + 20 * place, 30 if upper else high - 41, 20, 11), 7, contact)

    def _pads_at_rest(self):
        return [(pad.name, spot) for pad, spot in zip(self._pads, getattr(self, "_straight", [pad.pos for pad in self._pads]))]


# The seven bars of a digit that is 1 wide and 2 high, as corners, in the order A to G.
_BAR = .16
_SLANT = .1


@cache
def _bars() -> tuple:
    def across(y):
        return (.06, y), (_BAR, y - _BAR / 2), (1 - _BAR, y - _BAR / 2), (.94, y), (1 - _BAR, y + _BAR / 2), (_BAR, y + _BAR / 2)

    def down(x, y):
        return (x, y + .06), (x + _BAR / 2, y + _BAR), (x + _BAR / 2, y + 1 - _BAR), (x, y + .94), (x - _BAR / 2, y + 1 - _BAR), (x - _BAR / 2, y + _BAR)
    return across(0), down(1, 0), down(1, 1), across(2), down(0, 1), down(0, 0), across(1)


def paint_digit(painter, area: QRectF, light, color: str) -> None:
    """One digit and its point. ``light`` has the brightness of A to G and DP."""
    def place(x, y):
        return QPointF(area.x() + (x + _SLANT * (1 - y / 2)) * area.width(), area.y() + y * area.height() / 2)
    dark, lit = QColor("#2d3235"), QColor(LED_COLORS[color])
    shapes = [QPolygonF([place(*corner) for corner in bar]) for bar in _bars()]
    for shape, level in zip((*shapes, None), light):
        shade = QColor.fromRgbF(*(a + (b - a) * min(1.0, level) for a, b in zip(dark.getRgbF()[:3], lit.getRgbF()[:3])))
        painter.setPen(QPen(QColor(lit.red(), lit.green(), lit.blue(), 90), area.width() * .07) if level > .3 else Qt.PenStyle.NoPen)
        painter.setBrush(shade)
        if shape is not None:
            painter.drawPolygon(shape)
        else:
            painter.drawEllipse(place(1.18, 2), area.width() * .09, area.width() * .09)


class SegmentItem(ModuleItem):
    def draw_body(self, painter, rect):
        super().draw_body(painter, rect)
        paint_digit(painter, QRectF(17, 29, 39, 72), self.part.state()["segments"], self.part.props["color"])


class ClockItem(ModuleItem):
    def draw_body(self, painter, rect):
        super().draw_body(painter, rect)
        state = self.part.state()
        for number, bits in enumerate(state["digits"]):
            light = [state["light"] * (bits >> at & 1) for at in range(8)]
            paint_digit(painter, QRectF(28 + 62 * number + 16 * (number > 1), 36, 36, 66), light, state["color"])
        on = state["light"] if state["colon"] else 0
        lit, dark = QColor(LED_COLORS[state["color"]]), QColor("#2d3235")
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor.fromRgbF(*(a + (b - a) * on for a, b in zip(dark.getRgbF()[:3], lit.getRgbF()[:3]))))
        for y in (56, 82):
            painter.drawEllipse(QPointF(154 - (y - 69) * .05, y), 3.6, 3.6)


class IrReceiverItem(ModuleItem):
    def draw_body(self, painter, rect):
        super().draw_body(painter, rect)
        if self.part.live and self.part.state()["busy"]:
            _light_glow(painter, QPointF(25, 27), QColor("#ff5a52"), 18, .8)


class PingItem(FieldItem):
    def draw_body(self, painter, rect):
        super().draw_body(painter, rect)
        _led(painter, QPointF(135, 28), "#43e08a", self.part.live and self.part.state()["echoing"])


# ── instruments ──────────────────────────────────────────────────────────────
class GeneratorItem(DialItem, LooseItem):
    LOGARITHMIC = "frequency",
    ROWS = {"frequency": 34, "amplitude": 86, "offset": 138}
    WAVES = {"square": QRectF(204, 17, 34, 34), "sine": QRectF(244, 17, 34, 34), "triangle": QRectF(284, 17, 34, 34)}
    SWITCH = QRectF(14, 178, 50, 24)

    def dials(self):
        return {name: (QPointF(156, y), 19) for name, y in self.ROWS.items()}

    def scroll_step(self, control):
        """A tenth of the number that its display shows."""
        hertz = self.part.props["frequency"]
        return self.SCROLL_STEP * (1 if control != "frequency" or hertz < 1e3 else 1e3 if hertz < 1e6 else 1e6)

    def setting_text(self, control):
        return f"Frequency · {self.part.hertz_text()}" if control == "frequency" else f"{super().setting_text(control)} V"

    def click_settings(self, local):
        if self.SWITCH.contains(local):
            return self.flip("enabled")
        return next(({"waveform": name} for name, area in self.WAVES.items() if area.contains(local)), {})

    def hoverMoveEvent(self, event):
        super().hoverMoveEvent(event)
        if settings := self.click_settings(event.pos()):
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            name, value = next(iter(settings.items()))
            self.setToolTip(f"{value.capitalize()} wave" if name == "waveform" else
                            self.with_key("enabled", "Turn output on" if value else "Turn output off"))

    def draw_body(self, painter, rect):
        super().draw_body(painter, rect)
        props, live = self.part.props, self.part.live
        font = QFont(painter.font())
        texts = self.part.hertz_text(), f"{props['amplitude']:.2f} V", f"{props['offset']:.2f} V"
        for (name, y), text in zip(self.ROWS.items(), texts):
            self.paint_marker(painter, name, 10, 1.5)
            screen = QRectF(16, y - 16, 104, 34)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#c6d3d9"))
            painter.drawRoundedRect(screen, 1.5, 1.5)
            if not live or not props["enabled"]:
                label = {"frequency": "Frequency", "amplitude": "Peak to peak", "offset": "Offset"}[name]
                paint_setting(painter, screen, text, "Output off" if live and name == "frequency" else label, self.adjusting == name)
                continue
            font.setBold(True)
            font.setPixelSize(20)
            painter.setFont(font)
            painter.setPen(QColor("#193a60" if self.adjusting == name else "#123721"))
            painter.drawText(screen, Qt.AlignmentFlag.AlignCenter, text)
        for name, area in self.WAVES.items():
            chosen = name == props["waveform"]
            painter.setPen(QPen(QColor("#1483c8" if chosen else "#8b959b"), 1.6 if chosen else 1))
            painter.setBrush(QColor("#f4fbff" if chosen else "#dfe3e5"))
            painter.drawRoundedRect(area, 4, 4)
            x, y = area.center().toTuple()
            shape = QPainterPath(QPointF(x - 10, y))
            if name == "square":
                for point in ((x - 10, y - 7), (x, y - 7), (x, y + 7), (x + 10, y + 7), (x + 10, y)):
                    shape.lineTo(*point)
            elif name == "sine":
                shape.cubicTo(x - 6, y - 14, x - 3, y - 10, x, y)
                shape.cubicTo(x + 3, y + 10, x + 6, y + 14, x + 10, y)
            else:
                for point in ((x - 5, y - 7), (x + 5, y + 7), (x + 10, y)):
                    shape.lineTo(*point)
            painter.setPen(QPen(QColor("#1483c8" if chosen else "#59636a"), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(shape)
        on = props["enabled"]
        painter.setPen(QPen(QColor("#8b959b"), 1))
        painter.setBrush(QColor("#bfe6cd" if on else "#d3d8db"))
        painter.drawRoundedRect(self.SWITCH, 12, 12)
        painter.setPen(QPen(QColor("#33393d"), .8))
        painter.setBrush(QColor("#4b5256"))
        painter.drawRoundedRect(QRectF(39 if on else 17, 180.5, 22, 19), 9.5, 9.5)
        font.setBold(True)
        font.setPixelSize(9)
        painter.setFont(font)
        painter.setPen(QColor("#123721" if on else "#59636a"))
        painter.drawText(QRectF(16 if on else 40, 178, 22, 24), Qt.AlignmentFlag.AlignCenter, "ON" if on else "OFF")


class ScopeItem(DialItem, LooseItem):
    SCREEN = QRectF(16, 16, 236, 178)
    KNOBS = {"time": 40, "volts1": 92, "volts2": 144, "trigger": 196}
    TRACES = {"CH1": "#ffd23f", "CH2": "#35d3ee"}

    def dials(self):
        return {name: (QPointF(308, y), 18) for name, y in self.KNOBS.items()}

    def setting_text(self, control):
        return super().setting_text(control) + (" V" if control == "trigger" else "")

    def draw_body(self, painter, rect):
        super().draw_body(painter, rect)
        for name in self.KNOBS:
            self.paint_marker(painter, name, 9.5, 1.5)
        state, props, screen = self._last_state or self.part.state(), self.part.props, self.SCREEN
        live = self.part.live
        graph = screen.adjusted(4, 16, -4, -18)
        wide, high = graph.width() / DIVISIONS, graph.height() / 8
        painter.save()
        if not live:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#5b6a72"))  # paler than in a run, so its settings can be read
            painter.drawRoundedRect(screen, 2, 2)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 38), .6))
        for line in range(DIVISIONS + 1):
            painter.drawLine(QPointF(graph.left() + line * wide, graph.top()), QPointF(graph.left() + line * wide, graph.bottom()))
        for line in range(9):
            painter.drawLine(QPointF(graph.left(), graph.top() + line * high), QPointF(graph.right(), graph.top() + line * high))
        painter.setPen(QPen(QColor(255, 255, 255, 95), .7))
        painter.drawLine(QPointF(graph.center().x(), graph.top()), QPointF(graph.center().x(), graph.bottom()))
        painter.drawLine(QPointF(graph.left(), graph.center().y()), QPointF(graph.right(), graph.center().y()))
        scales = {"CH1": VOLTS[props["volts1"]], "CH2": VOLTS[props["volts2"]]}
        font = QFont(painter.font())
        font.setBold(True)
        font.setPixelSize(9)
        painter.setFont(font)
        settings = (("CH1", f"{props['volts1']}/div", "#ffd23f", 0), ("CH2", f"{props['volts2']}/div", "#35d3ee", 64),
                    ("", f"{props['time']}/div", "#e4ecef", 128), ("T", f"{props['trigger']:g} V", "#ff9a3c", 182))
        for name, text, color, x in settings:
            painter.setPen(QColor(color))
            painter.drawText(QRectF(screen.left() + 6 + x, screen.top() + 1, 70, 14), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                             f"{name} {text}".strip())
        level = graph.center().y() - props["trigger"] / scales["CH1"] * high
        if graph.top() <= level <= graph.bottom():
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#ff9a3c"))
            painter.drawPolygon(QPolygonF([QPointF(graph.left() - 3, level - 3.5), QPointF(graph.left() + 3, level), QPointF(graph.left() - 3, level + 3.5)]))
        if live:
            for place, (pin, (line, text)) in enumerate(state["picture"].items()):
                color, step = QColor(self.TRACES[pin]), graph.width() / (len(line) - 1)
                painter.setPen(color)
                painter.drawText(QRectF(screen.left() + 6 + 112 * (pin == "CH2"), screen.bottom() - 16, 112, 14),
                                 Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
                painter.save()
                painter.setClipRect(graph, Qt.ClipOperation.IntersectClip)
                painter.setPen(QPen(color, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPolyline([QPointF(graph.left() + at * step, graph.center().y() - volts / scales[pin] * high) for at, volts in enumerate(line)])
                painter.restore()
            if not state["picture"]:
                painter.setPen(QColor("#9fb0b8"))
                painter.drawText(graph, Qt.AlignmentFlag.AlignCenter, "Connect GND and a channel" if state["on"] else "")
        painter.restore()


PART_ITEM_CLASSES |= {
    **{part.KIND: ModuleItem for part in (*REGULATORS, Lm317Part)},
    **dict.fromkeys(("npn", "pnp", "nmos", "pmos", "header-8"), ModuleItem),
    "battery-9v": BatteryItem, "battery-cr2032": CoinCellItem, "battery-aa": BatteryCaseItem, "battery-aaa": BatteryCaseItem,
    **{part.KIND: SlidingItem for part in RESISTIVE_SENSORS},
    "gas": GasItem, "lcd-i2c": BackpackLcdItem, "ldr": LightModuleItem, "hcsr04": FieldItem, "ping": PingItem, "pir": PirItem,
    "pot": PotItem, "slide-switch": SlideSwitchItem, "ir-remote": RemoteItem, "ir-receiver": IrReceiverItem,
    "dc-motor": MotorItem, "gearmotor": GearmotorItem, "relay": RelayItem, "relay-board": RelayBoardItem,
    "seven-segment": SegmentItem, "seven-segment-clock": ClockItem,
    "function-generator": GeneratorItem, "oscilloscope": ScopeItem,
}
