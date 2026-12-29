"""The map's pictures of the keypads. Their keys work while the circuit runs, and until then a press moves the keypad."""

from __future__ import annotations

from functools import cache

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPen

from gui import theme
from gui.canvas_items import PART_ITEM_CLASSES, ModuleItem, _component_svg, _draw_svg, row
from gui.wire_routes import PITCH
from sim.parts.keypads import KEYPADS, ButtonMatrixPart, KeypadPart, KeypadThreePart

ModuleItem.ART |= {
    KeypadPart.KIND: ("KEYPADS/keypad-4x4.svg", row(50, 305, *KeypadPart.PINS)),
    KeypadThreePart.KIND: ("KEYPADS/keypad-4x3.svg", row(35, 305, *KeypadThreePart.PINS)),
    ButtonMatrixPart.KIND: ("KEYPADS/button-matrix.svg", {pin: (5, 55 + PITCH * place) for place, pin in enumerate(ButtonMatrixPart.PINS)}),
}
# In the drawing: the corner of the first key, the size of one and the distance to the next.
GRIDS = {KeypadPart.KIND: (14.5, 17, 38, 46), KeypadThreePart.KIND: (15, 17, 38, 46), ButtonMatrixPart.KIND: (54.5, 9.5, 35, 50)}


@cache
def key_areas(part_class) -> dict:
    x, y, size, step = GRIDS[part_class.KIND]
    return {key: QRectF(x + step * column, y + step * line, size, size)
            for line, keys in enumerate(part_class.KEYS) for column, key in enumerate(keys)}


class KeypadItem(ModuleItem):
    LETS_GO = {"key": ""}

    @property
    def KEYS_ACROSS(self) -> int:  # noqa: N802
        return len(self.part.KEYS[0])

    def handle_at(self, local):
        return next((key for key, area in key_areas(type(self.part)).items() if area.contains(local)), None) if self.part.live else None

    hold_at = handle_at

    def controls(self):
        return {key: f"key {key}" for key in key_areas(type(self.part))}

    def settings_at(self, handle, local):
        return {"key": handle}

    def hoverMoveEvent(self, event):
        super().hoverMoveEvent(event)
        self.setToolTip(self.with_key(self.handle_at(event.pos())))
        if self.handle_at(event.pos()):
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.unsetCursor()

    def draw_body(self, painter, rect):
        super().draw_body(painter, rect)
        state, areas = self.part.state(), key_areas(type(self.part))
        pressed = _component_svg(self.ART[self.part.KIND][0].replace(".svg", "-pressed.svg")) if state["down"] else None
        for key in state["down"]:  # that picture has every key while it is down, and only these are
            painter.save()
            painter.setClipRect(areas[key].adjusted(-1.2, -1.2, 1.2, 1.2), Qt.ClipOperation.IntersectClip)
            _draw_svg(painter, pressed, rect)
            painter.restore()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(theme.accent()), 2.4))
        for key in state["held"]:
            painter.drawRoundedRect(areas[key], 6, 6)


PART_ITEM_CLASSES |= {part.KIND: KeypadItem for part in KEYPADS}
