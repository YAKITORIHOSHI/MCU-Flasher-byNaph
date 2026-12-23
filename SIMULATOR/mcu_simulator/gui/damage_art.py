"""Heat and burn marks painted over a component that is failing or has failed."""

from __future__ import annotations

import math
from random import Random

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPainterPath, QPen, QRadialGradient


def _spot(painter, center, radius, stops):
    gradient = QRadialGradient(center, radius)
    for at, name, alpha in stops:
        color = QColor(name)
        color.setAlphaF(alpha)
        gradient.setColorAt(at, color)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QBrush(gradient))
    painter.drawEllipse(center, radius, radius)


def paint_heat(painter: QPainter, area: QRectF, heat: float) -> None:
    """Glow brighter as the part gets closer to breaking."""
    radius = max(16.0, min(area.width(), area.height()) * (.45 + .25 * heat))
    painter.save()
    _spot(painter, area.center(), radius, ((0, "#ffd27a", .25 + .6 * heat), (.35, "#ff7a1a", .2 + .5 * heat),
                                           (1, "#e02a00", 0)))
    painter.restore()


def paint_burn(painter: QPainter, area: QRectF) -> None:
    """A scorched hole with cracks and a wisp of smoke, drawn the same way on every repaint."""
    center = area.center()
    size = max(12.0, min(area.width(), area.height()))
    random = Random(7)
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    _spot(painter, center, size * .72, ((0, "#050403", .95), (.45, "#120b06", .82), (.75, "#2a1a0e", .4),
                                        (1, "#2a1a0e", 0)))
    cracks = QPainterPath()
    rim = QPainterPath()
    for arm in range(7):
        angle = math.tau * arm / 7 + random.uniform(-.25, .25)
        distance = size * .1
        point = center + QPointF(math.cos(angle), math.sin(angle)) * distance
        rim.moveTo(point) if not arm else rim.lineTo(point)
        cracks.moveTo(point)
        for _ in range(3):
            distance += size * random.uniform(.07, .13)
            angle += random.uniform(-.4, .4)
            cracks.lineTo(center + QPointF(math.cos(angle), math.sin(angle)) * distance)
    rim.closeSubpath()
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(QColor(214, 196, 178, 150), max(1.0, size * .03)))
    painter.drawPath(cracks)
    painter.setPen(QPen(QColor(10, 6, 4, 230), max(.6, size * .016)))
    painter.drawPath(cracks)
    painter.setPen(QPen(QColor("#ff8a3c"), max(.7, size * .02)))
    painter.setBrush(QColor("#0a0605"))
    painter.drawPath(rim)

    smoke = QPainterPath(center - QPointF(0, size * .12))
    for side in (1, -1, 1):
        start = smoke.currentPosition()
        end = start + QPointF(side * size * .05, -size * .2)
        smoke.cubicTo(start + QPointF(side * size * .2, -size * .05), end + QPointF(side * size * .1, size * .06), end)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(QColor(150, 150, 150, 110), max(1.4, size * .06), Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap))
    painter.drawPath(smoke)
    painter.restore()


class StressMarks:
    """The failing or failed look of one canvas item."""

    heat = 0.0
    burned = False

    def set_stress(self, heat: float, burned: bool, detail: str = "") -> None:
        heat = 0.0 if burned else round(heat, 1)
        if (heat, burned) != (self.heat, self.burned):
            if burned != self.burned:
                self.setToolTip(detail if burned else getattr(self, "TOOLTIP", ""))
            self.heat, self.burned = heat, burned
            self.update()

    def paint_stress(self, painter, area) -> None:
        if self.burned:
            paint_burn(painter, area)
        elif self.heat:
            paint_heat(painter, area, self.heat)
