"""The map's pictures of the switches that are set on the part itself, and of the sensors with a slider or a field."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPen, QRadialGradient

from gui.canvas_items import PART_ITEM_CLASSES, ModuleItem, _component_svg, _draw_svg, row
from gui.part_items import FieldItem, SlidingItem
from sim.parts.probes import GAS_SERIES
from sim.parts.switches import DIP_SWITCHES

ModuleItem.ART |= {
    **{part.KIND: (f"SWITCHES/{part.KIND}.svg", {f"{side}{number}": (15 * number, y) for side, y in (("A", 5), ("B", 80))
                                                 for number in range(1, part.LEVERS * part.POLES + 1)}) for part in DIP_SWITCHES},
    "tilt": ("SWITCHES/tilt.svg", row(15, 90, "1", "2")),
    "tmp36": ("SENSORS/tmp36.svg", row(10, 60, "VCC", "OUT", "GND")),
    "soil": ("SENSORS/soil.svg", row(20, 10, "VCC", "GND", "SIG")),
    **{part.KIND: (f"SENSORS/mq-{part.KIND.removeprefix('gas-mq')}.svg", ModuleItem.ART["gas"][1]) for part in GAS_SERIES},
    "gas-mq214": ("SENSORS/mq-214.svg", row(20, 110, "H1", "A", "B", "H2")),
    "ir-distance": ("SENSORS/gp2y0a21.svg", row(85, 100, "VO", "GND", "VCC")),
    "vl53l1x": ("SENSORS/vl53l1x.svg", row(30, 100, "VCC", "GND", "SDA", "SCL", "XSHUT", "GPIO1")),
}
FieldItem.EYES |= {"ir-distance": ((58, 37), (136, 37)), "vl53l1x": ((55, 27), (80, 27))}
FieldItem.LONG |= {"ir-distance": 320, "vl53l1x": 400}


class DipSwitchItem(ModuleItem):
    @property
    def KEYS_ACROSS(self) -> int:  # noqa: N802
        return 4 if self.part.LEVERS == 4 else 3

    def _levers(self) -> list[tuple[str, QRectF]]:
        poles = self.part.POLES
        return [(name, QRectF(15 * poles * number + 7.5 * (poles + 1) - 5, 27, 10, 31)) for number, name in enumerate(self.part.LIVE)]

    def _lever_at(self, local) -> str | None:
        return next((name for name, area in self._levers() if area.adjusted(-2, -3, 2, 3).contains(local)), None)

    def click_settings(self, local) -> dict:
        name = self._lever_at(local)
        return self.flip(name) if name else {}

    def controls(self):
        return {name: f"switch {number}" if len(self.part.LIVE) > 1 else "" for number, name in enumerate(self.part.LIVE, 1)}

    def flip(self, name):
        return {name: not self.part.props[name]}

    def hoverMoveEvent(self, event):
        super().hoverMoveEvent(event)
        self.setToolTip(self.with_key(self._lever_at(event.pos())))
        if self._lever_at(event.pos()):
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.unsetCursor()

    def draw_body(self, painter, rect):
        super().draw_body(painter, rect)
        for name, area in self._levers():
            piece = QRectF(area.x() + 1.2, area.y() + (1.5 if self.part.props[name] else 14.5), 7.6, 15)
            light = QLinearGradient(piece.topLeft(), piece.bottomLeft())
            light.setColorAt(0, QColor("#ffffff"))
            light.setColorAt(1, QColor("#c9d0d4"))
            painter.setPen(QPen(QColor("#4c555b"), .7))
            painter.setBrush(light)
            painter.drawRoundedRect(piece, 1.4, 1.4)
            painter.setPen(QPen(QColor("#96a0a6"), .8))
            for shift in (5, 7.5, 10):
                painter.drawLine(piece.topLeft() + QPointF(1.6, shift), piece.topRight() + QPointF(-1.6, shift))


class TiltItem(SlidingItem):
    """Its can leans as far as its slider says, and its balls roll."""

    def draw_body(self, painter, rect):
        super().draw_body(painter, rect)
        lean, foot = float(self.part.props["tilt"]), QPointF(22.5, 62)
        painter.save()
        painter.translate(foot)
        painter.rotate(lean)
        painter.translate(-foot)
        _draw_svg(painter, _component_svg("SWITCHES/tilt-can.svg"), QRectF(0, 0, 45, 65))
        for y in ((45, 32) if self.part.closed else (26, 39)):
            spot = QPointF(22.5, y)
            shine = QRadialGradient(spot + QPointF(-2, -2.4), 8)
            shine.setColorAt(0, QColor("#ffffff"))
            shine.setColorAt(1, QColor("#8b959c"))
            painter.setPen(QPen(QColor("#4c555b"), .6))
            painter.setBrush(shine)
            painter.drawEllipse(spot, 6.4, 6.4)
        painter.restore()


PART_ITEM_CLASSES |= {
    **{part.KIND: DipSwitchItem for part in DIP_SWITCHES}, "tilt": TiltItem,
    **dict.fromkeys(("tmp36", "soil", "gas-mq214"), SlidingItem),
    **{part.KIND: PART_ITEM_CLASSES["gas"] for part in GAS_SERIES},
    "ir-distance": FieldItem, "vl53l1x": FieldItem,
}
