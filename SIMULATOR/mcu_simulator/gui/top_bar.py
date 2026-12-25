"""The bar on top of the window: a near-black dock that holds its first controls, and the sun and moon that switch the look."""

import math

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, QSize, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QAbstractButton, QFrame, QPushButton, QToolBar, QWidget

from gui import look, theme
from main.qt.motion import motion_enabled

INK, FAINT = "#f1f3f3", "#85898b"  # on the dock, which is dark in both looks


def dock_icon(name: str, size: int = 16) -> QIcon:
    return look.two_inks(name, INK, FAINT, size)


def _tile(painter: QPainter, area: QRectF, radius: float, top: str, bottom: str) -> None:
    """A near-black key with a little light on its upper edge."""
    body = QLinearGradient(area.topLeft(), area.bottomLeft())
    body.setColorAt(0, QColor(top))
    body.setColorAt(1, QColor(bottom))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(body)
    painter.drawRoundedRect(area, radius, radius)
    edge = QLinearGradient(area.topLeft(), area.bottomLeft())
    edge.setColorAt(0, QColor(255, 255, 255, 46))
    edge.setColorAt(.4, QColor(255, 255, 255, 14))
    edge.setColorAt(1, QColor(0, 0, 0, 120))
    painter.setPen(QPen(edge, 1))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(area.adjusted(.5, .5, -.5, -.5), radius, radius)


class TopBar(QToolBar):
    """A toolbar whose controls up to ``dock_end`` stand on one dark sheet."""

    def __init__(self):
        super().__init__()
        self.setObjectName("sim-toolbar")
        self.setMovable(False)
        self.setFloatable(False)
        self.setIconSize(QSize(16, 16))
        self.setContentsMargins(0, 0, 0, 0)
        self._first = self._last = None

    def dock(self, first, last) -> None:
        """Put the controls from ``first`` to ``last`` on the dock."""
        self._first, self._last = first, last
        for button in self.findChildren(QPushButton):
            button.setProperty("docked", True)
        room = QWidget(self)
        room.setFixedWidth(8)
        theme.no_background(room)
        self.addWidget(room)

    def separator(self) -> None:
        line = QFrame(self)  # Windows draws the toolbar's own separator as a black bar
        line.setObjectName("separator-vertical")
        self.addWidget(line)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self._last is None:
            return
        area = QRectF(5, 5, self._last.geometry().right() + 7 - 5, self.height() - 10)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            light = theme.glass_is_light()
            for spread, alpha in ((3, 14), (2, 26), (1, 44)) if light else ((2, 40), (1, 70)):  # it stands a little off the bar
                painter.setPen(QPen(QColor(0, 0, 0, alpha), 1))
                painter.drawRoundedRect(area.adjusted(.5 - spread, 1.5 - spread, spread - .5, spread + .5),
                                        14 + spread, 14 + spread)
            _tile(painter, area, 14, *(("#303335", "#1f2122") if light else ("#141617", "#0b0c0d")))


class ThemeToggle(QAbstractButton):
    """The sun on the left and the moon on the right, with a key that slides under the one that is on."""

    chosen = Signal(str)  # the theme that the person switched to
    WIDTH, HEIGHT = 62, 30
    SLIDE_MS = 170

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(self.WIDTH, self.HEIGHT)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setAccessibleName("Dark mode")
        self._slide = None
        self.setChecked(not theme.glass_is_light())
        self._at = float(self.isChecked())
        self._name()
        self.toggled.connect(self._switch)

    def mode(self) -> str:
        return theme.THEMES[self.isChecked()][1]

    def set_mode(self, mode: str) -> None:
        self.setChecked(mode == theme.THEMES[1][1])

    def sizeHint(self) -> QSize:
        return QSize(self.WIDTH, self.HEIGHT)

    def _name(self) -> None:
        self.setToolTip("Switch to light mode" if self.isChecked() else "Switch to dark mode")

    def _switch(self, dark: bool) -> None:
        self._name()
        if self._slide is not None:
            self._slide.stop()
        if motion_enabled() and self.window().isVisible():
            slide = self._slide = QVariantAnimation(self)
            slide.setStartValue(self._at)
            slide.setEndValue(float(dark))
            slide.setDuration(self.SLIDE_MS)
            slide.setEasingCurve(QEasingCurve.Type.OutCubic)
            slide.valueChanged.connect(self._reach)
            slide.start(QVariantAnimation.DeletionPolicy.KeepWhenStopped)
        else:
            self._reach(float(dark))
        self.chosen.emit(self.mode())

    def _reach(self, value: float) -> None:
        self._at = value
        self.update()

    def paintEvent(self, _event) -> None:
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            track = QRectF(self.rect()).adjusted(1, 1, -1, -1)
            _tile(painter, track, 11, "#1f2122", "#2b2e30")
            key = QRectF(track.left() + 3 + self._at * (track.width() - 32), track.top() + 3, 26, track.height() - 6)
            _tile(painter, key, 8, *(("#6b7072", "#505557") if self.underMouse() else ("#5a5f61", "#434749")))
            middle, near = track.center().y(), track.left() + 16
            self._sun(painter, QPointF(near, middle), 1 - self._at)
            self._moon(painter, QPointF(track.left() + track.right() - near, middle), self._at)

    @staticmethod
    def _shade(on: float) -> QColor:
        color = QColor(INK)
        color.setAlphaF(.5 + .5 * on)
        return color

    def _sun(self, painter, center: QPointF, on: float) -> None:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._shade(on))
        painter.drawEllipse(center, 3.3, 3.3)
        pen = QPen(self._shade(on), 1.5)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        for ray in range(8):
            way = QPointF(math.cos(math.tau * ray / 8), math.sin(math.tau * ray / 8))
            painter.drawLine(center + way * 5.6, center + way * 7.2)

    def _moon(self, painter, center: QPointF, on: float) -> None:
        disc, bite = QPainterPath(), QPainterPath()
        disc.addEllipse(center + QPointF(-.6, .4), 6.2, 6.2)
        bite.addEllipse(center + QPointF(2.6, -2.2), 5.4, 5.4)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._shade(on))
        painter.drawPath(disc.subtracted(bite))
