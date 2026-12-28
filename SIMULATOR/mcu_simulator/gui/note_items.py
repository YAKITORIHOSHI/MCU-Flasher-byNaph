"""Notes and labels on the map."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainterPath, QPen
from PySide6.QtWidgets import QApplication

from gui import theme
from gui.canvas_items import PART_ITEM_CLASSES, PartItem, snap

COLORS = {"black": "#1d2126", "white": "#f4f6f8", "grey": "#7d868e", "red": "#d8403a", "orange": "#dd7a1c", "green": "#2f9a58",
          "blue": "#2f7fd1", "purple": "#8c55c9"}
PAPERS = {"yellow": "#ffe48a", "blue": "#bfe0fb", "green": "#c8ebc6", "pink": "#fbcbdc", "grey": "#dde1e5"}
WIDEST = 24  # a line longer than this many times the height of its letters goes on below
LINES = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap


class TextItem(PartItem):
    """Lies over everything else. Wires pass below it as if it were not there."""

    PLUGS = False
    LOOKS = "text", "size", "color", "background"

    def __init__(self, part, parent=None):
        super().__init__(part, parent)
        self.setZValue(12)
        self._measured = None
        self._measure()

    def _layout_pads(self) -> None:
        self._pads = []

    def font(self) -> QFont:
        font = QFont(QApplication.font())
        font.setPixelSize(self.part.props["size"])
        font.setWeight(QFont.Weight.Medium)
        return font

    @property
    def edge(self) -> float:
        """The room between the words and the edge of their paper."""
        return round(4 + self.part.props["size"] * .4)

    def words(self) -> str:
        return self.part.props["text"].strip("\n") or "…"  # an empty one can still be found and chosen

    def _measure(self) -> None:
        look = self._look()
        if look == self._measured:
            return
        corner = self.mapToScene(QPointF(0, 0))
        self._measured = look
        self.prepareGeometryChange()
        most = WIDEST * self.part.props["size"]
        room = QFontMetricsF(self.font()).boundingRect(QRectF(0, 0, most, 1e5), LINES, self.words())
        self.part.SIZE = round(room.width() + 1 + 2 * self.edge), round(room.height() + 2 * self.edge)
        self.setTransformOriginPoint(snap(self.part.SIZE[0] / 2), snap(self.part.SIZE[1] / 2))
        self.moveBy(*(corner - self.mapToScene(QPointF(0, 0))).toTuple())  # it grows to the right and down, turned or not
        self._hit = None
        self.update()

    def refresh(self) -> None:
        self._measure()

    def set_mirrored(self, mirrored: bool) -> None:
        """Words read from left to right."""

    def body_bounds(self) -> QRectF:
        return self.wire_body().adjusted(-4, -4, 4, 4)

    def body(self) -> QPainterPath:
        area = QPainterPath()
        area.addRoundedRect(self.wire_body(), 6, 6)
        return area

    def _paint_chosen(self, painter) -> None:
        painter.setPen(QPen(QColor(theme.accent()), 1.25))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(self.wire_body().adjusted(-1, -1, 1, 1), 7, 7)

    def draw_body(self, painter, rect) -> None:
        props = self.part.props
        paper, color = PAPERS.get(props["background"]), COLORS.get(props["color"])
        if paper:
            painter.setPen(QPen(QColor(paper).darker(118), 1))
            painter.setBrush(QColor(paper))
            painter.drawRoundedRect(self.wire_body().adjusted(.5, .5, -.5, -.5), 6, 6)
        painter.setPen(QColor(color or (COLORS["black"] if paper else theme.map_ink())))
        painter.setFont(self.font())
        painter.drawText(self.wire_body().adjusted(self.edge, self.edge, 2, 2), LINES, self.words())


PART_ITEM_CLASSES["text"] = TextItem
