"""The map's pictures of the SD card module and of the 2.8" board with its touch layer."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPen

from gui.canvas_items import PART_ITEM_CLASSES, ModuleItem, Pad, TftItem, _component_svg, _draw_svg, _light_glow, row

ModuleItem.ART |= {"sd-card": ("SD-CARD-MODULE/module.svg", row(50, 190, "GND", "VCC", "MISO", "MOSI", "SCK", "CS"))}


class SdModuleItem(ModuleItem):
    """Its card sticks out of the slot while there is one. A light flashes as the sketch reads and writes."""
    ANIMATED = True
    LOOKS = "capacity",
    CARD = QRectF(39.5, 2, 96, 60)
    FLASH = 4  # pictures that the light stays on after the last sector

    def __init__(self, part, parent=None):
        self._moved, self._flash = (0, 0), 0
        super().__init__(part, parent)

    def refresh(self) -> None:
        state = self.part.state()
        if (moved := (state["reads"], state["writes"])) != self._moved:
            self._moved, self._flash = moved, self.FLASH if any(moved) else 0
            self.update()
        elif self._flash:
            self._flash -= 1
            self.update()
        super().refresh()

    def draw_body(self, painter, rect):
        if not self.part.state()["problem"]:
            _draw_svg(painter, _component_svg("SD-CARD-MODULE/card.svg"), self.CARD)
            font = QFont(painter.font())
            font.setPixelSize(14)
            font.setBold(True)
            painter.setFont(font)
            painter.setPen(QColor("#1a4f96"))
            painter.drawText(QRectF(56, 14, 58, 22), Qt.AlignmentFlag.AlignCenter, f"{self.part.props['capacity']} GB")
        super().draw_body(painter, rect)
        if self._flash:
            spot = QPointF(157, 134.5)
            painter.setPen(QPen(QColor("#1d8f4e"), .5))
            painter.setBrush(QColor("#55f09a"))
            painter.drawRoundedRect(QRectF(153, 132, 8, 5), .8, .8)
            _light_glow(painter, spot, QColor("#43e08a"), 13, .9)


class TouchTftItem(TftItem):
    """A press on its glass is a finger, for as long as the circuit runs. So the picture turns with the board."""
    GLASS = QRectF(20, 76, 255, 340)
    ART, IPS, MIRRORED = "TFT/ili9341-2.8.svg", False, True
    LETS_GO = {"touch": None}

    def _layout_pads(self) -> None:
        spots = row(50, 500, *list(self.part.terminals())[:14]) | row(125, 5, *list(self.part.terminals())[14:])
        self._pads = [Pad(name, QPointF(*spots[name]), info["label"]) for name, info in self.part.terminals().items()]

    def handle_at(self, local):
        return "touch" if self.part.live and self.part.powered and self.GLASS.contains(local) else None

    def settings_at(self, handle, local) -> dict:
        wide, high = self.part.COLUMNS, self.part.GLASS
        x, y = ((local.x() - self.GLASS.x()) * wide / self.GLASS.width(), (local.y() - self.GLASS.y()) * high / self.GLASS.height())
        return {"touch": (min(wide - 1, max(0, round(x))), min(high - 1, max(0, round(y))))}

    def hoverMoveEvent(self, event):
        super().hoverMoveEvent(event)
        if self.handle_at(event.pos()):
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.unsetCursor()

    def _screen(self, painter) -> QRectF:
        return self.GLASS


PART_ITEM_CLASSES |= {"sd-card": SdModuleItem, "tft-touch": TouchTftItem}
