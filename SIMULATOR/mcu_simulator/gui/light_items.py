"""The map's pictures of the light bulb, the light sensors and the NeoPixels."""

from __future__ import annotations

from math import cos, pi, sin

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainterPath, QPen

from gui.canvas_items import PART_ITEM_CLASSES, ModuleItem, _light_glow, row
from gui.part_items import LooseItem, SlidingItem
from sim.parts.neopixels import NEOPIXELS

ModuleItem.ART |= {
    "light-bulb": ("LIGHTS/light-bulb.svg", {"1": (25, 125), "2": (55, 125)}),
    "phototransistor": ("LIGHTS/phototransistor.svg", row(15, 75, "C", "E")),
    "photodiode": ("LIGHTS/photodiode.svg", {"A": (15, 65), "K": (45, 65)}),
}


def _pixels(part) -> tuple[dict, tuple]:
    """Where a NeoPixel part has its pins, and the middle of each of its lights with how far it is turned."""
    wide, high = part.SIZE
    if part.SHAPE == "ring":
        middle, away = wide / 2, wide / 2 - 20
        turns = [360 * number / part.COUNT for number in range(part.COUNT)]
        return (row(middle - 22.5, high - 5, "DIN", "VCC", "GND", "DOUT"),
                tuple((middle + away * sin(turn * pi / 180), middle - away * cos(turn * pi / 180), 19, turn) for turn in turns))
    if part.SHAPE == "strip":
        return ({"VCC": (10, 10), "DIN": (10, 25), "GND": (10, 40), "DOUT": (wide - 10, 25)},
                tuple((30 + 30 * number, 25, 21, 0) for number in range(part.COUNT)))
    return row(15, 85, "DIN", "VCC", "GND", "DOUT"), ((37.5, 28, 30, 0),)


ModuleItem.ART |= {part.KIND: (f"LIGHTS/{part.KIND}.svg", _pixels(part)[0]) for part in NEOPIXELS}


def pixel_color(red: int, green: int, blue: int) -> tuple[QColor, float]:
    """The colour that an eye sees in a light, and how bright it looks from 0 to 1."""
    most = max(red, green, blue)
    if not most:
        return QColor(), 0.0
    whiter = lambda level: round(255 * (.12 + .88 * (level / most) ** .7))
    return QColor(whiter(red), whiter(green), whiter(blue)), (most / 255) ** .45


def paint_pixel(painter, spot: QPointF, size: float, rgb) -> None:
    """A WS2812B that shines: its window fills with its colour, and the light falls on what is around it."""
    color, level = pixel_color(*rgb)
    if not level:
        return
    _light_glow(painter, spot, QColor(color), size * (.8 + .9 * level), .35 + .5 * level)
    window = QColor(color)
    window.setAlphaF(.45 + .55 * level)
    painter.setPen(QPen(color.lighter(125), size * .03))
    painter.setBrush(window)
    painter.drawEllipse(spot, size * .36, size * .36)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(255, 255, 255, round(190 * level)))
    painter.drawEllipse(spot, size * .13, size * .13)


class NeoPixelItem(ModuleItem):
    ANIMATED = True

    def draw_body(self, painter, rect):
        super().draw_body(painter, rect)
        colors = self.part.state()["colors"]
        if any(colors):
            for number, (x, y, size, _) in enumerate(_pixels(self.part)[1]):
                green, red, blue = colors[3 * number:3 * number + 3]
                paint_pixel(painter, QPointF(x, y), size, (red, green, blue))


class NeoPixelStripItem(NeoPixelItem, LooseItem):
    """A strip and a ring lie on the table."""


class LightBulbItem(LooseItem):
    ANIMATED = True

    def draw_body(self, painter, rect):
        super().draw_body(painter, rect)
        light = self.part.state()["light"]
        if self.part.broken:  # its wire is gone, and the glass is black inside
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(20, 18, 24, 120))
            painter.drawEllipse(QPointF(40, 42), 27, 26)
        elif light:
            strong = min(1.0, light) ** .5
            glow = QColor(255, round(120 + 110 * strong), round(30 + 130 * strong))
            _light_glow(painter, QPointF(40, 42), QColor(glow), 26 + 46 * strong, .25 + .7 * strong)
            wire = QPainterPath(QPointF(31, 47))
            for number, x in enumerate(range(34, 50, 3)):
                wire.lineTo(x, 48 if number % 2 else 41)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for color, wide in ((glow, 5), (QColor(255, 250, 225), 2)):
                color.setAlphaF(.35 + .65 * strong)
                painter.setPen(QPen(color, wide, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                painter.drawPath(wire)


PART_ITEM_CLASSES |= {
    "light-bulb": LightBulbItem, "phototransistor": SlidingItem, "photodiode": SlidingItem,
    **{part.KIND: NeoPixelStripItem if part.COUNT > 1 else NeoPixelItem for part in NEOPIXELS},
}
